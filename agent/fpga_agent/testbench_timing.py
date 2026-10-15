"""Evaluator-only watchdog accommodation for bounded, literal stimuli.

Never reads reference RTL or candidate behavior. Unsupported timing abstains.
"""
import re


def _without_comments(source):
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", lambda m: " " * len(m[0]), source)


def _initial_blocks(source):
    for start in re.finditer(r"\binitial\s+begin\b", source):
        depth = 1
        for token in re.finditer(r"\bbegin\b|\bend\b", source[start.end():]):
            depth += 1 if token[0] == "begin" else -1
            if not depth:
                yield start.end(), start.end() + token.start()
                break


def _bounded_duration(body, clock, half_period):
    # This small grammar recognizes sequential literal repeats and assignments,
    # not arbitrary Verilog execution or DUT-dependent stopping conditions.
    lower, upper, finished = 0, 0, False
    event = rf"@\(\s*(posedge|negedge)\s+{re.escape(clock)}\s*(?:,\s*(posedge|negedge)\s+{re.escape(clock)}\s*)?\)"
    while body.strip():
        body = body.lstrip()
        repeat = re.match(r"repeat\s*\(\s*(\d+)\s*\)\s*" + event, body)
        edge = re.match(event, body)
        delay = re.match(r"#\s*(\d+)\s*", body)
        if repeat:
            count = int(repeat[1])
            interval = half_period if repeat[3] and repeat[2] != repeat[3] else 2 * half_period
            lower += max(0, count - 1) * interval
            upper += count * 2 * half_period
            body = body[repeat.end():].lstrip()
            if body.startswith("begin"):
                block = re.match(r"begin\b([\s\S]*?)\bend\b", body)
                if not block or re.search(r"\b(?:begin|if|for|while|repeat|wait)\b|[@#]|\$finish", block[1]):
                    return None
                # Every statement in a repeated block must be a plain assignment.
                if any(not re.fullmatch(r"[\w.$\[\]:]+\s*(?:<=|=)\s*[^;]+", s.strip())
                       for s in block[1].split(";") if s.strip()):
                    return None
                body = body[block.end():]
        elif edge:
            upper += 2 * half_period
            body = body[edge.end():]
        elif delay:
            lower += int(delay[1]); upper += int(delay[1])
            body = body[delay.end():]
        else:
            statement = re.match(r"(?:[\w.$\[\]:]+\s*(?:<=|=)\s*[^;@#]+|\$finish\s*(?:\(\s*\))?|)\s*;", body)
            if not statement or re.search(r"\b(?:if|for|while|repeat|wait)\b", statement[0]):
                return None
            if "$finish" in statement[0]:
                finished = True
                if body[statement.end():].strip():
                    return None
            body = body[statement.end():]
    return (lower, upper) if finished else None


def accommodate_literal_watchdog(source):
    """Extend only a provably premature literal watchdog; preserve all checks."""
    clean = _without_comments(source)
    scales = set(re.findall(r"`timescale\s+([^\n]+)", clean))
    if len(scales) != 1 or re.search(r"\b(?:timeunit|timeprecision)\b", clean):
        return source, {"status": "not_adjusted", "reason": "unknown_or_mixed_time_units"}
    clocks = list(re.finditer(r"initial\s+forever\s+#\s*(\d+)\s+([A-Za-z_]\w*)\s*=\s*~\s*\2\s*;", clean))
    if len(clocks) != 1 or int(clocks[0][1]) <= 0:
        return source, {"status": "not_adjusted", "reason": "unknown_or_multiple_clocks"}
    clock, half = clocks[0][2], int(clocks[0][1])
    durations, watchdogs = [], []
    for start, end in _initial_blocks(clean):
        body = clean[start:end]
        watchdog = re.fullmatch(r'\s*#\s*(\d+)\s*\$display\s*\(\s*"TIMEOUT"\s*\)\s*;\s*\$finish\s*\(\s*\)\s*;\s*', body)
        if watchdog:
            watchdogs.append((start + watchdog.start(1), start + watchdog.end(1), int(watchdog[1])))
        elif re.search(r"\$finish\b", body):
            duration = _bounded_duration(body, clock, half)
            if duration is None:
                return source, {"status": "not_adjusted", "reason": "unbounded_or_unsupported_completion"}
            durations.append(duration)
    if len(watchdogs) != 1 or len(durations) != 1:
        return source, {"status": "not_adjusted", "reason": "completion_or_watchdog_not_unique"}
    start, end, old = watchdogs[0]
    lower, upper = durations[0]
    if old > lower:
        return source, {"status": "not_adjusted", "reason": "no_proven_premature_watchdog"}
    new = upper + max(2 * half, upper // 10)
    return source[:start] + str(new) + source[end:], {
        "status": "extended", "old_delay": old, "new_delay": new,
        "completion_lower_bound": lower, "completion_upper_bound": upper,
        "clock": clock, "clock_period": 2 * half,
        "units": "source_timescale", "policy": "literal_bounded_stimulus_watchdog_v1",
        "stimulus_and_comparisons_unchanged": True,
    }
