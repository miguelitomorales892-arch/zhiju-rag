"""账号接口只输出必要信息，密码仅作为秘密输入。"""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

Username = Annotated[
    str, Field(min_length=3, max_length=64, pattern=r"^[a-z][a-z0-9_]{2,63}$")
]


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username
    password: SecretStr = Field(min_length=6, max_length=128)


class UserCreate(LoginRequest):
    is_admin: bool = False


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_password: SecretStr = Field(min_length=6, max_length=128)


class ChangePasswordRequest(ResetPasswordRequest):
    current_password: SecretStr = Field(min_length=6, max_length=128)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_admin: bool | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def require_change(self) -> Self:
        """省略表示不修改，但显式 null 不属于状态值。"""
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("至少提供一个非空角色或启用状态")
        return self


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    username: str
    is_admin: bool
    is_active: bool
    created_at: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
