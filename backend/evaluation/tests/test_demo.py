"""可公开演示的安全输出与清晰来源。"""

import json
from pathlib import Path

import pytest
from evaluation.demo import demo_report, write_report


def test_demo_records_unknown_and_does_not_claim_real_measurement(
    tmp_path: Path,
) -> None:
    report = demo_report()
    assert (
        report["model_requests"] == 0 and report["run_kind"] == "offline_demonstration"
    )
    assert report["metrics"][0]["coverage"] == 0.5
    report["untrusted_text"] = "<script>alert('x')</script>"
    dest = tmp_path / "output"
    write_report(dest, report)
    assert json.loads((dest / "report.json").read_text(encoding="utf-8")) == report
    assert "<script>" not in (dest / "report.html").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_report(dest, report)
