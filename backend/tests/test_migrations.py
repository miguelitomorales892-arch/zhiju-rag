"""迁移离线契约：不需要实际数据库或开发凭据。"""

from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError


def test_initial_upgrade_sql_preserves_unmanaged_tables() -> None:
    """首次升级只新增业务表与版本记录，不能删除原有验证表。"""
    output = StringIO()
    config = Config(
        Path(__file__).resolve().parents[1] / "alembic.ini", output_buffer=output
    )
    command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    assert "CREATE TABLE users" in sql
    assert "CREATE TABLE knowledge_bases" in sql
    assert "CREATE TABLE alembic_version" in sql
    assert "persistence_check" not in sql
    assert "DROP TABLE" not in sql
    assert "ON DELETE RESTRICT" in sql
    assert "WHERE status != 'deleted'" in sql
    assert "ADD COLUMN source_dependencies JSONB DEFAULT '[]'::jsonb NOT NULL" in sql
    assert "CREATE TABLE admin_audit" in sql
    assert "ADD COLUMN index_request JSONB" in sql


def test_migration_history_has_one_initial_revision() -> None:
    """初始历史只有一个 head，且不存在丢失的前置版本。"""
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == ["0014"]
    assert scripts.get_revision("0014").down_revision == "0013"
    assert scripts.get_revision("0013").down_revision == "0012"
    assert scripts.get_revision("0001").down_revision is None
    assert scripts.get_revision("0002").down_revision == "0001"
    assert scripts.get_revision("0003").down_revision == "0002"


def test_online_migration_requires_explicit_env_file() -> None:
    """在线命令不能默认搜索 .env 或复用 API 的环境路径。"""
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    with pytest.raises(CommandError, match="env_file"):
        command.upgrade(config, "head")
