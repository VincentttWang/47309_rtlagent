from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from fpga_agent.design_contract import DesignContract


@dataclass(frozen=True)
class MooreTableRow:
    state: str
    next_zero: str
    next_one: str
    output: int


@dataclass(frozen=True)
class ExplicitMooreTable:
    """A complete Moore table mechanically extracted from the public prompt."""

    input_signal: str
    output_signal: str
    rows: tuple[MooreTableRow, ...]
    encodings: tuple[tuple[str, str], ...]
    reset_state: str | None
    design_type: str

    @property
    def states(self) -> tuple[str, ...]:
        return tuple(row.state for row in self.rows)

    @property
    def encoding_map(self) -> dict[str, str]:
        return dict(self.encodings)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_prompt(self, contract: DesignContract) -> str:
        lines = [
            "MACHINE-EXTRACTED EXPLICIT MOORE FSM CONTRACT (AUTHORITATIVE):",
            "- provenance: mechanically parsed only from the public state table and public interface",
            f"- binary_input: {self.input_signal}",
            f"- moore_output: {self.output_signal}",
            f"- implementation_kind: {self.design_type}",
        ]
        if self.reset_state:
            lines.append(f"- reset_state: {self.reset_state}")
        if self.encodings:
            lines.append(
                "- public_state_encodings: "
                + ", ".join(f"{name}={value}" for name, value in self.encodings)
            )
        lines.append("- complete_transition_and_output_table:")
        lines.extend(
            f"  - state {row.state}: {self.input_signal}=0 -> {row.next_zero}; "
            f"{self.input_signal}=1 -> {row.next_one}; {self.output_signal}={row.output}"
            for row in self.rows
        )
        if contract.clock_ports:
            lines.append(
                f"- state_update_event: {contract.clock_edge or 'specified edge'} of "
                + ", ".join(contract.clock_ports)
            )
        if contract.reset_ports:
            lines.append(
                "- reset_event: "
                + ", ".join(contract.reset_ports)
                + f"; style={contract.reset_style or 'as specified'}; "
                + f"polarity={contract.reset_polarity or 'as specified'}"
            )
        lines.extend(
            [
                "- mandatory_rules:",
                "  - Treat input values 0 and 1 as mutually exclusive cases, never as a priority relationship.",
                "  - Preserve every table row independently; never replace per-state transitions with wildcard transitions.",
                "  - A Moore output is decoded from the current state, not the next state and not directly from the input.",
                "  - The table above is authoritative. A model-written plan may choose RTL structure or a private encoding only where the public prompt leaves it open, but it may not alter any transition, output, reset, event edge, or latency.",
            ]
        )
        return "\n".join(lines)

    def to_implementation_plan(self, contract: DesignContract) -> str:
        return self.to_prompt(contract) + (
            "\nIMPLEMENTATION PLAN (MACHINE-DERIVED):\n"
            "- Implement the complete authoritative table with total next-state and output assignments.\n"
            "- Use exactly one procedural owner for each state or output signal.\n"
            "- Keep legal table behavior unchanged when selecting a safe default for an unspecified/illegal state."
        )


_ROW_PATTERN = re.compile(
    r"^\s*([A-Za-z_]\w*)\s*\|\s*([A-Za-z_]\w*)\s*,\s*"
    r"([A-Za-z_]\w*)\s*\|\s*([01])\s*$"
)


def _parse_rows(prompt: str) -> tuple[MooreTableRow, ...]:
    rows: list[MooreTableRow] = []
    for line in prompt.splitlines():
        match = _ROW_PATTERN.match(line)
        if match:
            rows.append(
                MooreTableRow(
                    state=match.group(1),
                    next_zero=match.group(2),
                    next_one=match.group(3),
                    output=int(match.group(4)),
                )
            )
    states = [row.state for row in rows]
    state_set = set(states)
    if len(rows) < 2 or len(state_set) != len(rows):
        return ()
    if any(row.next_zero not in state_set or row.next_one not in state_set for row in rows):
        return ()
    return tuple(rows)


def _parse_complete_encodings(
    prompt: str, states: tuple[str, ...]
) -> tuple[tuple[str, str], ...]:
    found: dict[str, str] = {}
    for name, width, bits in re.findall(
        r"\b([A-Za-z_]\w*)\s*=\s*(\d+)'b([01_]+)\b", prompt
    ):
        clean_bits = bits.replace("_", "")
        if len(clean_bits) == int(width):
            found[name] = f"{width}'b{clean_bits}"
    if set(found) != set(states) or len(set(found.values())) != len(states):
        return ()
    return tuple((state, found[state]) for state in states)


def external_moore_ports(contract, encodings):
    """Bind public roles by legacy names or an unambiguous finite interface."""
    state=next((p for p in contract.ports if p.direction=='input' and p.name.lower()=='state'),None)
    successor=next((p for p in contract.ports if p.direction=='output' and p.name.lower() in {'next_state','nextstate'}),None)
    items=encodings.items() if isinstance(encodings,dict) else encodings
    widths={int(bits.split("'")[0]) for _,bits in items}
    if len(widths)==1 and not contract.clock_ports and not contract.reset_ports:
        width=next(iter(widths))
        inputs=[p for p in contract.ports if p.direction=='input' and p.width==width]
        outputs=[p for p in contract.ports if p.direction=='output' and p.width==width]
        if state is None and len(inputs)==1:state=inputs[0]
        if successor is None and state is not None and len(outputs)==1:successor=outputs[0]
    return state,successor


def extract_explicit_moore_table(
    prompt: str, contract: DesignContract
) -> ExplicitMooreTable | None:
    """Return only an unambiguous, complete public Moore table.

    Requiring a single binary behavioral input and output prevents a visually
    similar prose/table fragment from disabling the richer narrative planner.
    """

    if contract.operation != "finite_state_machine":
        return None
    if not re.search(r"\bMoore(?:-type)?\b", prompt, re.IGNORECASE):
        return None
    rows = _parse_rows(prompt)
    if not rows:
        return None

    states = tuple(row.state for row in rows)
    encodings = _parse_complete_encodings(prompt, states)

    state_input,next_output=external_moore_ports(contract,encodings)
    excluded_inputs = set(contract.clock_ports + contract.reset_ports)
    if state_input is not None:
        excluded_inputs.add(state_input.name)
    behavioral_inputs = [
        port
        for port in contract.ports
        if port.direction == "input" and port.name not in excluded_inputs
    ]
    behavioral_outputs = [
        port
        for port in contract.ports
        if port.direction == "output"
        and (next_output is None or port.name != next_output.name)
    ]
    if (
        len(behavioral_inputs) != 1
        or len(behavioral_outputs) != 1
        or behavioral_inputs[0].width != 1
        or behavioral_outputs[0].width != 1
    ):
        return None

    kind=('combinational' if state_input is not None and next_output is not None
          and not contract.clock_ports and not contract.reset_ports else contract.design_type)
    if kind == "combinational":
        if state_input is None or next_output is None or not encodings:
            return None
        if state_input.width != next_output.width:
            return None

    reset_state = contract.reset_target if contract.reset_target in set(states) else None
    return ExplicitMooreTable(
        input_signal=behavioral_inputs[0].name,
        output_signal=behavioral_outputs[0].name,
        rows=rows,
        encodings=encodings,
        reset_state=reset_state,
        design_type=kind,
    )
