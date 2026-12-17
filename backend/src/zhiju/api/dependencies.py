"""HTTP 请求共享的连接、身份与管理员权限入口。"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from zhiju.auth.service import resolve_session
from zhiju.core.errors import ForbiddenError, UnauthenticatedError
from zhiju.db.models import User
from zhiju.model_gateway.chat import current_chat_circuit
from zhiju.model_gateway.retrieval_http import current_chat_transport, current_transport
from zhiju.settings import Settings

bearer = HTTPBearer(auto_error=False)
SESSION_COOKIE = "zhiju_session"


def get_database_engine(request: Request) -> Engine:
    """取得当前应用生命周期内的数据库连接池。"""
    engine = request.app.state.database_engine
    if not isinstance(engine, Engine):
        raise RuntimeError("数据库引擎尚未初始化")
    return engine


def get_settings(request: Request) -> Settings:
    """取得创建应用时已经验证的配置。"""
    settings = request.app.state.settings
    if not isinstance(settings, Settings):
        raise RuntimeError("应用配置尚未初始化")
    return settings


def require_browser_request(request: Request) -> None:
    """仅接受网页同源请求，禁止跨站表单用浏览器自动携带的身份操作。"""
    if (
        request.headers.get("x-zhiju-client") != "web"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        raise ForbiddenError("请从知据页面操作")


def get_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    """脚本继续使用 Bearer，有显式认证头时不回退到浏览器会话。"""
    if credentials is not None:
        return credentials.credentials
    cookie = request.cookies.get(SESSION_COOKIE)
    if not cookie or "authorization" in request.headers:
        raise UnauthenticatedError("请先登录")
    require_browser_request(request)
    return cookie


Database = Annotated[Engine, Depends(get_database_engine)]
Token = Annotated[str, Depends(get_token)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def get_current_user(
    engine: Database, token: Token, request: Request, response: Response
) -> User:
    """解析有效会话并检查账号当前仍启用。"""
    response.headers["Cache-Control"] = "no-store"
    user = resolve_session(engine, token)
    # 同一浏览器换号后，旧标签页不能用新账号的 Cookie 继续读写。
    expected = request.headers.get("x-zhiju-account")
    if expected is not None and expected != str(user.id):
        raise UnauthenticatedError("登录账号已切换，请刷新页面")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_admin(user: CurrentUser) -> User:
    """所有管理路由统一拒绝普通账号。"""
    if not user.is_admin:
        raise ForbiddenError("需要管理员权限")
    return user


AdminUser = Annotated[User, Depends(get_admin)]


async def get_runtime_settings(
    request: Request, engine: Database, base: AppSettings
) -> AsyncIterator[Settings]:
    """在请求任务中绑定连接池，检索线程继承上下文，配置仍按请求读取。"""
    from zhiju.model_gateway.configuration import get_effective_settings

    settings = await run_in_threadpool(get_effective_settings, engine, base)
    # 同一服务、同一回答模型共享冷却，不影响改用其他模型或管理员连接测试。
    circuit = request.app.state.chat_circuits[settings.llm_base_url, settings.llm_model]
    with (
        current_transport.set(request.app.state.retrieval_transport),
        current_chat_transport.set(request.app.state.chat_transport),
        current_chat_circuit.set(circuit),
    ):
        yield settings


RuntimeSettings = Annotated[Settings, Depends(get_runtime_settings)]
