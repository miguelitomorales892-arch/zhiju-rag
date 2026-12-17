"""首个管理员的受控初始化；不承担登录或通用账号管理。"""

import re
from uuid import UUID

from pwdlib import PasswordHash
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from zhiju.db.models import User

_ADMIN_ID = select(User.id).where(User.is_admin.is_(True)).limit(1)


def admin_exists(engine: Engine) -> bool:
    """引导前只读检查，含停用管理员。创建时仍须加锁复查。"""
    with engine.connect() as connection:
        return connection.scalar(_ADMIN_ID) is not None


def validate_credentials(username: str, password: str) -> None:
    """检查初始化凭据；不裁剪、转换或在错误中回显密码。"""
    if re.fullmatch(r"[a-z][a-z0-9_]{2,63}", username) is None:
        raise ValueError("用户名须为 3～64 位小写字母、数字或下划线，并以字母开头")
    if not 6 <= len(password) <= 128:
        raise ValueError("密码长度须为 6～128 个字符")
    if not password.isprintable() or not password.strip():
        raise ValueError("密码不能全为空白或包含控制字符")


def create_first_admin(engine: Engine, username: str, password: str) -> UUID:
    """一次事务创建首个管理员并返回 ID；已有管理员/同名账号时拒绝。

    使用 PostgreSQL 表锁串行化初始化，检查和写入处于同一事务。
    包括停用管理员在内的现存管理员都阻止再次初始化，不作为恢复入口。
    调用方负责释放引擎；本函数负责提交或回滚自己的事务。
    """
    validate_credentials(username, password)
    # 在持锁前执行较慢的哈希计算，盐由库随机生成。
    password_hash = PasswordHash.recommended().hash(password)
    with Session(engine) as session, session.begin():
        # 首次引导的低频操作：同时阻止其他 INSERT/UPDATE，避免并发检查穿透。
        session.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        if session.scalar(_ADMIN_ID) is not None:
            raise ValueError("已存在管理员，不能重复初始化，也不会修改其密码或状态")
        if session.scalar(select(User.id).where(User.username == username).limit(1)):
            raise ValueError("用户名已存在，不会覆盖账号或将其提升为管理员")
        user = User(
            username=username,
            password_hash=password_hash,
            is_admin=True,
            is_active=True,
        )
        session.add(user)
        session.flush()
        user_id = user.id
    return user_id
