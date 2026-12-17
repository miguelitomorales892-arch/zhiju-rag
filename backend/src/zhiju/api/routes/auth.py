"""成员注册、浏览器与 API 登录、当前身份和密码维护。"""

from fastapi import APIRouter, HTTPException, Request, Response

from zhiju.api.dependencies import (
    SESSION_COOKIE,
    AppSettings,
    CurrentUser,
    Database,
    Token,
    require_browser_request,
)
from zhiju.api.schemas.accounts import (
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    UserView,
)
from zhiju.auth import service

router = APIRouter(prefix="/auth", tags=["登录与会话"])


@router.post("/register", status_code=201)
def register(body: LoginRequest, request: Request, engine: Database) -> Response:
    """创建可以立即登录的普通成员，登录仍通过统一会话入口。"""
    try:
        service.register(
            engine,
            body.username,
            body.password.get_secret_value(),
            request.client.host if request.client else "unknown",
        )
    except ValueError:
        raise HTTPException(422, "用户名或密码不符合规则") from None
    return Response(status_code=201)


def _login(
    body: LoginRequest, request: Request, engine: Database, settings: AppSettings
) -> str:
    return service.login(
        engine,
        body.username,
        body.password.get_secret_value(),
        request.client.host if request.client else "unknown",
        settings.session_ttl_seconds,
    )


@router.post("/login")
def login(
    body: LoginRequest, request: Request, engine: Database, settings: AppSettings
) -> LoginResponse:
    """脚本登录返回一次明文随机令牌，后续通过 Bearer 提交。"""
    token = _login(body, request, engine, settings)
    return LoginResponse(access_token=token, expires_in=settings.session_ttl_seconds)


@router.post("/session", status_code=204)
def browser_login(
    body: LoginRequest, request: Request, engine: Database, settings: AppSettings
) -> Response:
    """网页端仅下发 HttpOnly Cookie，与数据库中的绝对过期时间一致。"""
    require_browser_request(request)
    token = _login(body, request, engine, settings)
    response = Response(status_code=204)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.app_env == "production" or request.url.scheme == "https",
        samesite="strict",
    )
    return response


@router.get("/me")
def current_user(user: CurrentUser, response: Response) -> UserView:
    """只返回当前账号公开属性，不返回密码哈希或其他会话。"""
    response.headers["Cache-Control"] = "no-store"
    return UserView.model_validate(user)


def _end_session(request: Request) -> Response:
    response = Response(status_code=204)
    if "authorization" not in request.headers:
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")
    return response


@router.post("/change-password", status_code=204)
def change_password(
    body: ChangePasswordRequest, user: CurrentUser, request: Request, engine: Database
) -> Response:
    """核对原密码，变更成功后所有已登录设备都需要重新登录。"""
    try:
        service.change_password(
            engine,
            user.id,
            body.current_password.get_secret_value(),
            body.new_password.get_secret_value(),
        )
    except ValueError:
        raise HTTPException(422, "请使用符合要求且与原密码不同的新密码") from None
    return _end_session(request)


@router.post("/logout", status_code=204)
def logout(
    user: CurrentUser, token: Token, engine: Database, request: Request
) -> Response:
    """撤销当前令牌。"""
    service.logout(engine, token)
    return _end_session(request)
