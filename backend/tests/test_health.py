from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool

from zhiju.main import create_app
from zhiju.settings import Settings


def test_health_returns_ok() -> None:
    """健康检查接口应返回 HTTP 200 和约定的状态信息。"""
    with TestClient(create_app(Settings(_env_file=None))) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"status": "ok"}


def test_database_health_executes_query_and_disposes_pool() -> None:
    """用独立内存库验证查询、响应和应用关闭时的资源释放。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with (
        patch("zhiju.main.create_database_engine", return_value=engine),
        patch.object(engine, "dispose", wraps=engine.dispose) as dispose,
    ):
        with TestClient(create_app(Settings(_env_file=None))) as client:
            response = client.get("/health/database")
        dispose.assert_called_once_with()
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_database_failure_returns_503_without_secrets() -> None:
    """连接失败时不泄漏驱动异常，API 存活检查仍然成功。"""
    engine = create_engine("sqlite://")
    with (
        patch("zhiju.main.create_database_engine", return_value=engine),
        patch.object(
            engine,
            "connect",
            side_effect=OperationalError(None, None, Exception("private-password")),
        ),
        TestClient(create_app(Settings(_env_file=None))) as client,
    ):
        response = client.get("/health/database")
        assert client.get("/health").json() == {"status": "ok"}
    assert response.status_code == 503
    assert response.json() == {"detail": "数据库暂不可用"}
    assert "private-password" not in response.text
