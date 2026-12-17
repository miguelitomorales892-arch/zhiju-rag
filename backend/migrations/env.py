"""Alembic 环境：显式读取配置，离线 SQL 不需要数据库凭据。"""

import logging
from pathlib import Path

from alembic import context
from alembic.util import CommandError
from sqlalchemy.schema import SchemaItem

from zhiju.db.models import Base
from zhiju.db.session import create_database_engine
from zhiju.settings import Settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
target_metadata = Base.metadata


def include_object(
    object_: SchemaItem,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """不自动删除模型以外的表；有意删业务表时必须另写并审阅迁移。"""
    return not (type_ == "table" and reflected and compare_to is None)


def run_migrations_offline() -> None:
    """只输出 PostgreSQL SQL，不加载 .env，不建立连接。"""
    context.configure(
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """使用明确指定的配置文件执行迁移，并始终释放引擎。"""
    env_path = context.get_x_argument(as_dictionary=True).get("env_file")
    if not env_path:
        raise CommandError("请通过 -x env_file=路径 显式指定数据库配置")
    env_file = Path(env_path).resolve()
    if not env_file.is_file():
        raise CommandError("env_file 指定的配置文件不存在")
    settings = Settings(_env_file=env_file)
    engine = create_database_engine(settings)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                include_object=include_object,
                compare_type=True,
                compare_server_default=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
