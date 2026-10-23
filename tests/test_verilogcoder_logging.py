"""Every model call and every delivery keeps a record that can be read back."""
from __future__ import annotations

from verilogcoder import planner
from verilogcoder.client import Answer, Client


class NoCodeClient:
    """Answers, but never with a module."""

    def __init__(self) -> None:
        self.labels: list[str] = []

    def ask(self, prompt: str, **kwargs) -> Answer:
        self.labels.append(kwargs.get("label", "call"))
        return Answer(text="I cannot help with that.", ok=True, seconds=1.0)


def test_an_empty_plan_says_why(tmp_path):
    class TimeoutClient(NoCodeClient):
        def ask(self, prompt: str, **kwargs) -> Answer:
            return Answer(text="", error="model timeout", seconds=7.0)

    plan, seconds, note = planner.make_plan(TimeoutClient(), "spec")
    assert plan == [] and seconds == 7.0
    assert "model timeout" in note and "0 subtasks" in note


def test_completion_retries_once_when_no_module_came_back():
    client = NoCodeClient()
    module, steps = planner.write_module(client, "spec", [])
    assert module == ""
    assert [step["id"] for step in steps] == ["1", "retry"]
    assert steps[-1]["error"] == "no module block"
    assert client.labels == ["complete_1", "complete_retry"]


def test_every_call_is_written_to_the_log_dir(tmp_path):
    client = Client.__new__(Client)          # no network, no budget
    client.calls = 0
    client.log_dir = tmp_path
    client.model = "gpt-oss-20b"

    answer = client._record("plan", "PROMPT BODY", Answer(
        text="REPLY BODY", seconds=3.0, tokens_out=12, finish="stop", ok=True))
    assert answer.ok

    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["01_plan.txt"]
    text = (tmp_path / "01_plan.txt").read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("# plan model=gpt-oss-20b")
    assert "PROMPT BODY" in text and "REPLY BODY" in text


def test_logging_never_breaks_a_call(tmp_path):
    client = Client.__new__(Client)
    client.calls = 0
    client.log_dir = tmp_path / "missing" / "nested"
    client.model = "m"
    answer = client._record("plan", "p", Answer(text="t", ok=True))
    assert answer.text == "t"
    assert (tmp_path / "missing" / "nested" / "01_plan.txt").is_file()


def test_entry_leaves_a_readable_record(monkeypatch, tmp_path):
    """result.json, trace.jsonl and diagnostics must all be there at the end."""
    import json

    from verilogcoder import entry, loop

    in_dir = tmp_path / "in"
    in_dir.mkdir()
    (in_dir / "prompt.txt").write_text(" - input a\n - output y\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    def fake_solve(task, client, budget, workdir, **kwargs):
        task.record("plan", 1.0, True, "1 subtasks")
        (workdir / "llm").mkdir(parents=True, exist_ok=True)
        (workdir / "llm" / "01_plan.txt").write_text("exchange", encoding="utf-8")
        return loop.Result(module="module TopModule(input logic a, output logic y);\n"
                                  "  assign y = a;\nendmodule\n", reason="passed", passed=True)

    monkeypatch.setattr(loop, "solve", fake_solve)
    assert entry.solve(in_dir, out_dir) == 0

    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert result["passed"] is True and result["reason"] == "passed"
    assert (out_dir / "diagnostics" / "llm" / "01_plan.txt").is_file()
    trace = [json.loads(line) for line in
             (out_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert trace[0]["event"] == "start"
    assert any(event.get("name") == "plan" for event in trace if event["event"] == "stage")

