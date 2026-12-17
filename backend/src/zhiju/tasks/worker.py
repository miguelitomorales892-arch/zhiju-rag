"""Linux Celery worker 与周期调度入口，环境仅由容器注入。"""

import sys
from urllib.parse import quote
from uuid import UUID

from celery import Celery  # type: ignore[import-untyped]  # 官方 Celery 尚无完整类型存根。
from sqlalchemy import text

from zhiju.db.session import create_database_engine
from zhiju.file_rag.ocr import OcrOptions
from zhiju.knowledge_base.documents import pending_dispatches, process_upload
from zhiju.knowledge_base.index_cleanup import cleanup_indexes
from zhiju.knowledge_base.indexing import (
    pending_indexes,
    process_index,
    queue_approved_uploads,
)
from zhiju.model_gateway.configuration import get_effective_settings
from zhiju.settings import Settings


def process_document(upload_id: str) -> None:
    """只接收申请 ID，不把资料或密码写入队列消息。"""
    settings = Settings(_env_file=None)
    engine = create_database_engine(settings)
    try:
        process_upload(
            engine,
            settings.data_root,
            UUID(upload_id),
            settings.upload_max_bytes,
            OcrOptions(
                enabled=settings.ocr_enabled,
                model_dir=settings.ocr_model_dir,
                min_native_chars=settings.ocr_min_native_chars,
                low_score=settings.ocr_low_score,
                force=settings.ocr_force,
            ),
        )
    finally:
        engine.dispose()


def dispatch_documents() -> None:
    """取持久任务记录后发送；发送失败时下个调度窗口会再次尝试。"""
    settings = Settings(_env_file=None)
    engine = create_database_engine(settings)
    try:
        queue_approved_uploads(engine, get_effective_settings(engine, settings))
        for generation_id in pending_indexes(engine):
            celery_app.send_task("zhiju.process_index", args=[str(generation_id)])
        for upload_id in pending_dispatches(engine):
            celery_app.send_task("zhiju.process_document", args=[str(upload_id)])
    finally:
        engine.dispose()


def cleanup_index_task() -> None:
    """每次最多一代次；独立任务与全局非阻塞锁避免故障清理耗尽worker。

    版本核验、集合检查、删除共至多三次 Qdrant 请求；单次至多60秒，
    整项任务仍受135/150秒软/硬总上限约束，超时由持久状态后续重试。
    advisory lock 只占连接，不开启长事务；竞争任务立即退出。
    """
    settings = Settings(_env_file=None)
    engine = create_database_engine(settings)
    try:
        with engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            acquired = connection.scalar(
                text("SELECT pg_try_advisory_lock(7410290401)")
            )
            if not acquired:
                return
            try:
                cleanup_indexes(engine, settings, batch_size=1)
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(7410290401)"))
    finally:
        engine.dispose()


def process_index_task(generation_id: str) -> None:
    """索引消息仅携带代次 ID。"""
    settings = Settings(_env_file=None)
    engine = create_database_engine(settings)
    try:
        process_index(
            engine, get_effective_settings(engine, settings), UUID(generation_id)
        )
    finally:
        engine.dispose()


def create_celery() -> Celery:
    """创建仅使用 JSON 的任务应用，不允许 pickle 消息。"""
    settings = Settings(_env_file=None)
    password = settings.redis_password.get_secret_value()
    if not password:
        raise RuntimeError("后台任务必须配置 Redis 密码")
    url = f"redis://:{quote(password, safe='')}@{settings.redis_host}:{settings.redis_port}/{settings.redis_db}"
    app = Celery("zhiju", broker=url)
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_default_queue="zhiju-ingestion-v1",
        broker_transport_options={
            "visibility_timeout": 180,
            "socket_timeout": 5,
            "socket_connect_timeout": 5,
        },
        broker_connection_retry_on_startup=True,
        task_soft_time_limit=60,
        task_time_limit=90,
        beat_schedule={
            "dispatch-pending": {"task": "zhiju.dispatch_documents", "schedule": 5.0},
            "cleanup-indexes": {"task": "zhiju.cleanup_indexes", "schedule": 10.0},
        },
    )
    app.task(name="zhiju.process_index", soft_time_limit=3300, time_limit=3360)(
        process_index_task
    )
    app.task(name="zhiju.cleanup_indexes", soft_time_limit=135, time_limit=150)(
        cleanup_index_task
    )
    app.task(name="zhiju.process_document", soft_time_limit=320, time_limit=330)(
        process_document
    )
    app.task(name="zhiju.dispatch_documents")(dispatch_documents)
    return app


# 只在 worker 专用入口加载；API 不导入此模块，也不依赖 Celery。
celery_app = create_celery()


def main() -> None:
    """使用受控参数启动单独 worker 或 beat，不接收任意 shell 命令。"""
    if len(sys.argv) != 2 or sys.argv[1] not in ("worker", "beat"):
        raise SystemExit("用法：python -m zhiju.tasks.worker worker|beat")
    if sys.argv[1] == "worker":
        celery_app.worker_main(
            [
                "worker",
                "--loglevel=WARNING",
                "--concurrency=2",
                "--without-gossip",
                "--without-mingle",
            ]
        )
    else:
        celery_app.start(
            ["beat", "--loglevel=WARNING", "--schedule=/tmp/zhiju-beat.db"]
        )


if __name__ == "__main__":
    main()
