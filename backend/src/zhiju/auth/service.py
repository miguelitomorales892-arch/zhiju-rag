"""服务端登录会话、登录节流和管理员账号维护。"""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from sqlalchemy import Engine, case, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from zhiju.auth.bootstrap import validate_credentials
from zhiju.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnauthenticatedError,
)
from zhiju.db.models import AuthSession, LoginLimit, User

_hasher = PasswordHash.recommended()
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))


def token_digest(value: str) -> str:
    """高熵令牌仅保存摘要，不使用适用于低熵密码的存储方式。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def check_login_limit(engine: Engine, username: str, source: str) -> None:
    """每分钟账号最多 5 次、来源最多 20 次；失败也提交计数。"""
    now = datetime.now(UTC)
    limits = sorted(
        ((token_digest("user:" + username), 5), (token_digest("ip:" + source), 20))
    )
    exceeded = False
    with Session(engine) as session, session.begin():
        session.execute(
            delete(LoginLimit).where(LoginLimit.resets_at < now - timedelta(days=1))
        )
        for key, maximum in limits:
            statement = insert(LoginLimit).values(
                key=key, attempts=1, resets_at=now + timedelta(seconds=60)
            )
            upsert = statement.on_conflict_do_update(
                index_elements=[LoginLimit.key],
                set_={
                    "attempts": case(
                        (LoginLimit.resets_at <= now, 1),
                        else_=func.least(LoginLimit.attempts + 1, maximum + 1),
                    ),
                    "resets_at": case(
                        (LoginLimit.resets_at <= now, now + timedelta(seconds=60)),
                        else_=LoginLimit.resets_at,
                    ),
                },
            ).returning(LoginLimit.attempts)
            attempts = session.execute(upsert).scalar_one()
            exceeded = exceeded or attempts > maximum
    if exceeded:
        raise RateLimitError("登录请求过于频繁，请一分钟后重试", retry_after_seconds=60)


def login(
    engine: Engine, username: str, password: str, source: str, ttl_seconds: int
) -> str:
    """检查密码并创建独立会话；未知、停用及错密统一失败。"""
    check_login_limit(engine, username, source)
    with Session(engine) as session, session.begin():
        # 与停用/改密写入互斥，避免账号停用后仍提交一个新会话。
        user = session.scalar(
            select(User).where(User.username == username).with_for_update(read=True)
        )
        try:
            valid = _hasher.verify(
                password, user.password_hash if user else _dummy_hash
            )
        except UnknownHashError:
            valid = False
        if not valid or user is None or not user.is_active:
            raise UnauthenticatedError("用户名或密码错误，或账号不可用")
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        session.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
        session.add(
            AuthSession(
                token_hash=token_digest(token),
                user_id=user.id,
                expires_at=now + timedelta(seconds=ttl_seconds),
            )
        )
    return token


def resolve_session(engine: Engine, token: str) -> User:
    """每次请求查询最新启用状态及角色，不信任客户端提供的身份。"""
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        raise UnauthenticatedError("请重新登录")
    with Session(engine) as session:
        user = session.scalar(
            select(User)
            .join(AuthSession)
            .where(
                AuthSession.token_hash == token_digest(token),
                AuthSession.expires_at > datetime.now(UTC),
                User.is_active.is_(True),
            )
        )
        if user is None:
            raise UnauthenticatedError("请重新登录")
        return user


def logout(engine: Engine, token: str) -> None:
    """撤销当前会话；不影响其他设备上的有效会话。"""
    with Session(engine) as session, session.begin():
        session.execute(
            delete(AuthSession).where(AuthSession.token_hash == token_digest(token))
        )


def require_admin(session: Session, actor_id: UUID) -> User:
    """在写事务内复查维护者身份；共享行锁阻止并发撤权穿透。"""
    actor = session.scalar(
        select(User).where(User.id == actor_id).with_for_update(read=True)
    )
    if actor is None or not actor.is_active or not actor.is_admin:
        raise ForbiddenError("需要启用的管理员账号")
    return actor


def list_users(engine: Engine, offset: int, limit: int) -> list[User]:
    """分页列出账号；HTTP 入口必须先验证管理员身份。"""
    with Session(engine) as session:
        return list(
            session.scalars(
                select(User)
                .order_by(User.created_at, User.id)
                .offset(offset)
                .limit(limit)
            )
        )


def create_user(
    engine: Engine, actor_id: UUID, username: str, password: str, is_admin: bool
) -> User:
    """管理员创建新账号，不提供自助注册，也不覆盖同名账号。"""
    validate_credentials(username, password)
    password_hash = _hasher.hash(password)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        require_admin(session, actor_id)
        if session.scalar(select(User.id).where(User.username == username)):
            raise ConflictError("用户名已存在")
        user = User(
            username=username,
            password_hash=password_hash,
            is_admin=is_admin,
            is_active=True,
        )
        session.add(user)
        session.flush()
    return user


def update_user(
    engine: Engine,
    actor_id: UUID,
    user_id: UUID,
    is_admin: bool | None,
    is_active: bool | None,
) -> User:
    """串行维护角色/状态，保护最后一个启用管理员，停用即撤销所有会话。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        require_admin(session, actor_id)
        user = session.get(User, user_id)
        if user is None:
            raise NotFoundError("账号不存在")
        next_admin = user.is_admin if is_admin is None else is_admin
        next_active = user.is_active if is_active is None else is_active
        if user.is_active and user.is_admin and not (next_admin and next_active):
            remaining = session.scalar(
                select(func.count())
                .select_from(User)
                .where(
                    User.is_admin.is_(True),
                    User.is_active.is_(True),
                    User.id != user_id,
                )
            )
            if not remaining:
                raise ConflictError("必须保留至少一个启用的管理员")
        user.is_admin, user.is_active = next_admin, next_active
        if not next_active:
            session.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
        session.flush()
    return user
