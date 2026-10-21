"""契约准入检查：只有形式来源、通过校验、且真的解析出表格或状态机时才准放行。

读题结果绝大多数是散文直译或模型推断，这类契约一旦进提示词，模型会当成
机器审过的结论去抄。这里的用例固定住"什么情况下必须挡下"，避免以后调整
白名单或校验条件时静默放开。
"""

from pathlib import Path

import pytest

from fpga_agent import deterministic_context as gate


class _Context:
    def __init__(self, table_kinds=(), fsm=None):
        self.table_kinds = list(table_kinds)
        self.artifacts = {"fsm": fsm} if fsm is not None else {}


class _Spec:
    def __init__(self, *, ok=True, verified=True, source="table", context=None,
                 spec_text="TABLE CONTRACT BODY\n", notes=()):
        self.ok = ok
        self.verified = verified
        self.source = source
        self.context = _Context() if context is None else context
        self.spec_text = spec_text
        self.notes = list(notes)
        self.dumped = None

    def dump(self, run_dir: Path) -> None:
        self.dumped = Path(run_dir)
        Path(run_dir).mkdir(parents=True, exist_ok=True)
        (Path(run_dir) / "contract_spec.md").write_text(self.spec_text, encoding="utf-8")


def _install(monkeypatch, spec=None, error=None):
    def build(task_id, prompt):
        if error is not None:
            raise error
        return spec

    monkeypatch.setattr(gate, "_load_build_spec", lambda: build)


def test_formal_verified_table_contract_is_injected(monkeypatch):
    spec = _Spec(context=_Context(table_kinds=["kmap"]))
    _install(monkeypatch, spec)

    suffix, metadata = gate.build_contract_context("t", "prompt")

    assert suffix.startswith(gate.CONTRACT_HEADER)
    assert "TABLE CONTRACT BODY" in suffix
    assert metadata["accepted"] is True
    assert metadata["status"] == "accepted"
    assert metadata["source"] == "table"
    assert metadata["table_kinds"] == ["kmap"]


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"source": "prose_direct"}, id="prose-direct-not-formal"),
        pytest.param({"source": "model"}, id="model-reading-not-formal"),
        pytest.param({"verified": False}, id="unverified"),
        pytest.param({"ok": False}, id="reader-failed"),
        pytest.param({"context": _Context()}, id="no-table-no-fsm"),
        pytest.param({"context": _Context(table_kinds=["free_text"])}, id="unknown-table-kind"),
    ],
)
def test_contract_is_withheld_unless_every_gate_passes(monkeypatch, kwargs):
    spec = _Spec(**kwargs)
    _install(monkeypatch, spec)

    suffix, metadata = gate.build_contract_context("t", "prompt")

    assert suffix == ""
    assert metadata["accepted"] is False
    assert metadata["status"] == "rejected_or_unavailable"
    # 挡下不等于丢弃：来源与校验状态仍要留痕，便于事后核对为什么没注入。
    assert metadata["source"] == spec.source
    assert metadata["verified"] is spec.verified


def test_sequential_structure_without_table_kind_is_enough(monkeypatch):
    # 状态表在题面里是箭头图而不是表格时，table_kinds 为空，但状态机结构本身
    # 已经是形式来源，不能因为"没识别出表格"就整份挡掉。
    spec = _Spec(context=_Context(fsm={"states": ["A", "B"]}))
    _install(monkeypatch, spec)

    suffix, metadata = gate.build_contract_context("t", "prompt")

    assert suffix.startswith(gate.CONTRACT_HEADER)
    assert metadata["accepted"] is True
    assert metadata["table_kinds"] == []


def test_missing_context_never_authorises_injection(monkeypatch):
    spec = _Spec(context=_Context())
    spec.context = None
    _install(monkeypatch, spec)

    suffix, metadata = gate.build_contract_context("t", "prompt")

    assert suffix == ""
    assert metadata["accepted"] is False
    assert metadata["table_kinds"] == []


def test_reader_crash_returns_empty_suffix_instead_of_breaking_generation(monkeypatch):
    _install(monkeypatch, error=RuntimeError("reader exploded"))

    suffix, metadata = gate.build_contract_context("t", "prompt")

    assert suffix == ""
    assert metadata["accepted"] is False
    assert metadata["status"] == "unavailable"
    assert "reader exploded" in metadata["error"]


def test_accepted_contract_is_dumped_next_to_its_metadata(monkeypatch, tmp_path):
    spec = _Spec(context=_Context(table_kinds=["truth"]))
    _install(monkeypatch, spec)
    run_dir = tmp_path / "initial_generation"

    _, metadata = gate.build_contract_context("t", "prompt", run_dir)

    assert metadata["accepted"] is True
    assert (run_dir / "deterministic_understanding.json").is_file()
    assert spec.dumped == run_dir / "deterministic_understanding"


def test_rejected_read_still_records_metadata_in_a_fresh_directory(monkeypatch, tmp_path):
    # 调用方可能给一个还没建的运行目录。挡下契约时如果不建目录，写元数据会抛
    # 异常，而且异常发生在兜底分支里，会直接冒到生成流程。
    _install(monkeypatch, _Spec(source="prose_direct"))
    run_dir = tmp_path / "not" / "created" / "yet"

    suffix, metadata = gate.build_contract_context("t", "prompt", run_dir)

    assert suffix == ""
    assert metadata["status"] == "rejected_or_unavailable"
    recorded = run_dir / "deterministic_understanding.json"
    assert recorded.is_file()
    assert '"accepted": false' in recorded.read_text(encoding="utf-8")
