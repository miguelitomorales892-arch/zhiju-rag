"""不依赖数据库服务的 HTTP 认证和秘密输入边界。"""

from fastapi.testclient import TestClient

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
