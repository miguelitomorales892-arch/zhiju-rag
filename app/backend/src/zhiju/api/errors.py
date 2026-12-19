"""统一错误响应，数据库异常和校验输入不暴露给调用者。"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from zhiju.chat.context import ContextBudgetError
from zhiju.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnauthenticatedError,
)
from zhiju.file_rag.vector_store import VectorStoreError
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.model_gateway.embeddings import EmbeddingError

logger = logging.getLogger(__name__)


async def domain_error_handler(request: Request, error: Exception) -> JSONResponse:
    """业务错误映射为一致状态；只允许预定义的非敏感消息。"""
    codes = {
        UnauthenticatedError: 401,
        ForbiddenError: 403,
        NotFoundError: 404,
        ConflictError: 409,
        RateLimitError: 429,
        VectorStoreError: 503,
        EmbeddingError: 503,
        ContextBudgetError: 422,
        DeepBudgetExceeded: 429,
    }
    status = codes[type(error)]
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    if isinstance(error, RateLimitError) and error.retry_after_seconds is not None:
        headers["Retry-After"] = str(error.retry_after_seconds)
    return JSONResponse(
        status_code=status,
        content={
            "detail": error.user_message
            if isinstance(error, DeepBudgetExceeded)
            else str(error)
        },
        headers=headers,
    )


async def database_error_handler(request: Request, error: Exception) -> JSONResponse:
    """只记录异常类名，不记录 SQL 参数或驱动文本。"""
    logger.warning("数据库操作失败：%s", type(error).__name__)
    return JSONResponse(
        status_code=503,
        content={"detail": "数据库暂不可用"},
        headers={"Cache-Control": "no-store"},
    )


async def validation_error_handler(request: Request, error: Exception) -> JSONResponse:
    """移除 Pydantic 错误里的 input/ctx，避免密码随 422 响应回显。"""
    if not isinstance(error, RequestValidationError):
        raise error
    details = [
        {"loc": item["loc"], "type": item["type"], "msg": item["msg"]}
        for item in error.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": details},
        headers={"Cache-Control": "no-store"},
    )


def register_error_handlers(app: FastAPI) -> None:
    """安装当前业务入口需要的错误转换。"""
    for error_type in (
        UnauthenticatedError,
        ForbiddenError,
        NotFoundError,
        ConflictError,
        RateLimitError,
        VectorStoreError,
        EmbeddingError,
        ContextBudgetError,
        DeepBudgetExceeded,
    ):
        app.add_exception_handler(error_type, domain_error_handler)
    app.add_exception_handler(SQLAlchemyError, database_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
