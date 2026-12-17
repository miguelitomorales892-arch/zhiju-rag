import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from zhiju.api.dependencies import get_database_engine
from zhiju.db.session import check_database_connection

router = APIRouter(tags=["健康检查"])
logger = logging.getLogger(__name__)


@router.get("/health")
def check_health() -> dict[str, str]:
    """确认 API 可以响应请求，不检查数据库或模型服务。"""
    return {"status": "ok"}


@router.get("/health/database", responses={503: {"description": "数据库不可用"}})
def check_database_health(
    engine: Annotated[Engine, Depends(get_database_engine)],
) -> dict[str, str]:
    """在线程池中执行数据库检查，失败不暴露连接信息或底层异常文本。"""
    try:
        check_database_connection(engine)
    except SQLAlchemyError as error:
        logger.warning("数据库健康检查失败：%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="数据库暂不可用") from None
    return {"status": "ok", "database": "ok"}
