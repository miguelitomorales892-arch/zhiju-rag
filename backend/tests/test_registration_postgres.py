"""使用独立测试库验证成员自助注册、会话保持与密码变更。"""

from test_documents_postgres import UploadContext
from test_documents_postgres import context as _context

context = _context


def test_browser_session_restores_and_only_accepts_same_origin_web_requests(
    context: UploadContext,
) -> None:
    client = context.client
    credentials = {"username": "member", "password": "test-only-password"}
    web = {"X-Zhiju-Client": "web"}
    assert client.post("/auth/session", json=credentials).status_code == 403
    response = client.post("/auth/session", json=credentials, headers=web)
    assert response.status_code == 204 and not response.content
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert f"max-age={context.settings.session_ttl_seconds}" in cookie
    assert client.get("/auth/me").status_code == 403
    assert client.get("/auth/me", headers=web).json()["username"] == "member"
    # 旧标签页、跨站请求以及明确携带无效 Bearer 的调用都不能借用 Cookie。
    for other, status in (
        ({"X-Zhiju-Account": "old"}, 401),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Authorization": "Bearer invalid"}, 401),
    ):
        assert client.post("/auth/logout", headers=web | other).status_code == status
    assert client.post("/auth/logout", headers=web).status_code == 204
    assert client.get("/auth/me", headers=web).status_code == 401


def test_registration_creates_an_active_member_without_approval(
    context: UploadContext,
) -> None:
    client = context.client
    request = {"username": "new_member", "password": "test-only-secret"}
    response = client.post("/auth/register", json={**request, "is_admin": True})
    assert response.status_code == 422 and request["password"] not in response.text
    response = client.post("/auth/register", json=request)
    assert response.status_code == 201 and not response.content and not response.cookies
    assert client.post("/auth/register", json=request).status_code == 409

    web = {"X-Zhiju-Client": "web"}
    assert client.post("/auth/session", json=request, headers=web).status_code == 204
    me = client.get("/auth/me", headers=web).json()
    assert me["username"] == request["username"] and me["is_active"]
    assert not me["is_admin"] and "password_hash" not in me
    assert client.get("/knowledge-bases", headers=web).status_code == 200
    assert client.get("/users", headers=web).status_code == 403

    disabled = client.patch(
        f"/users/{me['id']}", headers=context.admin, json={"is_active": False}
    )
    assert disabled.status_code == 200
    assert client.post("/auth/register", json=request).status_code == 409
    assert client.post("/auth/login", json=request).status_code == 401


def test_password_changes_revoke_only_the_target_sessions(
    context: UploadContext,
) -> None:
    client, admin, member = context.client, context.admin, context.member
    credentials = {"username": "member", "password": "test-only-password"}
    other_login = client.post("/auth/login", json=credentials).json()
    other_session = {"Authorization": "Bearer " + other_login["access_token"]}
    member_id = client.get("/auth/me", headers=member).json()["id"]
    admin_id = client.get("/auth/me", headers=admin).json()["id"]
    path = "/auth/change-password"
    change = {"current_password": "wrong-password", "new_password": "test-only-changed"}
    assert client.post(path, headers=member, json=change).status_code == 403
    change["current_password"] = credentials["password"]
    assert client.post(path, headers=member, json=change).status_code == 204
    for headers in (member, other_session):
        assert client.get("/auth/me", headers=headers).status_code == 401
    assert client.post("/auth/login", json=credentials).status_code == 401
    credentials["password"] = change["new_password"]
    login = client.post("/auth/login", json=credentials).json()
    changed = {"Authorization": "Bearer " + login["access_token"]}

    reset = {"new_password": "test-only-reset"}
    path = f"/users/{admin_id}/reset-password"
    assert client.post(path, headers=changed, json=reset).status_code == 403
    assert client.post(path, headers=admin, json=reset).status_code == 403
    path = f"/users/{member_id}/reset-password"
    assert client.post(path, headers=admin, json=reset).status_code == 204
    assert client.get("/auth/me", headers=changed).status_code == 401
    credentials["password"] = reset["new_password"]
    assert client.post("/auth/login", json=credentials).status_code == 200
    assert client.get("/auth/me", headers=context.other).status_code == 200
    assert client.get("/auth/me", headers=admin).status_code == 200
