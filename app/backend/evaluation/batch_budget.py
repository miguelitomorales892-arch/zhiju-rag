"""同机评分进程共享的SQLite次数账本；跨容器产品调用另用业务数据库护栏。"""

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


class BatchBudget:
    """每次reserve先持久扣数；异常/取消不退还，不提供重置或自动恢复接口。"""

    def __init__(self, path: Path, *, manifest_sha256: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
            raise ValueError("需要有效冻结清单哈希")
        if not path.is_file():
            raise ValueError("预算账本不存在")
        self.path = path.resolve()
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT manifest FROM batch").fetchone()
            if row is None or row[0] != manifest_sha256:
                raise ValueError("预算与冻结运行清单不匹配")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10)
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @classmethod
    def create(
        cls, path: Path, caps: dict[str, int], *, manifest_sha256: str
    ) -> BatchBudget:
        """新建排他账本；清单哈希应覆盖数据、配置、代码和授权的非秘密元数据。"""
        if (
            not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256)
            or not caps
            or any(
                not key.strip() or type(value) is not int or value < 0
                for key, value in caps.items()
            )
        ):
            raise ValueError("预算或冻结清单无效")
        path.parent.mkdir(parents=True, exist_ok=True)
        # 创建失败的空文件也保留，禁止重新开始导致重复收费。
        with path.open("xb"):
            pass
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE batch(manifest TEXT NOT NULL, stopped TEXT)")
            conn.execute("INSERT INTO batch VALUES (?,NULL)", (manifest_sha256,))
            conn.execute(
                "CREATE TABLE limits(kind TEXT PRIMARY KEY, cap INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0 CHECK(used>=0 AND used<=cap))"
            )
            conn.executemany("INSERT INTO limits(kind,cap) VALUES (?,?)", caps.items())
            conn.execute(
                "CREATE TABLE requests(id TEXT PRIMARY KEY, kind TEXT NOT NULL)"
            )
        return cls(path, manifest_sha256=manifest_sha256)

    def reserve(self, kind: str, request_id: str) -> None:
        """只预留一条物理调用；返回后才允许发出请求，复用ID一律拒绝。"""
        if not request_id.strip():
            raise ValueError("请求ID不能为空")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT stopped FROM batch").fetchone()[0] is not None:
                raise ValueError("本批已停止")
            if conn.execute(
                "SELECT 1 FROM requests WHERE id=?", (request_id,)
            ).fetchone():
                raise ValueError("请求已尝试，不允许自动重发")
            changed = conn.execute(
                "UPDATE limits SET used=used+1 WHERE kind=? AND used<cap", (kind,)
            )
            if changed.rowcount != 1:
                raise ValueError("未知用途或额度已用尽")
            conn.execute("INSERT INTO requests VALUES (?,?)", (request_id, kind))

    def stop(self, reason: str) -> None:
        """全用途不可逆停止；只记录固定原因码，不存异常正文或凭据。"""
        if not re.fullmatch(r"[a-z_]{1,64}", reason):
            raise ValueError("停止原因必须是固定原因码")
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE batch SET stopped=COALESCE(stopped,?)", (reason,))

    def snapshot(self) -> dict[str, Any]:
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN")
            manifest, stopped = conn.execute(
                "SELECT manifest,stopped FROM batch"
            ).fetchone()
            rows = conn.execute(
                "SELECT kind,cap,used FROM limits ORDER BY kind"
            ).fetchall()
        return {
            "manifest_sha256": manifest,
            "stopped": stopped,
            "caps": {kind: cap for kind, cap, _ in rows},
            "used": {kind: used for kind, _, used in rows},
        }
