"""后端面试练习。进程内请求、PATCH 字段和 SQL 编译，无需数据库服务。"""

from importlib.util import find_spec
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateIndex
from zhiju.api.dependencies import get_current_user
from zhiju.api.schemas.knowledge_bases import KnowledgeBaseUpdate
from zhiju.core.errors import ConflictError
from zhiju.db.models import Base, User
from zhiju.main import create_app
from zhiju.settings import Settings


def create_requests() -> None:
    """每次只改变一个条件，看请求能否到达被替换的建库服务。"""
    settings = Settings(
        _env_file=None,
        app_env="test",
        postgres_db="demo",
        postgres_user="demo",
        postgres_password=SecretStr("offline-only"),
        model_daily_token_budget=0,
    )
    app = create_app(settings)
    actor = User(id=uuid4(), username="practice", is_active=True, is_admin=False)
    engine = create_engine("sqlite://")
    path = "/knowledge-bases"
    with (
        patch("zhiju.main.create_database_engine", return_value=engine),
        patch(
            "zhiju.knowledge_base.service.create_knowledge_base",
            side_effect=ConflictError("duplicate"),
        ) as create,
        TestClient(app) as client,
    ):
        anonymous = client.post(path, json={"name": "Gateway"})
        app.dependency_overrides[get_current_user] = lambda: actor
        member = client.post(path, json={"name": "Gateway"})
        actor.is_admin = True
        blank = client.post(path, json={"name": "  "})
        duplicate = client.post(path, json={"name": "Gateway"})
        codes = [r.status_code for r in (anonymous, member, blank, duplicate)]
        print("HTTP", codes, "服务调用次数", create.call_count)
        assert codes == [401, 403, 422, 409] and create.call_count == 1
    app.dependency_overrides.clear()


def patch_fields() -> None:
    """区分请求里完全没传的字段与明确提供的空值。"""
    for data in [{"description": "demo"}, {"project_tag": None}]:
        change = KnowledgeBaseUpdate.model_validate(data)
        supplied = change.model_dump(exclude_unset=True)
        non_null = change.model_dump(exclude_none=True)
        print("按传入字段", supplied, "按非空字段", non_null)


def compile_sql() -> None:
    """只编译 PostgreSQL SQL 文本，没有连接和执行。"""
    # 与 test_models.py 一样，创建延迟连接的引擎取方言，全程不调用 connect。
    engine = create_engine("postgresql+psycopg://")
    try:
        dialect = engine.dialect
    finally:
        engine.dispose()
    wanted = {"uq_knowledge_bases_name_not_deleted", "uq_turns_running"}
    for name in ("knowledge_bases", "conversation_turns"):
        table = Base.metadata.tables[name]
        for idx in table.indexes:
            if idx.name in wanted:
                ddl = CreateIndex(idx).compile(dialect=dialect)
                print(ddl)
    query = select(User.id).where(User.is_active.is_(True))
    share = query.with_for_update(read=True)
    skip = query.with_for_update(skip_locked=True)
    print(share.compile(dialect=dialect))
    print(skip.compile(dialect=dialect))


if __name__ == "__main__":
    create_requests()
    patch_fields()
    compile_sql()
    print("可发现 celery", find_spec("celery") is not None)
