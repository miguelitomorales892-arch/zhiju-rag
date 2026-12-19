"""管理员创建账号、管理角色与状态、重置密码。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from zhiju.api.dependencies import AdminUser, Database
from zhiju.api.schemas.accounts import (
    ResetPasswordRequest,
    UserCreate,
    UserUpdate,
    UserView,
)
from zhiju.auth import service

router = APIRouter(prefix="/users", tags=["账号管理"])


@router.get("")
def list_users(
    admin: AdminUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[UserView]:
    """管理员分页查看账号。"""
    return [
        UserView.model_validate(user)
        for user in service.list_users(engine, offset, limit)
    ]


@router.post("", status_code=201)
def create_user(body: UserCreate, admin: AdminUser, engine: Database) -> UserView:
    """创建普通账号或管理员，返回值不包含密码信息。"""
    try:
        user = service.create_user(
            engine,
            admin.id,
            body.username,
            body.password.get_secret_value(),
            body.is_admin,
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="账号或密码不符合规则") from None
    return UserView.model_validate(user)


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(
    user_id: UUID, body: ResetPasswordRequest, admin: AdminUser, engine: Database
) -> None:
    """管理员重置其他账号的密码，撤销该账号全部登录会话。"""
    try:
        service.reset_password(
            engine, admin.id, user_id, body.new_password.get_secret_value()
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="新密码不符合规则") from None


@router.patch("/{user_id}")
def update_user(
    user_id: UUID, body: UserUpdate, admin: AdminUser, engine: Database
) -> UserView:
    """启用、停用或调整角色，禁止撤销最后一个启用管理员。"""
    return UserView.model_validate(
        service.update_user(engine, admin.id, user_id, body.is_admin, body.is_active)
    )
