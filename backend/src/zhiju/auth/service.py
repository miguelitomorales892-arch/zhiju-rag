"""服务端登录会话、普通成员注册和账号维护。"""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from sqlalchemy import Engine, case, delete, func, select, text, update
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
from zhiju.db.audit import record_admin_action
from zhiju.db.models import AuthSession, LoginLimit, User

_hasher = PasswordHash.recommended()
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))


def token_digest(value: str) -> str:
    """高熵令牌仅保存摘要，不使用适用于低熵密码的存储方式。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _check_rate_limit(
    engine: Engine, action: str, limits: tuple[tuple[str, int], ...]
) -> None:
    """分别统计登录、注册和修改密码，失败的请求也占用当分钟额度。"""
    now = datetime.now(UTC)
    exceeded = False
    with Session(engine) as session, session.begin():
        session.execute(
            delete(LoginLimit).where(LoginLimit.resets_at < now - timedelta(days=1))
        )
        for key, maximum in sorted(limits):
            statement = insert(LoginLimit).values(
                key=token_digest(key), attempts=1, resets_at=now + timedelta(seconds=60)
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
        raise RateLimitError(
            f"{action}请求过于频繁，请一分钟后重试", retry_after_seconds=60
        )


def check_login_limit(engine: Engine, username: str, source: str) -> None:
    """每分钟账号最多 5 次、来源最多 20 次。"""
    _check_rate_limit(engine, "登录", (("user:" + username, 5), ("ip:" + source, 20)))


def _valid_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password, password_hash)
    except UnknownHashError:
        return False


def register(engine: Engine, username: str, password: str, source: str) -> None:
    """自助注册只创建普通成员，不覆盖同名账号或重新启用已停用的账号。"""
    _check_rate_limit(engine, "注册", (("register:" + source, 5),))
    validate_credentials(username, password)
    statement = (
        insert(User)
        .values(
            username=username,
            password_hash=_hasher.hash(password),
            is_active=True,
            is_admin=False,
        )
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    with engine.begin() as connection:
        if connection.scalar(statement) is None:
            raise ConflictError("用户名已被使用，请直接登录或换一个用户名")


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
        valid = _valid_password(password, user.password_hash if user else _dummy_hash)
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


def _revoke_sessions(session: Session, user_id: UUID) -> None:
    """先写入账号变更再撤销会话，包含同时使用旧密码登录的请求。"""
    session.flush()
    session.execute(delete(AuthSession).where(AuthSession.user_id == user_id))


def change_password(
    engine: Engine, user_id: UUID, current_password: str, new_password: str
) -> None:
    """核验原密码后修改本人密码，不能覆盖同时发生的管理员重置。"""
    _check_rate_limit(engine, "修改密码", ((f"password:{user_id}", 5),))
    with Session(engine) as session, session.begin():
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise UnauthenticatedError("请重新登录")
        if not _valid_password(current_password, user.password_hash):
            raise ForbiddenError("当前密码不正确")
        validate_credentials(user.username, new_password)
        if current_password == new_password:
            raise ConflictError("新密码不能与当前密码相同")
        changed = session.scalar(
            update(User)
            .where(
                User.id == user_id,
                User.is_active.is_(True),
                User.password_hash == user.password_hash,
            )
            .values(password_hash=_hasher.hash(new_password))
            .returning(User.id)
        )
        if changed is None:
            raise UnauthenticatedError("账号状态已变化，请重新登录")
        _revoke_sessions(session, user_id)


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
    """管理员创建启用账号，不覆盖同名账号。"""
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
        record_admin_action(
            session,
            actor_id,
            "创建管理员" if is_admin else "创建成员",
            "账号",
            user.id,
            user.username,
        )
    return user


def _managed_user(session: Session, actor_id: UUID, user_id: UUID) -> User:
    """串行处理管理员对账号状态、角色或密码的修改。"""
    session.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    require_admin(session, actor_id)
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("账号不存在")
    return user


def reset_password(
    engine: Engine, actor_id: UUID, user_id: UUID, new_password: str
) -> None:
    """管理员重置其他正式账号的密码，保留账号的停用状态和角色。"""
    if actor_id == user_id:
        raise ForbiddenError("请在个人中心验证当前密码后修改")
    password_hash = _hasher.hash(new_password)
    with Session(engine) as session, session.begin():
        user = _managed_user(session, actor_id, user_id)
        validate_credentials(user.username, new_password)
        user.password_hash = password_hash
        _revoke_sessions(session, user_id)
        record_admin_action(
            session, actor_id, "重置密码", "账号", user.id, user.username
        )


def update_user(
    engine: Engine,
    actor_id: UUID,
    user_id: UUID,
    is_admin: bool | None,
    is_active: bool | None,
) -> User:
    """串行维护角色/状态，保护最后一个启用管理员，停用即撤销所有会话。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        user = _managed_user(session, actor_id, user_id)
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
        if user.is_admin != next_admin:
            record_admin_action(
                session,
                actor_id,
                "设为管理员" if next_admin else "改为普通成员",
                "账号",
                user.id,
                user.username,
            )
        if user.is_active != next_active:
            record_admin_action(
                session,
                actor_id,
                "启用账号" if next_active else "停用账号",
                "账号",
                user.id,
                user.username,
            )
        user.is_admin, user.is_active = next_admin, next_active
        if not next_active:
            _revoke_sessions(session, user_id)
        session.flush()
    return user
