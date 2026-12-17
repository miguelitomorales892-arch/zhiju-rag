"""有界无计费依赖探测；进程存活不等于业务依赖可用。"""

import socket

import httpx
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from zhiju.db.session import check_database_connection
from zhiju.settings import Settings


def check_redis(settings: Settings) -> bool:
    """只发送RESP AUTH/PING；API不为探测引入worker专用依赖。"""

    def command(*args: str) -> bytes:
        parts = [item.encode() for item in args]
        return (
            b"*"
            + str(len(parts)).encode()
            + b"\r\n"
            + b"".join(
                b"$" + str(len(part)).encode() + b"\r\n" + part + b"\r\n"
                for part in parts
            )
        )

    try:
        with socket.create_connection(
            (settings.redis_host, settings.redis_port), timeout=2
        ) as connection:
            with connection.makefile("rb") as response:
                connection.sendall(
                    command("AUTH", settings.redis_password.get_secret_value())
                )
                if response.readline(1024) != b"+OK\r\n":
                    return False
                connection.sendall(command("PING"))
                return response.readline(1024) == b"+PONG\r\n"
    except OSError:
        return False


def check_vector(settings: Settings) -> bool:
    """使用部署认证检查Qdrant就绪状态，失败不输出响应内容。"""
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=2) as client:
            return (
                client.get(
                    settings.qdrant_url.rstrip("/") + "/readyz",
                    headers={"api-key": settings.qdrant_api_key.get_secret_value()},
                ).status_code
                == 200
            )
    except httpx.HTTPError, ValueError:
        return False


def check_dependencies(engine: Engine, settings: Settings) -> dict[str, str]:
    """分别报告存储可用性；模型明确标记为未探测。"""
    try:
        check_database_connection(engine)
        database = True
    except SQLAlchemyError:
        database = False
    redis, qdrant = check_redis(settings), check_vector(settings)
    return {
        "status": "ready" if database and redis and qdrant else "degraded",
        "database": "ok" if database else "unavailable",
        "redis": "ok" if redis else "unavailable",
        "qdrant": "ok" if qdrant else "unavailable",
        "models": "not_probed",
    }
