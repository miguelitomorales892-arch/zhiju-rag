"""真实 PostgreSQL 的 S-02 HTTP 验收，仅允许显式配置的可丢弃测试库。"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from pytest import MonkeyPatch
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from zhiju.auth.service import check_login_limit, token_digest
from zhiju.core.errors import RateLimitError
from zhiju.db.models import AuthSession, KnowledgeBase, LoginLimit, User
from zhiju.db.session import create_database_engine
from zhiju.main import create_app
from zhiju.settings import Settings


def test_s02_http_access_lifecycle(monkeypatch: MonkeyPatch) -> None:
    """证明权限由服务端执行：角色、资源状态和令牌变化立即影响后续请求。"""
    config = os.environ.get("ZHIJU_MIGRATION_TEST_ENV")
    if not config:
        pytest.skip("需要已经迁移的独立临时 PostgreSQL")
    for key in (
        "APP_ENV",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=Path(config))
    assert settings.app_env == "test"
    assert settings.postgres_db.startswith("zhiju_migration_test_")
    assert settings.postgres_user == "migration_test"
    engine = create_database_engine(settings)
    password = "test-credential-not-real"
    try:
        # 此用例接在迁移用例之后，只清理明确指定的专用可丢弃库。
        with engine.begin() as connection:
            for model in (AuthSession, LoginLimit, KnowledgeBase, User):
                connection.execute(delete(model))
        with Session(engine) as session, session.begin():
            admin = User(
                username="admin",
                password_hash=PasswordHash.recommended().hash(password),
                is_admin=True,
            )
            session.add(admin)
            session.flush()
            admin_id = str(admin.id)
        with (
            patch("zhiju.main.create_database_engine", return_value=engine),
            TestClient(create_app(settings)) as client,
        ):

            def login_as(username: str) -> dict[str, str]:
                response = client.post(
                    "/auth/login", json={"username": username, "password": password}
                )
                assert response.status_code == 200, response.status_code
                assert response.headers["cache-control"] == "no-store"
                return {"Authorization": "Bearer " + response.json()["access_token"]}

            admin_headers = login_as("admin")
            raw_token = admin_headers["Authorization"].split()[1]
            with Session(engine) as session:
                stored = session.scalar(select(AuthSession.token_hash))
                assert stored == token_digest(raw_token) and stored != raw_token
            assert (
                client.get("/auth/me", headers=admin_headers).json()["is_admin"] is True
            )
            assert (
                client.patch(
                    f"/users/{admin_id}",
                    headers=admin_headers,
                    json={"is_active": False},
                ).status_code
                == 409
            )
            assert (
                client.patch(
                    f"/users/{admin_id}",
                    headers=admin_headers,
                    json={"is_admin": False},
                ).status_code
                == 409
            )
            member_ids: list[str] = []
            for name in ("reader_a", "reader_b"):
                response = client.post(
                    "/users",
                    headers=admin_headers,
                    json={"username": name, "password": password},
                )
                assert response.status_code == 201
                member_ids.append(response.json()["id"])
                assert "password" not in response.text
            assert (
                client.post(
                    "/users",
                    headers=admin_headers,
                    json={"username": "reader_a", "password": password},
                ).status_code
                == 409
            )
            headers_a, headers_b = login_as("reader_a"), login_as("reader_b")
            assert client.get("/users", headers=headers_a).status_code == 403
            assert (
                client.post(
                    "/users",
                    headers=headers_a,
                    json={
                        "username": "intruder",
                        "password": password,
                        "is_admin": True,
                    },
                ).status_code
                == 403
            )
            assert (
                client.patch(
                    f"/users/{member_ids[0]}",
                    headers=headers_a,
                    json={"is_admin": True},
                ).status_code
                == 403
            )
            assert (
                client.get("/users?limit=101", headers=admin_headers).status_code == 422
            )

            response = client.post(
                "/knowledge-bases",
                headers=admin_headers,
                json={"name": "共享技术资料", "project_tag": "sample"},
            )
            assert response.status_code == 201
            kb_id = response.json()["id"]
            path = f"/knowledge-bases/{kb_id}"
            for headers in (headers_a, headers_b):
                assert (
                    client.get(path, headers=headers).headers["cache-control"]
                    == "no-store"
                )
                assert (
                    client.get("/knowledge-bases", headers=headers).headers[
                        "cache-control"
                    ]
                    == "no-store"
                )
                assert client.get(path, headers=headers).status_code == 200
                assert len(client.get("/knowledge-bases", headers=headers).json()) == 1
                assert (
                    client.post(
                        "/knowledge-bases", headers=headers, json={"name": "越权"}
                    ).status_code
                    == 403
                )
                assert (
                    client.patch(
                        path, headers=headers, json={"name": "越权"}
                    ).status_code
                    == 403
                )
                assert client.delete(path, headers=headers).status_code == 403
            assert (
                client.post(
                    "/knowledge-bases",
                    headers=admin_headers,
                    json={"name": "共享技术资料"},
                ).status_code
                == 409
            )
            assert (
                client.post(
                    "/knowledge-bases", headers=admin_headers, json={"name": " bad "}
                ).status_code
                == 422
            )
            assert (
                client.patch(
                    path, headers=admin_headers, json={"status": "deleted"}
                ).status_code
                == 422
            )
            assert (
                client.patch(
                    path, headers=admin_headers, json={"name": None}
                ).status_code
                == 422
            )
            assert (
                client.patch(
                    path, headers=admin_headers, json={"status": "archived"}
                ).status_code
                == 200
            )
            assert client.get(path, headers=headers_a).status_code == 404
            assert client.get("/knowledge-bases", headers=headers_a).json() == []
            assert client.get(path, headers=admin_headers).status_code == 200
            response = client.patch(
                path,
                headers=admin_headers,
                json={
                    "status": "active",
                    "description": "更新说明",
                    "project_tag": None,
                },
            )
            assert (
                response.status_code == 200 and response.json()["project_tag"] is None
            )
            assert client.delete(path, headers=admin_headers).status_code == 204
            assert client.delete(path, headers=admin_headers).status_code == 204
            assert client.get(path, headers=admin_headers).status_code == 404
            assert (
                client.post(
                    "/knowledge-bases",
                    headers=admin_headers,
                    json={"name": "共享技术资料"},
                ).status_code
                == 201
            )

            # 停用撤销会话；重新启用不能复活旧令牌。
            assert (
                client.patch(
                    f"/users/{member_ids[0]}",
                    headers=admin_headers,
                    json={"is_active": False},
                ).status_code
                == 200
            )
            assert client.get("/auth/me", headers=headers_a).status_code == 401
            failed = client.post(
                "/auth/login", json={"username": "reader_a", "password": password}
            )
            unknown = client.post(
                "/auth/login", json={"username": "unknown_user", "password": password}
            )
            wrong = client.post(
                "/auth/login", json={"username": "admin", "password": "wrong-password"}
            )
            assert failed.status_code == unknown.status_code == wrong.status_code == 401
            assert failed.json() == unknown.json() == wrong.json()
            assert (
                client.patch(
                    f"/users/{member_ids[0]}",
                    headers=admin_headers,
                    json={"is_active": True},
                ).status_code
                == 200
            )
            assert client.get("/auth/me", headers=headers_a).status_code == 401
            headers_a = login_as("reader_a")
            assert client.post("/auth/logout", headers=headers_a).status_code == 204
            assert client.get("/auth/me", headers=headers_a).status_code == 401
            with engine.begin() as connection:
                connection.execute(
                    update(AuthSession)
                    .where(
                        AuthSession.token_hash
                        == token_digest(headers_b["Authorization"].split()[1])
                    )
                    .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                )
            assert client.get("/auth/me", headers=headers_b).status_code == 401

            # 角色不存进令牌：同一令牌提升后可管理、撤权后立即被拒绝。
            headers_b = login_as("reader_b")
            assert (
                client.patch(
                    f"/users/{member_ids[1]}",
                    headers=admin_headers,
                    json={"is_admin": True},
                ).status_code
                == 200
            )
            assert client.get("/users", headers=headers_b).status_code == 200
            assert (
                client.get("/users", headers=headers_b).headers["cache-control"]
                == "no-store"
            )
            assert (
                client.patch(
                    f"/users/{member_ids[1]}",
                    headers=admin_headers,
                    json={"is_admin": False},
                ).status_code
                == 200
            )
            assert client.get("/users", headers=headers_b).status_code == 403

            with engine.begin() as connection:
                connection.execute(delete(LoginLimit))
            for _ in range(5):
                assert (
                    client.post(
                        "/auth/login",
                        json={"username": "no_account", "password": password},
                    ).status_code
                    == 401
                )
            response = client.post(
                "/auth/login", json={"username": "no_account", "password": password}
            )
            assert (
                response.status_code == 429 and response.headers["retry-after"] == "60"
            )
            assert password not in response.text
            with engine.begin() as connection:
                connection.execute(
                    update(LoginLimit).values(
                        resets_at=datetime.now(UTC) - timedelta(seconds=1)
                    )
                )
            assert (
                client.post(
                    "/auth/login", json={"username": "no_account", "password": password}
                ).status_code
                == 401
            )
            # 轮换账号仍受来源窗口限制。
            with engine.begin() as connection:
                connection.execute(delete(LoginLimit))
            for index in range(20):
                assert (
                    client.post(
                        "/auth/login",
                        json={"username": f"missing_{index}", "password": password},
                    ).status_code
                    == 401
                )
            assert (
                client.post(
                    "/auth/login",
                    json={"username": "another_missing", "password": password},
                ).status_code
                == 429
            )
            with engine.begin() as connection:
                connection.execute(delete(LoginLimit))

            def concurrent_attempt(index: int) -> bool:
                try:
                    check_login_limit(engine, "concurrent_user", "test-source")
                except RateLimitError:
                    return False
                return True

            with ThreadPoolExecutor(max_workers=8) as executor:
                outcomes = list(executor.map(concurrent_attempt, range(8)))
            assert sum(outcomes) == 5
    finally:
        engine.dispose()
