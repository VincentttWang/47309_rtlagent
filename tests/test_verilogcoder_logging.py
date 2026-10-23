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
