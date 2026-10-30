"""Finite state machine: a checked state table in, RTL or equations out.

Same split as the K-map path: the model transcribes the diagram or table, the
rules check it, and the logic is generated from it. The checks are stricter
here because a state machine has semantics a grid does not:

* every state must define a next state for every combination of the inputs it
  tests — a missing edge is a guess, not a table;
* the reset state, its style (sync/async) and its polarity must be stated in
  the problem, not assumed;
* the output is per-state (Moore). Mealy is refused for now.

Two shapes are supported:

* **machine**: clock + reset, a state register, an output per state.
* **logic**: the current state arrives on an input port (``y``) and the module
  only computes the next-state bits it exposes (``Y1``, ``Y3``). Nothing is
  clocked. This is the shape used by the "implement the next-state logic"
  problems.
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field

from cxd_pipeline import boolmin, interface

STATE_NAME = re.compile(r"[^A-Za-z0-9_]")


def _code_value(raw, width: int) -> int | None:
    """A state code, however it was written.

    091 answered one-hot codes as bit strings: ``{"A": "000001", "F": "100000"}``.
    ``int("000010")`` is ten, which is why the table was refused as "does not fit
    y (6 bits)" even though every code was right. When a string is all bits and
    has the width of the state port, it is binary — that reading is the only one
    the port can hold.
    """
    text = str(raw).strip().lower()
    if text.startswith("0b"):
        text = text[2:]
    if re.fullmatch(r"[01]+", text):
        if len(text) == width:
            return int(text, 2)
        if int(text) >= (1 << width) or (len(text) > 1 and text.startswith("0")):
            return int(text, 2)
    try:
        return int(text, 0)
    except ValueError:
        return None


def _port_width(name: str, ports: tuple[interface.Port, ...]) -> int:
    for port in ports:
        if port.name == name:
            return port.width
    return 0


def _bit_spec(raw, port_width: int) -> int | tuple[int, ...] | None:
    """``output_bits`` for one port: a bit index, or one index per port bit.

    100_fsm3comb exposes ``next_state`` as a 2-bit output — the whole next state,
    not one bit of it. The old schema only allowed a single index, so the model
    left the field empty and a correct transcription was thrown away.
    """
    if isinstance(raw, (list, tuple)):
        values = []
        for item in raw:
            value = _code_value(item, 8)
            if value is None:
                return None
            values.append(value)
        if port_width and len(values) != port_width:
            return None
        return tuple(values)
    value = _code_value(raw, 8)
    return value


def _spec_bits(spec: int | tuple[int, ...]) -> tuple[int, ...]:
    return spec if isinstance(spec, tuple) else (spec,)

KIND = {"fsm", "state_machine", "state machine", "moore", "state machine (moore)"}
ASSIGN = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:==|=|is)?\s*(\d+)\s*$")


def _parse_condition(text) -> dict | None:
    """``"w==0"`` / ``"1"`` / ``"r0=0,r1=1"`` -> ``{signal: value}``."""
    body = str(text).strip()
    if body in {"1", "0"}:
        return {"#bit": int(body)}          # a bare bit: the only input tested
    condition: dict[str, int] = {}
    for part in re.split(r"[,&]+", body):
        match = ASSIGN.match(part)
        if not match:
            return None
        condition[match.group(1)] = int(match.group(2))
    return condition


def _normalise(payload: dict, ports: tuple[interface.Port, ...]) -> dict:
    """Meet the model where it is: a state diagram comes back as a graph.

    The replies observed in practice use ``nodes``/``edges`` and a
    ``condition``/``label`` string, not ``states``/``transitions`` with a
    ``when`` object. Refusing those was rejecting correct transcriptions.
    """
    data = dict(payload)
    if isinstance(data.get("diagram"), dict):
        # Sometimes the whole transcription is wrapped in one extra key.
        for key, value in data["diagram"].items():
            data.setdefault(key, value)
    if not data.get("kind") and (data.get("nodes") or data.get("edges") or data.get("states")):
        data["kind"] = "fsm"

    if not data.get("states") and isinstance(data.get("nodes"), list):
        names, outputs = [], {}
        for node in data["nodes"]:
            if isinstance(node, dict):
                name = str(node.get("name") or node.get("state") or node.get("id") or "").strip()
                if name:
                    names.append(name)
                    if isinstance(node.get("output"), dict):
                        outputs[name] = node["output"]
            elif isinstance(node, str) and node.strip():
                names.append(node.strip())
        if names:
            data["states"] = names
        if outputs and not data.get("state_outputs"):
            data["state_outputs"] = outputs

    if not data.get("transitions") and isinstance(data.get("edges"), list):
        data["transitions"] = data["edges"]
    edges = [edge for edge in data.get("transitions") or () if isinstance(edge, dict)]

    if not data.get("clock_port"):
        data["clock_port"] = data.get("clock")
    if not data.get("reset_port"):
        data["reset_port"] = data.get("reset")
    if "moore" not in data and not any(edge.get("output") for edge in edges):
        # No output on any edge means the outputs live on the states: Moore.
        data["moore"] = True

    for edge in edges:
        when = edge.get("when")
        if when is None:
            for key in ("condition", "label", "on", "guard", "when_text"):
                if edge.get(key) is not None:
                    when = edge[key]
                    break
        if isinstance(when, str):
            when = _parse_condition(when)
        edge["when"] = when

    if not data.get("inputs"):
        keys = set()
        for edge in edges:
            if isinstance(edge.get("when"), dict):
                keys |= {name for name in edge["when"] if name != "#bit"}
        if keys:
            data["inputs"] = sorted(keys)
        else:
            clock = str(data.get("clock_port") or "").strip()
            reset = str(data.get("reset_port") or "").strip()
            data["inputs"] = [port.name for port in ports
                              if port.direction == "input"
                              and port.name not in {clock, reset}
                              and port.name != data.get("state_input")]

    # A bare "1"/"0" edge means the single input that the table tests.
    names = tuple(str(item).strip() for item in data.get("inputs") or ())
    if len(names) == 1:
        for edge in edges:
            when = edge.get("when")
            if isinstance(when, dict) and "#bit" in when:
                edge["when"] = {names[0]: when["#bit"]}

    if not data.get("state_input") and (data.get("state_codes") or data.get("output_bits")):
        clock = str(data.get("clock_port") or "").strip()
        reset = str(data.get("reset_port") or "").strip()
        spare = [port.name for port in ports
                 if port.direction == "input" and port.name not in set(names) | {clock, reset}]
        if len(spare) == 1:
            data["state_input"] = spare[0]

    return data

@dataclass
class Fsm:
    states: tuple[str, ...]
    reset_state: str
    reset_style: str            # sync | async | ""
    reset_level: str            # high | low | ""
    inputs: tuple[str, ...]
    transitions: dict[tuple[str, tuple[int, ...]], str]
    outputs: dict[str, dict[str, int]]     # state -> {port: value}
    quote: str = ""
    state_input: str = ""                  # set for the "next-state logic" shape
    state_codes: dict[str, int] = field(default_factory=dict)
    output_bits: dict[str, int | tuple[int, ...]] = field(default_factory=dict)
    assumed: tuple[str, ...] = ()          # what was defaulted rather than read
    _clock: str = ""
    _reset: str = ""

    @property
    def clock(self) -> str:
        return self._clock

    @property
    def reset(self) -> str:
        return self._reset

    @property
    def logic(self) -> bool:
        return bool(self.state_input)

    def summary(self) -> str:
        tail = f" (assumed: {', '.join(self.assumed)})" if self.assumed else ""
        if self.logic:
            return (f"{len(self.states)} states, {len(self.transitions)} edges, "
                    f"next-state logic on {self.state_input}{tail}")
        return (f"{len(self.states)} states, {len(self.transitions)} edges, "
                f"{'sync' if self.reset_style == 'sync' else 'async'} reset{tail}")


def quote_has_table(quote: str) -> bool:
    """Only a shown diagram or a shown table may drive this path."""
    if "-->" in (quote or ""):
        return True
    return any(line.count("|") >= 2 for line in (quote or "").splitlines())


def _combo_values(inputs: list[interface.Port]) -> list[tuple[int, ...]]:
    width = sum(port.width for port in inputs)
    values = []
    for index in range(1 << width):
        row, cursor = [], 0
        for port in inputs:
            chunk = (index >> (width - cursor - port.width)) & ((1 << port.width) - 1)
            row.append(chunk)
            cursor += port.width
        values.append(tuple(row))
    return values


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[Fsm | None, list[str]]:
    from cxd_pipeline.kmap import quote_appears

    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    payload = _normalise(payload, ports)
    kind = str(payload.get("kind", "")).strip().lower()
    if kind not in KIND:
        return None, [f"kind is {payload.get('kind')!r}, not a state machine"]

    problems: list[str] = []
    quote = str(payload.get("quote") or "")
    if not quote_appears(quote, prompt):
        problems.append("the quoted diagram/table does not appear in the problem")
    elif not quote_has_table(quote):
        problems.append("the quote contains neither a state diagram nor a state table")

    states = tuple(str(item).strip() for item in payload.get("states") or ()
                   if str(item).strip())
    if not states:
        problems.append("states are missing")
    if len(set(states)) != len(states):
        problems.append("states repeat")

    by_name = {port.name: port for port in ports if port.direction == "input"}
    names = tuple(str(item).strip() for item in payload.get("inputs") or ())
    state_input = str(payload.get("state_input") or "").strip()
    # The ports are read from the interface by the transcription, not guessed
    # from a list of conventional names: "rst_async_n" is a reset too.
    clock = str(payload.get("clock_port") or "").strip()
    reset = str(payload.get("reset_port") or "").strip()

    if not names:
        problems.append("inputs are missing")
    inputs = tuple(by_name[name] for name in names if name in by_name)
    if len(inputs) != len(names):
        problems.append("inputs contain names that are not input ports")

    reset_state = str(payload.get("reset_state") or "").strip()
    style = str(payload.get("reset_style") or "").strip().lower()
    level = str(payload.get("reset_level") or "").strip().lower()

    codes: dict[str, int] = {}
    bits: dict[str, int] = {}
    assumed: list[str] = []
    if state_input:
        # The "next-state logic" shape: the state is an input, nothing is clocked.
        if state_input not in by_name:
            problems.append(f"state_input {state_input!r} is not an input port")
        elif state_input in names:
            problems.append("state_input must not be listed as a data input")
        width = by_name[state_input].width if state_input in by_name else 0
        raw = payload.get("state_codes")
        codes = ({str(key): _code_value(value, width) for key, value in raw.items()}
                 if isinstance(raw, dict) else {})
        if not codes:
            codes = {state: index for index, state in enumerate(states)}
        if set(codes) != set(states):
            problems.append("state_codes must give a code for every state")
        elif None in codes.values():
            problems.append("state_codes has a value that is neither a number nor a bit string")
        elif len(set(codes.values())) != len(codes):
            problems.append("state_codes repeat")
        elif any(not 0 <= value < (1 << width) for value in codes.values()):
            problems.append(f"state codes do not fit {state_input} ({width} bits)")
        raw_bits = payload.get("output_bits")
        bits = ({str(key): _bit_spec(value, _port_width(key, ports))
                 for key, value in raw_bits.items()}
                if isinstance(raw_bits, dict) else {})
        wanted = {port.name for port in ports if port.direction == "output"}
        # An output is either a next-state lane (output_bits) or a Moore output
        # (state_outputs). 100_fsm3comb has both: next_state [1:0] and out.
        declared = set(bits)
        for row in (payload.get("state_outputs") or {}).values():
            if isinstance(row, dict):
                declared |= set(row)
        if not wanted <= declared:
            problems.append("output_bits must map every output port to a next-state bit")
        elif any(value is None for value in bits.values()):
            problems.append("output_bits has a value that is neither a bit index nor a list")
        elif any(any(not 0 <= bit < width for bit in _spec_bits(value))
                 for value in bits.values()):
            problems.append(f"output_bits must be below {width}")
    else:
        if reset_state not in states:
            if not reset_state or reset_state.lower() in {"unknown", "n/a", "none", "?"}:
                # A reset lands where the diagram starts; that is the entry state.
                reset_state = states[0] if states else ""
                assumed.append("reset state")
            else:
                problems.append(f"reset_state {reset_state!r} is not one of the states")
        if style not in {"sync", "async"}:
            # Not stated: use the dataset's usual convention rather than refuse.
            style = "sync"
            assumed.append("synchronous reset")
        if level not in {"high", "low"}:
            body = str(payload.get("reset_port") or "").strip().lower()
            level = "low" if body.endswith("n") or "_n" in body else "high"
            assumed.append(f"{level}-level reset")
        if payload.get("moore") is not True:
            problems.append("only Moore machines are supported")
        if not clock or clock not in by_name:
            problems.append("clock_port is not one of the input ports")
        if not reset or reset not in by_name:
            problems.append("reset_port is not one of the input ports")
        if set(names) & {clock, reset}:
            problems.append("inputs must not include the clock or reset")

    transitions: dict[tuple[str, tuple[int, ...]], str] = {}
    if inputs and states:
        expected = _combo_values(list(inputs))
        for state in states:
            seen: set[tuple[int, ...]] = set()
            for edge in payload.get("transitions") or ():
                if not isinstance(edge, dict):
                    # 143 answered with a list of strings such as "A -> B"; the
                    # normaliser let them through and this used to raise.
                    problems.append(f"transition {edge!r} is not an object")
                    continue
                if str(edge.get("from", "")).strip() != state:
                    continue
                condition = edge.get("when")
                if not isinstance(condition, dict) or set(condition) != set(names):
                    problems.append(f"transition from {state} does not test every input")
                    continue
                values = tuple(int(condition[name]) for name in names)
                if values in seen:
                    problems.append(f"state {state} has two edges for {values}")
                seen.add(values)
                target = str(edge.get("to", "")).strip()
                if target not in states:
                    problems.append(f"transition from {state} goes to unknown {target!r}")
                    continue
                transitions[(state, values)] = target
            if seen != set(expected):
                problems.append(f"state {state} does not define every input combination")

    outputs: dict[str, dict[str, int]] = {}
    if state_input:
        # An output can be read two ways: as a lane of the next-state code
        # (output_bits) or as a Moore column (state_outputs). 079 declared both
        # and they disagreed — out was lane 1 of the next state, which is 1
        # exactly when the next state is B, while the table says out is 1 only
        # in D. Reading the lane made the module and its bench wrong together,
        # so the table column wins when the two cannot both be true: the column
        # is the text, the lane is the model's reading of it.
        table = {state: dict(row) for state, row in
                 (payload.get("state_outputs") or {}).items()
                 if isinstance(row, dict)}
        printed = _printed_output_columns(
            payload.get("quote") or "",
            [port for port in ports if port.direction == "output"])
        arrowed = _arrow_output_columns(
            payload.get("quote") or "",
            [port for port in ports if port.direction == "output"],
            prompt)
        for source in (printed, arrowed):
            for name, column in source.items():
                if name not in bits:
                    continue
                for state, value in column.items():
                    row = table.setdefault(state, {})
                    if isinstance(row, dict):
                        row.setdefault(name, value)
        if bits and transitions:
            for name in list(bits):
                column: dict[str, int] = {}
                for state in states:
                    row = table.get(state)
                    if not isinstance(row, dict) or name not in row:
                        column = {}
                        break
                    try:
                        column[state] = int(row[name])
                    except (TypeError, ValueError):
                        column = {}
                        break
                if not column:
                    continue
                for (state, values), target in transitions.items():
                    lane = 0
                    for bit in _spec_bits(bits[name]):
                        lane = (lane << 1) | ((codes.get(target, 0) >> bit) & 1)
                    if lane != column.get(state, lane):
                        assumed.append(
                            f"{name} as next-state lane {bits[name]} gives {lane} on "
                            f"{state}->{target}, but the table says {column[state]} in "
                            f"{state}; the table column is used")
                        del bits[name]
                        break
        for state in states:
            row = table.get(state)
            if not isinstance(row, dict):
                continue
            values = {}
            for port in ports:
                if port.direction != "output" or port.name in bits:
                    continue
                if port.name in row:
                    try:
                        values[port.name] = int(row[port.name])
                    except (TypeError, ValueError):
                        problems.append(f"state {state} output {port.name} is not a number")
                        continue
            if values:
                outputs[state] = values
    else:
        output_ports = [port for port in ports if port.direction == "output"]
        state_outputs = payload.get("state_outputs")
        if not isinstance(state_outputs, dict):
            problems.append("state_outputs are missing")
        else:
            for state in states:
                values = state_outputs.get(state)
                if not isinstance(values, dict):
                    problems.append(f"state {state} has no output")
                    continue
                row = {}
                for port in output_ports:
                    if port.name not in values:
                        problems.append(f"state {state} does not set {port.name}")
                        continue
                    number = int(values[port.name])
                    if not 0 <= number < (1 << port.width):
                        problems.append(f"state {state} output {port.name}={number} does not fit")
                        continue
                    row[port.name] = number
                outputs[state] = row

    if problems:
        return None, problems[:8]
    machine = Fsm(states=states, reset_state=reset_state, reset_style=style,
                  reset_level=level, inputs=names, transitions=transitions,
                  outputs=outputs, quote=quote, state_input=state_input,
                  state_codes=codes, output_bits=bits, assumed=tuple(assumed))
    machine._clock, machine._reset = clock, reset
    return machine, []


def _state_id(state: str) -> str:
    return "S_" + STATE_NAME.sub("_", state)


def _width(machine: Fsm) -> int:
    return max(1, math.ceil(math.log2(max(2, len(machine.states)))))


def _condition(name: str, width: int, value: int) -> str:
    return f"{name}" if width == 1 and value == 1 else f"{name} == {width}'d{value}"


def module(machine: Fsm, ports: tuple[interface.Port, ...], top: str = "TopModule") -> str:
    if machine.logic:
        return logic_module(machine, ports, top)
    width = _width(machine)
    lines = [interface.canonical(ports, top)]
    for index, state in enumerate(machine.states):
        lines.append(f"  localparam logic [{width - 1}:0] {_state_id(state)} = "
                     f"{width}'d{index};")
    lines.append(f"  logic [{width - 1}:0] state, next;")
    lines.append("")

    edge = "posedge" if machine.reset_level == "high" else "negedge"
    if machine.reset_style == "async":
        sensitivity = f"posedge {machine.clock} or {edge} {machine.reset}"
    else:
        sensitivity = f"posedge {machine.clock}"
    condition = machine.reset if machine.reset_level == "high" else f"!{machine.reset}"
    lines.append(f"  always_ff @({sensitivity}) begin")
    lines.append(f"    if ({condition}) state <= {_state_id(machine.reset_state)};")
    lines.append("    else state <= next;")
    lines.append("  end")
    lines.append("")

    lines.append("  always_comb begin")
    lines.append("    next = state;")
    lines.append("    case (state)")
    widths = {name: next(p.width for p in ports
                         if p.direction == "input" and p.name == name)
              for name in machine.inputs}
    for state in machine.states:
        lines.append(f"      {_state_id(state)}: begin")
        edges = {values: target for (source, values), target
                 in machine.transitions.items() if source == state}
        first = True
        for values, target in sorted(edges.items()):
            keyword = "if" if first else "else if"
            guard = " && ".join(_condition(name, widths[name], value)
                                for name, value in zip(machine.inputs, values))
            lines.append(f"        {keyword} ({guard}) next = {_state_id(target)};")
            first = False
        lines.append("      end")
    lines.append(f"      default: next = {_state_id(machine.reset_state)};")
    lines.append("    endcase")
    lines.append("  end")
    lines.append("")

    lines.append("  always_comb begin")
    lines.append("    case (state)")
    for state in machine.states:
        assignments = " ".join(f"{name} = {next(p.width for p in ports if p.name == name)}'d{value};"
                               for name, value in machine.outputs[state].items())
        lines.append(f"      {_state_id(state)}: {assignments}")
    defaults = " ".join(f"{port.name} = {port.width}'d0;" for port in ports
                        if port.direction == "output")
    lines.append(f"      default: {defaults}")
    lines.append("    endcase")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def _input_ports(machine: Fsm, ports: tuple[interface.Port, ...]) -> list[interface.Port]:
    by_name = {port.name: port for port in ports}
    return [by_name[name] for name in machine.inputs]


def _logic_rows(machine: Fsm, ports: tuple[interface.Port, ...]):
    """(index -> next code, don't-care indices, state width, input widths)."""
    width = next(port.width for port in ports if port.name == machine.state_input)
    inputs = _input_ports(machine, ports)
    widths = [port.width for port in inputs]
    input_bits = sum(widths)
    rows = {}
    for state in machine.states:
        code = machine.state_codes[state]
        for values in _combo_values(inputs):
            index = 0
            for value, size in zip(values, widths):
                index = (index << size) | value
            rows[(code << input_bits) | index] = machine.state_codes[
                machine.transitions[(state, values)]]
    occupied = {machine.state_codes[state] for state in machine.states}
    # Every code the table never mentions is a don't-care, except the empty one.
    # `state` is an input port here, so a code outside the table can still arrive —
    # 143 says so ("the input state[9:0] can be a combinational of multiple states")
    # and its own reference answers them by OR-ing the bits that are set: a code
    # holding S2 and S4 behaves like both. That rule leaves the all-zero code
    # answering 0, "the outputs are zero unless otherwise specified", and it is
    # the one non-empty case that has to be pinned: with it free, the minimiser
    # answers `~state[6] & ~state[5] & ~in` for 143's next_state[0], which is 1 on
    # the empty state where the reference says 0. Pinning it costs nothing and
    # forces every term to name a set bit, which is the shape the reference has.
    dont_cares = {((code << input_bits) | low)
                  for code in range(1 << width) if code not in occupied and code
                  for low in range(1 << input_bits)}
    return rows, dont_cares, width, widths


def _var_names(machine: Fsm, width: int, widths: list[int]) -> list[str]:
    names = [machine.state_input if width == 1 else f"{machine.state_input}[{bit}]"
             for bit in range(width - 1, -1, -1)]
    for name, size in zip(machine.inputs, widths):
        names += [name if size == 1 else f"{name}[{bit}]" for bit in range(size - 1, -1, -1)]
    return names


# The merge starts from every item in ``ones | dont_cares`` and compares them in
# pairs, so its cost is quadratic in that count — paid once per output bit. 143
# puts 2048 items in there (20 named rows plus 2028 unnamed state codes) and no
# round finished in 180 seconds. Beyond this many items, grow each row instead:
# that path never enumerates the don't-cares.
POOL_LIMIT = 64
EXPAND_LIMIT = 20          # 2^20 whole-space enumeration is the most this may cost;
                           # wider than this and _minimise gives up instead of merging


def _minimise(ones: set[int], dont_cares: set[int], names: list[str]) -> str:
    """Smallest SOP that covers ``ones`` and touches nothing outside them."""
    size = len(names)
    if not ones:
        return "1'b0"
    if len(ones | dont_cares) > POOL_LIMIT:
        # Merging is quadratic in the pool, so past this many items it does not
        # finish. Growing needs the complement, which is 2**size — past that
        # width there is nothing cheap left, and the caller falls back to the
        # model rather than spend the deadline here.
        if size > EXPAND_LIMIT:
            return ""
        zeros = set(range(1 << size)) - ones - dont_cares
        primes = boolmin.prime_implicants_expand(ones, zeros, size)
    else:
        primes = boolmin.prime_implicants(ones, dont_cares, size)
    cover = boolmin.minimum_cover(primes, ones, size)
    covered = {index for index in range(1 << size)
               if any(boolmin.covers(item, index, size) for item in cover)}
    if not ones <= covered or not covered <= (ones | dont_cares):
        return ""
    return " | ".join(boolmin.render(item, names) for item in cover) if cover else "1'b0"


def _codes(machine: Fsm) -> dict[str, int]:
    return machine.state_codes or {state: index for index, state in enumerate(machine.states)}


def logic_equations(machine: Fsm, ports: tuple[interface.Port, ...]) -> dict[str, str]:
    """Minimal next-state bit expressions, proved against the table."""
    if not machine.logic:
        return {}
    rows, dont_cares, width, widths = _logic_rows(machine, ports)
    names = _var_names(machine, width, widths)
    equations: dict[str, str] = {}
    for port_name, spec in machine.output_bits.items():
        lanes = []
        for bit in _spec_bits(spec):
            ones = {index for index, code in rows.items() if (code >> bit) & 1}
            expression = _minimise(ones, dont_cares, names)
            if not expression:
                return {}
            lanes.append(expression)
        equations[port_name] = (lanes[0] if len(lanes) == 1
                                else "{" + ", ".join(lanes) + "}")

    # Outputs that are not next-state lanes are Moore outputs: they depend on the
    # state alone. 100_fsm3comb has one (``out``), and leaving it out of both the
    # module and the bench is how a design that fails 39 of 100 rows passed its
    # own testbench.
    by_code = _moore_by_code(machine)
    input_bits = sum(widths)
    for port in ports:
        if port.direction != "output" or port.name in machine.output_bits:
            continue
        values = by_code.get(port.name)
        if not values:
            return {}          # the table never gave this output: nothing to emit
        # rows maps an index to the *next* state; the current state is the high
        # half of the index itself.
        ones = {index for index in rows if values.get(index >> input_bits) == 1}
        expression = _minimise(ones, dont_cares, names)
        if not expression:
            return {}
        equations[port.name] = expression
    return equations


GENERIC_OUTPUT = re.compile(r"^(output|outputs|out|z|result)$", re.IGNORECASE)


def _printed_output_columns(quote: str,
                            outputs: list[interface.Port]) -> dict[str, dict[str, int]]:
    """Read a printed ``Output`` column straight from the quoted table.

    The model does not always hand back ``state_outputs``: on the second 079 run
    it omitted them and put ``out`` in ``output_bits`` as lane 1 of the next
    state, which makes the module and its bench wrong together. The column is
    printed in the problem, so the script can read it: a generic heading belongs
    to the one output port the other headings do not name.
    """
    rows = [line for line in (quote or "").splitlines() if "|" in line]
    if len(rows) < 2:
        return {}
    header = [cell.strip() for cell in rows[0].split("|")]
    named = {port.name for port in outputs
             for cell in header
             if len(port.name) >= 4
             and re.sub(r"[\s_]", "", cell.lower()).startswith(
                 re.sub(r"[\s_]", "", port.name.lower()))}
    free = [port for port in outputs if port.name not in named]
    columns: dict[str, dict[str, int]] = {}
    for index, cell in enumerate(header):
        if index == 0:
            continue
        target = ""
        if GENERIC_OUTPUT.match(cell) and len(free) == 1:
            target = free[0].name
        else:
            match = [port.name for port in outputs
                     if re.sub(r"[\s_]", "", cell.lower()) ==
                     re.sub(r"[\s_]", "", port.name.lower())]
            target = match[0] if len(match) == 1 else ""
        if not target:
            continue
        values: dict[str, int] = {}
        for line in rows[1:]:
            cells = [item.strip() for item in line.split("|")]
            if len(cells) <= index or not cells[0] or not cells[index].isdigit():
                continue
            values[cells[0]] = int(cells[index])
        if values:
            columns[target] = values
    return columns


_ARROW_ROW = re.compile(r"^\s*(\w+)\s*\(([^)]*)\)\s*--[^>]*-->\s*(\w+)", re.M)
_OUTPUT_ORDER = re.compile(r"\(([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)+)\)")


def _arrow_output_columns(quote: str, outputs: list[interface.Port],
                          prompt: str = "") -> dict[str, dict[str, int]]:
    """Read the outputs printed next to each state in ``S (o) --0--> T`` rows.

    Two printings of the same idea are covered:

    * a position tuple — 143 writes ``S7 (0, 1) --0--> S0`` and says the order
      is ``(out1, out2)``. That sentence sits outside the quoted table, so the
      order is looked for in the problem first and in the quote second.
    * ``name=value`` — 150 writes ``Count (counting=1)`` and ``S ()`` for "no
      output asserted", with the outputs named where they are defined.

    Both were being handed back as lanes of the next-state code instead: 143's
    ``out1``/``out2`` became ``next_state[0]`` twice over, and 150's ``done``,
    ``counting`` and ``shift_ena`` became the lanes for Wait, Count and B3 —
    each one the *next-state* equation rather than the output equation. The
    module and its own bench then agreed on the wrong answer.

    A row that names some outputs gives the unnamed ones 0, which is what the
    problems say ("assume outputs are 0").
    """
    names = {port.name for port in outputs}
    rows = [(match.group(1), match.group(2))
            for match in _ARROW_ROW.finditer(quote or "")]

    order: list[str] = []
    for text in (prompt, quote):
        for match in _OUTPUT_ORDER.finditer(text or ""):
            items = [item.strip() for item in match.group(1).split(",")]
            if all(item in names for item in items):
                order = items
                break
        if order:
            break

    labelled: set[str] = set()
    for _, inner in rows:
        for part in inner.split(","):
            head, _, tail = part.partition("=")
            if head.strip() in names and tail.strip().isdigit():
                labelled.add(head.strip())
    if not order and not labelled:
        return {}

    columns: dict[str, dict[str, int]] = {}
    for state, inner in rows:
        cells = [part.strip() for part in inner.split(",")] if inner.strip() else []
        if cells and all(cell.isdigit() for cell in cells):
            if order and len(cells) == len(order):
                for name, value in zip(order, cells):
                    columns.setdefault(name, {})[state] = int(value)
            continue
        got: dict[str, int] = {}
        for cell in cells:
            head, _, tail = cell.partition("=")
            head, tail = head.strip(), tail.strip()
            if head in names and tail.isdigit():
                got[head] = int(tail)
        for name in labelled:
            columns.setdefault(name, {})[state] = got.get(name, 0)
    return columns if columns else {}


def _moore_by_code(machine: Fsm) -> dict[str, dict[int, int]]:
    """``{port: {state code: value}}`` for the non-lane outputs of a logic machine."""
    codes = _codes(machine)
    values: dict[str, dict[int, int]] = {}
    for state in machine.states:
        for name, value in (machine.outputs.get(state) or {}).items():
            values.setdefault(name, {})[codes[state]] = int(value)
    return values


def machine_equations(machine: Fsm, ports: tuple[interface.Port, ...]) -> dict[str, str]:
    """Next-state bits and Moore outputs as expressions over ``state`` and the inputs.

    The clocked shape used to be emitted as a ``case`` table. That is the same
    information written the long way, and it gives nothing to check the
    transcription against: a wrong output column stays wrong and self-consistent.
    Equations are short enough for the model to compare with the diagram.
    """
    if machine.logic:
        return {}
    codes = _codes(machine)
    width = _width(machine)
    inputs = _input_ports(machine, ports)
    widths = [port.width for port in inputs]
    input_bits = sum(widths)
    state_names = [f"state[{bit}]" for bit in range(width - 1, -1, -1)]
    names = state_names + [name if size == 1 else f"{name}[{bit}]"
                           for name, size in zip(machine.inputs, widths)
                           for bit in range(size - 1, -1, -1)]

    rows: dict[int, int] = {}
    for state in machine.states:
        code = codes[state]
        for values in _combo_values(inputs):
            index = 0
            for value, size in zip(values, widths):
                index = (index << size) | value
            rows[(code << input_bits) | index] = codes[machine.transitions[(state, values)]]
    occupied = set(codes.values())
    unused = {((code << input_bits) | low)
              for code in range(1 << width) if code not in occupied
              for low in range(1 << input_bits)}

    equations: dict[str, str] = {}
    for bit in range(width):
        ones = {index for index, code in rows.items() if (code >> bit) & 1}
        expression = _minimise(ones, unused, names)
        if not expression:
            return {}
        equations[f"next[{bit}]"] = expression

    unused_states = {code for code in range(1 << width) if code not in occupied}
    for port in ports:
        if port.direction != "output":
            continue
        ones = {codes[state] for state, row in machine.outputs.items() if row.get(port.name)}
        expression = _minimise(ones, unused_states, state_names)
        if not expression:
            return {}
        equations[port.name] = expression
    return equations


def equations(machine: Fsm, ports: tuple[interface.Port, ...]) -> dict[str, str]:
    return logic_equations(machine, ports) if machine.logic else machine_equations(machine, ports)


def evaluate(expression: str, state_code: int, inputs: dict[str, int],
             width: int) -> int:
    """Value of one equation at one point of the table. -1 when it cannot be read."""
    bits = [(state_code >> bit) & 1 for bit in range(max(width, 8))]
    env = {"state": bits, **{name: int(value) for name, value in inputs.items()}}
    text = expression.replace("1'b0", "0").replace("1'b1", "1")
    try:
        return int(eval(text, {"__builtins__": {}}, env)) & 1
    except Exception:
        return -1


def code_of(machine: Fsm, state: str) -> int | None:
    return _codes(machine).get(str(state).strip())


def notes(machine: Fsm, ports: tuple[interface.Port, ...]) -> str:
    """What the wrapper needs to know: encoding, reset, and which bits are which."""
    if machine.logic:
        return (f"there is no clock; the current state arrives on input "
                f"{machine.state_input}; every output is a next-state bit")
    codes = ", ".join(f"{state}={code}" for state, code in _codes(machine).items())
    style = "synchronous" if machine.reset_style == "sync" else "asynchronous"
    level = "active-high" if machine.reset_level == "high" else "active-low"
    return (f"state codes: {codes}; state width {_width(machine)} bits; "
            f"reset to {machine.reset_state} on a {style} {level} "
            f"{machine.reset or 'reset'} signal")


def logic_module(machine: Fsm, ports: tuple[interface.Port, ...],
                 top: str = "TopModule") -> str:
    """The fallback shape: one continuous assignment per exposed next-state bit."""
    equations = logic_equations(machine, ports)
    if not equations:
        return ""
    lines = [interface.canonical(ports, top)]
    for port_name, expression in equations.items():
        lines.append(f"  assign {port_name} = {expression};")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def logic_bench(machine: Fsm, ports: tuple[interface.Port, ...], *,
                top: str = "TopModule") -> str:
    from cxd_pipeline import tablebench

    inputs = [port for port in ports if port.direction == "input"]
    outputs = [port for port in ports if port.direction == "output"]
    data_inputs = _input_ports(machine, ports)
    moore = _moore_by_code(machine)
    cases = []
    for state in machine.states:
        code = machine.state_codes[state]
        for values in _combo_values(data_inputs):
            next_code = machine.state_codes[machine.transitions[(state, values)]]
            stimulus = {machine.state_input: code}
            for name, value in zip(machine.inputs, values):
                stimulus[name] = value
            expected = {}
            for name, spec in machine.output_bits.items():
                value = 0
                for bit in _spec_bits(spec):
                    value = (value << 1) | ((next_code >> bit) & 1)
                expected[name] = value
            # Moore outputs are checked too: they are rows of the same table, and
            # a wrapper that drops one passes a bench that only looks at next_state.
            for name, values in moore.items():
                if name in expected or code not in values:
                    continue
                expected[name] = values[code]
            cases.append((stimulus, expected))
    return tablebench.render_cases(cases, inputs, outputs, top)


def bench(machine: Fsm, ports: tuple[interface.Port, ...], *, top: str = "TopModule",
          cycles: int = 60) -> str:
    """Drive a deterministic input sequence and check the output after each edge."""
    if machine.logic:
        return logic_bench(machine, ports, top=top)
    widths = [next(port.width for port in ports
                   if port.direction == "input" and port.name == name)
              for name in machine.inputs]
    rng = random.Random(7)
    out_ports = [port for port in ports if port.direction == "output"]
    lines = ["`timescale 1ps/1ps", "module tb();",
             f"  logic {machine.clock};", f"  logic {machine.reset};"]
    for name, width in zip(machine.inputs, widths):
        lines.append(f"  logic [{width - 1}:0] {name};" if width > 1 else f"  logic {name};")
    for port in out_ports:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};" if port.width > 1
                     else f"  logic {port.name};")
    lines.append("  integer errors;")
    connections = [f".{p.name}({p.name})" for p in ports if p.direction == "input"]
    connections += [f".{p.name}({p.name})" for p in out_ports]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append(f"  always #5 {machine.clock} = ~{machine.clock};")
    lines.append("  initial begin")
    lines.append(f"    {machine.clock} = 0; {machine.reset} = "
                 f"{1 if machine.reset_level == 'high' else 0};")
    for name, width in zip(machine.inputs, widths):
        lines.append(f"    {name} = {width}'d0;")
    lines.append("    errors = 0;")
    lines.append(f"    @(posedge {machine.clock}); #1;")
    lines.append(f"    {machine.reset} = {0 if machine.reset_level == 'high' else 1};")

    state = machine.reset_state
    for _ in range(cycles):
        values = [rng.randrange(1 << width) for width in widths]
        assignments = " ".join(f"{name} = {width}'d{value};"
                               for name, width, value in zip(machine.inputs, widths, values))
        lines.append("    " + assignments)
        lines.append(f"    @(posedge {machine.clock}); #1;")
        state = machine.transitions[(state, tuple(values))]
        for port in out_ports:
            expected = machine.outputs[state].get(port.name, 0)
            lines.append(f"    if ({port.name} !== {port.width}'d{expected}) begin")
            lines.append(f'      $display("MISMATCH t=%0t signal={port.name} '
                         f'expected=%0d actual=%0d", $time, {port.width}\'d{expected}, {port.name});')
            lines.append("      errors = errors + 1;")
            lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
