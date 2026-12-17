"""显式选择的临时 PostgreSQL 集成检查；默认跳过，不使用开发数据库。"""

import os
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pwdlib import PasswordHash
from pytest import MonkeyPatch
from sqlalchemy import Engine, delete, insert, inspect, select, text, update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from zhiju.auth.bootstrap import create_first_admin
from zhiju.db.models import ConversationTurn, KnowledgeBase, User
from zhiju.db.session import create_database_engine
from zhiju.settings import Settings


def test_postgres_migration_roundtrip_and_constraints(monkeypatch: MonkeyPatch) -> None:
    """在空的专用测试库验证真实约束与迁移，同时保留非托管表。"""
    env_path = os.environ.get("ZHIJU_MIGRATION_TEST_ENV")
    if not env_path:
        pytest.skip("需要 ZHIJU_MIGRATION_TEST_ENV 指向独立临时 PostgreSQL 配置")
    env_file = Path(env_path).resolve()
    # 覆盖通用测试 fixture 的虚构值，仅从显式指定的测试文件取连接信息。
    for name in (
        "APP_ENV",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=env_file)
    assert settings.app_env == "test", "拒绝操作非测试环境"
    assert settings.postgres_db.startswith("zhiju_migration_test_"), (
        "测试库名必须使用专用前缀"
    )
    assert settings.postgres_user == "migration_test", "测试必须使用独立账号"
    config = Config(
        Path(__file__).resolve().parents[1] / "alembic.ini",
        cmd_opts=Namespace(x=[f"env_file={env_file}"]),
    )
    engine = create_database_engine(settings)
    try:
        assert inspect(engine).get_table_names() == [], "集成验证只接受空的临时测试库"
        with engine.begin() as connection:
            connection.execute(
                text("CREATE TABLE persistence_check (id integer PRIMARY KEY)")
            )
            connection.execute(text("INSERT INTO persistence_check VALUES (1)"))
        # 旧库已有账号时，升级必须保留凭据并设置用户选定的默认写入策略。
        command.upgrade(config, "0006")
        existing_user_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, username, password_hash) "
                    "VALUES (:id, 'existing_user', 'test-only-hash')"
                ),
                {"id": existing_user_id},
            )
        command.upgrade(config, "0012")
        conversation_id, old_turn_id = uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO conversations (id, owner_id, title, scope) VALUES (:id, :owner, 'old', '{}'::jsonb)"
                ),
                {"id": conversation_id, "owner": existing_user_id},
            )
            connection.execute(
                text(
                    "INSERT INTO conversation_turns (id, conversation_id, scope, question, retrieval_question, status, answer, citations) VALUES (:id, :conversation, '{}'::jsonb, 'old question', 'old question', 'answered', 'old answer', '[]'::jsonb)"
                ),
                {"id": old_turn_id, "conversation": conversation_id},
            )
        command.upgrade(config, "head")
        with engine.begin() as connection:
            assert connection.execute(
                select(User.auto_memory_enabled, User.password_hash).where(
                    User.id == existing_user_id
                )
            ).one() == (True, "test-only-hash")
            assert connection.execute(
                select(
                    ConversationTurn.source_dependencies,
                    ConversationTurn.question,
                    ConversationTurn.answer,
                ).where(ConversationTurn.id == old_turn_id)
            ).one() == ([], "old question", "old answer")
            connection.execute(delete(User).where(User.id == existing_user_id))
        command.upgrade(config, "head")
        command.check(config)

        with Session(engine) as session:
            user = User(username="test_admin", password_hash="test-only-hash")
            session.add(user)
            session.commit()
            assert user.id.version == 4
            assert user.is_admin is False
            assert user.is_active is True
            assert user.created_at.tzinfo is not None
            previous_updated_at = user.updated_at
            user.is_admin = True
            session.commit()
            assert user.updated_at > previous_updated_at
            user_id = user.id
            knowledge_base = KnowledgeBase(name="测试知识库", created_by=user_id)
            session.add(knowledge_base)
            session.commit()
            assert knowledge_base.status == "active"
            assert knowledge_base.description == ""
            assert knowledge_base.project_tag is None
            knowledge_base_id = knowledge_base.id

        with engine.begin() as connection:
            # 每个预期错误用保存点隔离，防止一条失败 SQL 使后续检查全部失效。
            for invalid_username in ("ab", "Uppercase", "bad-name", "名字"):
                with pytest.raises(IntegrityError):
                    with connection.begin_nested():
                        connection.execute(
                            insert(User).values(
                                username=invalid_username, password_hash="hash"
                            )
                        )
            with pytest.raises(DataError):
                with connection.begin_nested():
                    connection.execute(
                        insert(User).values(username="a" * 65, password_hash="hash")
                    )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        insert(User).values(username="test_admin", password_hash="hash")
                    )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        insert(User).values(username="empty_hash", password_hash="")
                    )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        insert(KnowledgeBase).values(
                            name="不存在的创建人", created_by=uuid4()
                        )
                    )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(delete(User).where(User.id == user_id))
            for invalid_name in ("", " ", " trailing ", "\n"):
                with pytest.raises(IntegrityError):
                    with connection.begin_nested():
                        connection.execute(
                            insert(KnowledgeBase).values(
                                name=invalid_name, created_by=user_id
                            )
                        )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(update(KnowledgeBase).values(status="unknown"))
            for status in ("active", "archived", "deleting", "delete_failed"):
                connection.execute(
                    update(KnowledgeBase)
                    .where(KnowledgeBase.id == knowledge_base_id)
                    .values(status=status)
                )
                with pytest.raises(IntegrityError):
                    with connection.begin_nested():
                        connection.execute(
                            insert(KnowledgeBase).values(
                                name="测试知识库", created_by=user_id
                            )
                        )
            connection.execute(update(KnowledgeBase).values(status="deleted"))
            connection.execute(
                insert(KnowledgeBase).values(name="测试知识库", created_by=user_id)
            )
            # 大小写敏感名称可同时存在。
            for name in ("Manual", "manual"):
                connection.execute(
                    insert(KnowledgeBase).values(name=name, created_by=user_id)
                )
            assert (
                connection.execute(
                    text("SELECT id FROM persistence_check")
                ).scalar_one()
                == 1
            )
            assert (
                connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                == "0014"
            )

        command.downgrade(config, "base")
        assert set(inspect(engine).get_table_names()) == {
            "alembic_version",
            "persistence_check",
        }
        command.upgrade(config, "head")
        command.check(config)
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT id FROM persistence_check")
                ).scalar_one()
                == 1
            )
            assert (
                connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 0
            )
        _check_admin_initialization(engine)
    finally:
        engine.dispose()


def _check_admin_initialization(engine: Engine) -> None:
    """在刚重建的专用测试库检查哈希、拒绝覆盖及并发首次初始化。"""
    password = " a unicode 测试 password "
    admin_id = create_first_admin(engine, "first_admin", password)
    with Session(engine) as session:
        user = session.get(User, admin_id)
        assert user is not None and user.is_admin and user.is_active
        original_hash = user.password_hash
        assert original_hash.startswith("$argon2id$")
        assert PasswordHash.recommended().verify(password, original_hash)
        assert not PasswordHash.recommended().verify("wrong password", original_hash)
        assert not PasswordHash.recommended().verify(password.strip(), original_hash)
        assert PasswordHash.recommended().hash(password) != original_hash
    for username in ("first_admin", "second_admin"):
        with pytest.raises(ValueError, match="已存在管理员"):
            create_first_admin(engine, username, "a different test password")
    with engine.begin() as connection:
        assert connection.scalar(select(User.password_hash)) == original_hash
        connection.execute(update(User).values(is_active=False))
    with pytest.raises(ValueError, match="已存在管理员"):
        create_first_admin(engine, "second_admin", password)

    with engine.begin() as connection:
        connection.execute(delete(User))
        connection.execute(
            insert(User).values(username="normal_user", password_hash=original_hash)
        )
    with pytest.raises(ValueError, match="用户名已存在"):
        create_first_admin(engine, "normal_user", password)
    with engine.begin() as connection:
        row = connection.execute(select(User.is_admin, User.password_hash)).one()
        assert row == (False, original_hash)
        connection.execute(delete(User))

    # 两个独立事务同时引导，仅一个可创建账号，另一个应见到已提交管理员。
    barrier = Barrier(2)

    def initialize(username: str) -> bool:
        barrier.wait(timeout=5)
        try:
            create_first_admin(engine, username, password)
        except ValueError as error:
            assert "已存在管理员" in str(error)
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(initialize, ("concurrent_a", "concurrent_b")))
    assert sorted(results) == [False, True]
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
