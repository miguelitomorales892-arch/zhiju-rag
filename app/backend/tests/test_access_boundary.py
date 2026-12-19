"""不依赖数据库服务的 HTTP 认证、限流和秘密输入边界。"""

from fastapi.testclient import TestClient

from zhiju.core.errors import RateLimitError
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.main import create_app
from zhiju.settings import Settings


def test_protected_routes_require_identity() -> None:
    with TestClient(create_app(Settings(_env_file=None))) as client:
        for path in ("/auth/me", "/users", "/knowledge-bases"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == "Bearer"


def test_invalid_login_does_not_echo_password() -> None:
    with TestClient(create_app(Settings(_env_file=None))) as client:
        response = client.post(
            "/auth/login", json={"username": "admin", "password": "p@5xx"}
        )
        assert response.status_code == 422
        assert "p@5xx" not in response.text
        assert "input" not in response.text


def test_only_known_retry_window_sets_retry_after() -> None:
    app = create_app(Settings(_env_file=None))

    @app.get("/limited")
    def limited(reason: str) -> None:
        if reason == "login":
            raise RateLimitError("登录请求过于频繁", retry_after_seconds=60)
        raise DeepBudgetExceeded(reason)

    with TestClient(app) as client:
        login = client.get("/limited?reason=login")
        assert login.status_code == 429 and login.headers["retry-after"] == "60"
        for reason, hint in (("daily_budget", "UTC"), ("request_budget", "缩小范围")):
            response = client.get("/limited", params={"reason": reason})
            assert response.status_code == 429 and hint in response.json()["detail"]
            assert "retry-after" not in response.headers
