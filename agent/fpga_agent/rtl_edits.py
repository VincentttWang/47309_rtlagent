"""Apply model-authored, source-bound edits; never infer an RTL correction."""
from __future__ import annotations

import hashlib
import json
import re


class InvalidRepairEdit(ValueError):
    """The reply is not an applicable changed candidate, not an RTL verdict."""


def executable_fingerprint(source: str) -> str:
    # Macro whitespace/line continuations can be significant. Do not claim
    # cosmetic equivalence for preprocessor-bearing source.
    if re.search(r'(?m)^\s*`', source):
        return hashlib.sha256(source.encode()).hexdigest()
    pattern = r'"(?:\\.|[^"\\])*"|\\\S+|//[^\n]*|/\*[\s\S]*?\*/'
    def keep_code(match):
        token = match[0]
        if token.startswith(('"', '\\')):
            return token
        # EDA directive comments can affect compilation/synthesis. Conservatively
        # keep these; only ordinary prose comments are cosmetic.
        if re.search(r'\b(?:synthesis|synopsys|pragma|translate_on|translate_off|full_case|parallel_case)\b', token, re.I):
            return token
        return ' '
    source = re.sub(pattern, keep_code, source)
    operators = r'<<<|>>>|===|!==|==\?|!=\?|<<=|>>=|\*\*|::|\+:|-:|\+\+|--|&&|\|\||<=|>=|==|!=|<<|>>|~\^|\^~|~&|~\||\+=|-=|\*=|/=|%=|&=|\|=|\^=|->|=>|\|->|\|=>|##'
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|\\\S+|[A-Za-z_$][\w$]*|\d+(?:\.[0-9]+)?|' + operators + r'|[^\s]', source)
    return hashlib.sha256(json.dumps(tokens).encode()).hexdigest()


def apply_rtl_edit(source: str, text: str, *, protocol: str) -> str:
    """Exact anchors or an exact line range, always bound to the whole source."""
    try:
        value = json.loads(text)
    except (ValueError, TypeError) as error:
        raise InvalidRepairEdit('Return one complete edit JSON object, not RTL/prose.') from error
    if not isinstance(value, dict) or value.get('base_sha256') != hashlib.sha256(source.encode()).hexdigest():
        raise InvalidRepairEdit('base_sha256 does not match the supplied current source.')
    if type(value.get('schema_version')) is not int or value['schema_version'] != 1:
        raise InvalidRepairEdit('schema_version must be integer 1.')
    spans = []
    if protocol == 'anchored_edits':
        if set(value) != {'schema_version', 'base_sha256', 'edits'}:
            raise InvalidRepairEdit('Expected only schema_version, base_sha256 and edits.')
        edits = value['edits']
        if not isinstance(edits, list) or not 1 <= len(edits) <= 8:
            raise InvalidRepairEdit('edits must contain one to eight exact replacements.')
        for edit in edits:
            if (not isinstance(edit, dict) or set(edit) != {'old', 'new'}
                    or not isinstance(edit['old'], str) or not edit['old']
                    or not isinstance(edit['new'], str)):
                raise InvalidRepairEdit('Each edit needs a nonempty old string and a new string.')
            start = source.find(edit['old'])
            if start < 0 or source.find(edit['old'], start + 1) >= 0:
                raise InvalidRepairEdit('Each old fragment must match exactly once; use enclosing context.')
            spans.append((start, start + len(edit['old']), edit['new']))
    elif protocol == 'range_replacement':
        if set(value) != {'schema_version', 'base_sha256', 'replacement'}:
            raise InvalidRepairEdit('Expected only schema_version, base_sha256 and replacement.')
        edit = value['replacement']
        if (not isinstance(edit, dict) or set(edit) - {'start_line', 'end_line', 'old', 'new'}
                or not {'start_line', 'end_line', 'new'} <= set(edit)
                or type(edit['start_line']) is not int or type(edit['end_line']) is not int
                or not isinstance(edit['new'], str)):
            raise InvalidRepairEdit('replacement requires integer line bounds and a new source string.')
        lines = source.splitlines(keepends=True)
        start, end = edit['start_line'], edit['end_line']
        if not 1 <= start <= end <= len(lines):
            raise InvalidRepairEdit('Replacement line range is outside the supplied source.')
        if 'old' in edit and edit['old'] != ''.join(lines[start-1:end]):
            raise InvalidRepairEdit('old must equal the entire selected line range, including line endings.')
        spans.append((sum(map(len, lines[:start-1])), sum(map(len, lines[:end])), edit['new']))
    else:
        raise ValueError('Unknown RTL edit protocol.')
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        raise InvalidRepairEdit('Edits overlap; submit disjoint source replacements.')
    changed = source
    for start, end, new in reversed(spans):
        changed = changed[:start] + new + changed[end:]
    if executable_fingerprint(changed) == executable_fingerprint(source):
        raise InvalidRepairEdit('No executable-token change; comments/formatting do not repair this diagnostic.')
    return changed
