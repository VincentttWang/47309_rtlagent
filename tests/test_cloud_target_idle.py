from pathlib import PurePosixPath as P

from scripts.check_cloud_target_idle import belongs_to_target


def test_upload_guard_separates_code_trees_and_keeps_target_workers():
    target=P('/workspace/WYH_FPGA_SocChina/release')
    assert not belongs_to_target(P('/workspace/FPGA_SocChina_2026'),['python3','scripts/bench.py'],target)
    assert belongs_to_target(target,['python3','scripts/bench.py'],target)
    assert belongs_to_target(P('/var/tmp'),['python3',str(target/'tools/official_selftest/judge/veval-judge')],target)
    assert not belongs_to_target(target,['vllm','serve','/workspace/models/gpt-oss-20b'],target)
    assert not belongs_to_target(P('/workspace/WYH_FPGA_SocChina/release2'),['python3','scripts/bench.py'],target)
