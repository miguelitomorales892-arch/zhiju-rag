"""离线检查 PostgreSQL 建表契约，不连接数据库或声称约束已执行。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Dialect
from sqlalchemy.schema import CreateIndex, CreateTable

from zhiju.db.models import Base


@pytest.fixture
def postgres_dialect() -> Dialect:
    """只取得驱动方言，不调用 connect，不读取 .env 或访问真实数据库。"""
    engine = create_engine("postgresql+psycopg://")
    try:
        return engine.dialect
    finally:
        engine.dispose()


def test_user_ddl_has_safe_defaults_and_account_constraints(
    postgres_dialect: Dialect,
) -> None:
    """数据库建表语句必须要求哈希、唯一登录名及普通账号默认身份。"""
    ddl = str(
        CreateTable(Base.metadata.tables["users"]).compile(dialect=postgres_dialect)
    )
    assert "id UUID NOT NULL" in ddl
    assert "password_hash TEXT NOT NULL" in ddl
    assert "UNIQUE (username)" in ddl
    assert "username ~ '^[a-z][a-z0-9_]{2,63}$'" in ddl
    assert "length(btrim(password_hash)) > 0" in ddl
    assert "is_admin BOOLEAN DEFAULT false NOT NULL" in ddl
    assert "is_active BOOLEAN DEFAULT true NOT NULL" in ddl
    assert "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL" in ddl


def test_knowledge_base_ddl_keeps_creator_and_lifecycle_constraints(
    postgres_dialect: Dialect,
) -> None:
    """创建人不可被级联删除，名称和状态在数据库层受约束。"""
    ddl = str(
        CreateTable(Base.metadata.tables["knowledge_bases"]).compile(
            dialect=postgres_dialect
        )
    )
    assert "FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE RESTRICT" in ddl
    assert "status VARCHAR(20) DEFAULT 'active' NOT NULL" in ddl
    assert (
        "status IN ('active', 'archived', 'deleting', 'delete_failed', 'deleted')"
        in ddl
    )
    assert "length(btrim(name)) > 0" in ddl
    assert "name = btrim(name)" in ddl


def test_only_deleted_knowledge_bases_release_the_name(
    postgres_dialect: Dialect,
) -> None:
    """部分唯一索引必须保留归档和删除失败记录的名称。"""
    table = Base.metadata.tables["knowledge_bases"]
    statements = [
        str(CreateIndex(index).compile(dialect=postgres_dialect))
        for index in table.indexes
    ]
    unique_statements = [sql for sql in statements if "CREATE UNIQUE INDEX" in sql]
    assert len(unique_statements) == 1
    assert "(name) WHERE status != 'deleted'" in unique_statements[0]


def test_metadata_sorts_accounts_before_knowledge_bases() -> None:
    """迁移可取得完整依赖顺序，元数据不会接管现有手工验证表。"""
    names = [table.name for table in Base.metadata.sorted_tables]
    assert names.index("users") < names.index("knowledge_bases")
    assert names.index("users") < names.index("auth_sessions")
    assert "persistence_check" not in names
    for table in Base.metadata.sorted_tables:
        assert all(constraint.name is not None for constraint in table.constraints)
