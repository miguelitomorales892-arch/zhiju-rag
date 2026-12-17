"""数据库引擎、连接资源与只读连通性检查。"""

from sqlalchemy import URL, Engine, create_engine, text

from zhiju.settings import Settings


def create_database_engine(settings: Settings) -> Engine:
    """创建延迟连接的引擎，密码按原值传递，不手工拼接 URL。"""
    url = URL.create(
        "postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=settings.postgres_db,
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 5,
            "options": "-c statement_timeout=5000",
        },
    )


def check_database_connection(engine: Engine) -> None:
    """执行只读查询；退出上下文时结束事务并归还连接，失败向调用方抛出。"""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1")).scalar_one()
