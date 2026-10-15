"""Offline, advisory Vivado 2026.1 lint. No DUT edits or grading authority."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from fpga_agent.models import VivadoTools
from fpga_agent.process import run_command
from fpga_agent.trace import record


RULE_ID = re.compile(r'^(?:ASSIGN|INFER|CLOCK|QOR|RESET)-\d+(?:\s*\(T[12]\))?$')


def parse_lint_csv(text: str, *, source: Path) -> list[dict]:
    """Read the vendor's seven-column CSV, including quoted commas/newlines.

    Unknown format aborts the report, never converts missing data to zero findings.
    Only the staged DUT may be quoted in repair feedback.
    """
    rows = []
    for values in csv.reader(io.StringIO(text.lstrip('\ufeff')), strict=True):
        if not values or not any(v.strip() for v in values):
            continue
        if len(values) != 7 or not RULE_ID.fullmatch(values[0].strip()):
            raise ValueError('Unsupported lint CSV row/schema')
        rule, description, signal, info, module, filename, line = values
        normalized = filename.replace('\\', '/')
        if normalized.rsplit('/', 1)[-1] != source.name or not line.strip().isdigit():
            raise ValueError('Lint location is not the staged DUT')
        if '/' in normalized and Path(normalized).resolve() != source.resolve():
            raise ValueError('Lint location resolves outside the staged DUT')
        rows.append(dict(rule_id=rule.strip(), description=description[:700],
                         signal=signal[:200], info=info[:200], module=module[:200],
                         file=str(source.resolve()), line=int(line)))
    return rows


def run_public_lint(*, tools: VivadoTools, source: Path, design_top: str,
                    part: str, run_dir: Path, timeout_seconds: float) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    summary = {'status': 'not_run', 'advisory_only': True, 'feedback_scope': 'public_agent',
               'candidate_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
               'findings': [], 'timeout_seconds': timeout_seconds}
    report = run_dir / 'lint.csv'
    script = run_dir / 'lint.tcl'
    if not re.fullmatch(r'[A-Za-z_][\w$]*', design_top) or not re.fullmatch(r'[\w-]+', part):
        raise ValueError('Invalid lint top/part')
    for path in (source, report):
        if any(c in path.as_posix() for c in '{}\n\r'):
            raise ValueError('Unsupported Tcl path characters')
    script.write_text('\n'.join([
        '# Offline non-project lint; advisory, never an official grade.',
        'set_param synth.elaboration.rodinMoreOptions "rt::set_parameter linterCsvFile true"',
        f'read_verilog -sv {{{source.resolve().as_posix()}}}',
        'if {[catch {',
        f'    synth_design -top {design_top} -part {part} -lint -file {{{report.resolve().as_posix()}}}',
        '} lint_error]} { puts $lint_error; exit 1 }',
        'puts "FPGA_AGENT_LINT_COMPLETE"', 'exit 0', '']), encoding='utf-8')
    try:
        process = run_command([str(tools.vivado), '-mode', 'batch', '-nolog', '-nojournal',
                               '-source', str(script.resolve())], cwd=run_dir,
                              timeout_seconds=timeout_seconds)
        (run_dir / 'lint.log').write_text(process.output, encoding='utf-8')
        summary.update(return_code=process.return_code, elapsed_seconds=process.elapsed_seconds)
        if process.timed_out:
            summary['status'] = 'timeout'
        elif process.return_code != 0 or not re.search(r'(?m)^\s*FPGA_AGENT_LINT_COMPLETE\s*$', process.output):
            summary['status'] = 'tool_failed'
        elif not report.is_file():
            summary['status'] = 'report_missing'
        else:
            findings = parse_lint_csv(report.read_text(encoding='utf-8-sig'), source=source)
            counts = re.findall(r'Total of\s+(\d+)\s+linter message', process.output, re.I)
            if not counts or int(counts[-1]) != len(findings):
                raise ValueError('Lint report count does not match vendor transcript')
            summary.update(status='completed', findings=findings, finding_count=len(findings))
    except (OSError, ValueError, csv.Error) as error:
        summary.update(status='unavailable', reason=str(error))
    (run_dir / 'lint_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    record('rtl_lint', status=summary['status'], findings=len(summary['findings']),
           candidate_sha256=summary['candidate_sha256'], artifact=str(run_dir / 'lint_summary.json'),
           command=[str(tools.vivado), '-mode', 'batch', '-nolog', '-nojournal', '-source', str(script.resolve())])
    return summary


def lint_repair_guidance(findings: list[dict]) -> list[str]:
    """Conditional review guidance, not vendor-style automatic port/reset changes."""
    notes = []
    for item in findings[:12]:
        notes.append(f"{item['rule_id']} {Path(item['file']).name}:{item['line']}: "
                     f"{item['description']} (signal={item['signal']}, info={item['info']})")
    if notes:
        notes.append('Lint is advisory, not a functional counterexample. Check the public contract before editing. '
                     'Preserve ports/widths, specified clock edges, reset semantics and intentional truncation. '
                     'Do not tie unspecified values to zero, remove public ports, add resets or replace case equality solely to silence a warning.')
    return notes
