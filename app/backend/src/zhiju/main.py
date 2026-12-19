import os
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from zhiju.api.errors import register_error_handlers
from zhiju.api.no_store import NoStore
from zhiju.api.routes.auth import router as auth_router
from zhiju.api.routes.chat import router as chat_router
from zhiju.api.routes.conversations import router as conversations_router
from zhiju.api.routes.documents import router as documents_router
from zhiju.api.routes.health import router as health_router
from zhiju.api.routes.indexing import router as indexing_router
from zhiju.api.routes.knowledge_bases import router as knowledge_bases_router
from zhiju.api.routes.operations import router as operations_router
from zhiju.api.routes.scoped import router as scoped_router
from zhiju.api.routes.url_imports import router as url_imports_router
from zhiju.api.routes.users import router as users_router
from zhiju.api.upload_limit import UploadBodyLimit
from zhiju.chat.runtime import ChatRuntime
from zhiju.core.logging import configure_chat_logging
from zhiju.core.request_trace import RequestTrace
from zhiju.db.session import create_database_engine
from zhiju.model_gateway.chat import ChatCircuit
from zhiju.model_gateway.retrieval_http import BorrowedAsyncTransport, BorrowedTransport
from zhiju.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """为每个服务进程创建应用，测试可传入独立配置。"""
    if settings is None:
        env_file = os.environ.get("ZHIJU_ENV_FILE")
        if not env_file:
            raise RuntimeError("请使用 python -m zhiju --env-file 指定配置文件")
        settings = Settings(_env_file=env_file)

    # 配置已校验；引擎在 lifespan 内创建，避免热重载进程共享连接池。
    database_settings = settings
    configure_chat_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """等待问答任务收尾后再关闭当前应用的模型和数据库连接池。"""
        engine = create_database_engine(database_settings)
        app.state.database_engine = engine
        app.state.chat_circuits = defaultdict(ChatCircuit)
        app.state.chat_runtime = ChatRuntime(
            database_settings.llm_timeout_seconds,
            max_concurrent=database_settings.chat_max_concurrent,
        )
        # 允许相邻问答复用空闲连接，保持 HTTPX 默认容量和服务端断开检测。
        limits = httpx.Limits(
            max_connections=100, max_keepalive_connections=20, keepalive_expiry=60
        )
        transport = httpx.HTTPTransport(trust_env=False, limits=limits)
        chat_transport = httpx.AsyncHTTPTransport(trust_env=False, limits=limits)
        app.state.retrieval_transport = BorrowedTransport(transport)
        app.state.chat_transport = BorrowedAsyncTransport(chat_transport)
        try:
            yield
        finally:
            await app.state.chat_runtime.close()
            await chat_transport.aclose()
            await run_in_threadpool(transport.close)
            await run_in_threadpool(engine.dispose)
            app.state.database_engine = None

    app = FastAPI(title="知据 API", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        UploadBodyLimit,
        max_bytes=settings.upload_max_bytes * settings.upload_batch_limit + 1024 * 1024,
    )
    app.add_middleware(NoStore)
    app.add_middleware(RequestTrace)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(chat_router)
    app.include_router(conversations_router)
    app.include_router(scoped_router)
    app.include_router(users_router)
    app.include_router(knowledge_bases_router)
    app.include_router(documents_router)
    app.include_router(indexing_router)
    app.include_router(url_imports_router)
    app.include_router(operations_router)
    return app
