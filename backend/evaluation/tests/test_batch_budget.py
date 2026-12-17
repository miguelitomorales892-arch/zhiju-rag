"""本地评分进程的持久物理次数预算，失败不退款且不得自动重发。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from evaluation.batch_budget import BatchBudget


def test_concurrent_reservations_never_exceed_cap(tmp_path: Path) -> None:
    ledger = BatchBudget.create(
        tmp_path / "budget.db", {"chat": 3}, manifest_sha256="a" * 64
    )

    def attempt(index: int) -> bool:
        try:
            ledger.reserve("chat", str(index))
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(20))) == 3
    assert ledger.snapshot()["used"] == {"chat": 3}


def test_failure_stops_all_components_and_used_count_persists(tmp_path: Path) -> None:
    path = tmp_path / "budget.db"
    ledger = BatchBudget.create(
        path, {"chat": 2, "embedding": 2}, manifest_sha256="a" * 64
    )
    ledger.reserve("chat", "request-1")
    ledger.stop("network_failure")
    reopened = BatchBudget(path, manifest_sha256="a" * 64)
    assert reopened.snapshot()["used"]["chat"] == 1
    with pytest.raises(ValueError):
        reopened.reserve("embedding", "request-2")
    with pytest.raises(ValueError):
        BatchBudget(path, manifest_sha256="b" * 64)
    with pytest.raises(FileExistsError):
        BatchBudget.create(path, {"chat": 2}, manifest_sha256="a" * 64)


def test_same_request_cannot_be_reserved_twice(tmp_path: Path) -> None:
    ledger = BatchBudget.create(
        tmp_path / "budget.db", {"chat": 3}, manifest_sha256="a" * 64
    )
    ledger.reserve("chat", "once")
    with pytest.raises(ValueError):
        ledger.reserve("chat", "once")
    assert ledger.snapshot()["used"]["chat"] == 1
