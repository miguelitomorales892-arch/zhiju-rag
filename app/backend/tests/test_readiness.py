import pytest
from sqlalchemy import create_engine

from zhiju.core import readiness
from zhiju.settings import Settings


def test_readiness_distinguishes_dependency_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(readiness, "check_database_connection", lambda engine: None)
    monkeypatch.setattr(readiness, "check_redis", lambda settings: False)
    monkeypatch.setattr(readiness, "check_vector", lambda settings: True)
    result = readiness.check_dependencies(
        create_engine("sqlite://"), Settings(_env_file=None)
    )
    assert result["status"] == "degraded"
    assert result["database"] == "ok" and result["redis"] == "unavailable"
    assert result["qdrant"] == "ok" and result["models"] == "not_probed"
