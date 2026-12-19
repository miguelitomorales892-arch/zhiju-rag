"""第 2 章。内存数据库、进程内身份校验与只编译不执行的查询。"""

import sqlite3

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect
from zhiju.db.models import KnowledgeBase as KB
from zhiju.main import create_app
from zhiju.settings import Settings


def explore_sql() -> None:
    """在两张小表上观察联查、分页及回滚，关闭即清空。"""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
        db.execute(
            "CREATE TABLE books (id INTEGER PRIMARY KEY, name TEXT, owner INTEGER, status TEXT)"
        )
        db.executemany("INSERT INTO users VALUES (?, ?)", [(1, "Lin"), (2, "Zhou")])
        db.executemany(
            "INSERT INTO books VALUES (?, ?, ?, ?)",
            [
                (10, "gateway", 1, "active"),
                (11, "old-api", 2, "archived"),
                (12, "sdk", 2, "active"),
            ],
        )
        db.commit()
        query = """
            SELECT b.id, b.name, u.name FROM books AS b
            JOIN users AS u ON u.id = b.owner
            WHERE b.status = ? ORDER BY b.id LIMIT ? OFFSET ?
        """
        for offset in [0, 1, 2]:
            rows = db.execute(query, ("active", 1, offset)).fetchall()
            print(offset, rows)
        db.execute("UPDATE books SET status = ? WHERE id = ?", ("archived", 10))
        print("before rollback", db.execute(query, ("active", 5, 0)).fetchall())
        db.rollback()
        print("after rollback", db.execute(query, ("active", 5, 0)).fetchall())
    finally:
        db.close()


def check_rejections() -> None:
    """缺少令牌与密码过短分别在不同的位置被拦截。"""
    config = Settings(
        _env_file=None,
        app_env="test",
        postgres_host="127.0.0.1",
        postgres_port=1,
        postgres_db="demo",
        postgres_user="demo",
        postgres_password=SecretStr("unused-demo"),
    )
    with TestClient(create_app(config)) as client:
        denied = client.get("/knowledge-bases?limit=2")
        print(denied.status_code, denied.headers["www-authenticate"])
        print(denied.headers["x-error-code"], denied.headers["x-request-id"])
        invalid = client.post(
            "/auth/login", json={"username": "admin", "password": "abc"}
        )
        print(invalid.status_code, invalid.json()["detail"][0]["loc"])
        print("abc" in invalid.text)


def compile_queries() -> None:
    """只把两个身份对应的 SQLAlchemy 表达式翻译成 SQL。"""
    dialect_class: type[Dialect] = postgresql.dialect
    for is_admin in (False, True):
        condition = KB.status != "deleted" if is_admin else KB.status == "active"
        query = (
            select(KB.id, KB.name)
            .where(condition)
            .order_by(KB.created_at, KB.id)
            .limit(2)
        )
        compiled = query.compile(dialect=dialect_class())
        print(is_admin, compiled)
        print(compiled.params)


if __name__ == "__main__":
    print("两表、分页、回滚")
    explore_sql()
    print("身份与格式")
    check_rejections()
    print("编译 PostgreSQL 查询")
    compile_queries()
