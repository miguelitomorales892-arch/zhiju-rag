"""登录、当前身份与退出接口。"""

from fastapi import APIRouter, Request, Response

from zhiju.api.dependencies import AppSettings, CurrentUser, Database, Token
from zhiju.api.schemas.accounts import LoginRequest, LoginResponse, UserView
from zhiju.auth import service

router = APIRouter(prefix="/auth", tags=["登录与会话"])


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    engine: Database,
    settings: AppSettings,
) -> LoginResponse:
    """登录返回一次明文随机令牌；客户端通过 Bearer 提交后续请求。"""
    source = request.client.host if request.client else "unknown"
    token = service.login(
        engine,
        body.username,
        body.password.get_secret_value(),
        source,
        settings.session_ttl_seconds,
    )
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(access_token=token, expires_in=settings.session_ttl_seconds)


@router.get("/me")
def current_user(user: CurrentUser, response: Response) -> UserView:
    """只返回当前账号公开属性，不返回密码哈希或其他会话。"""
    response.headers["Cache-Control"] = "no-store"
    return UserView.model_validate(user)


@router.post("/logout", status_code=204)
def logout(user: CurrentUser, token: Token, engine: Database) -> Response:
    """撤销当前令牌。"""
    service.logout(engine, token)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
