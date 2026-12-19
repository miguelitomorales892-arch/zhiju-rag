"""本机 Compose 在线备份与空向量库恢复，不调用外部模型。"""

import hashlib
import json
import re
import subprocess
import sys
from argparse import ArgumentParser
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from qdrant_client import QdrantClient
from sqlalchemy import Connection, text

from zhiju.db.session import create_database_engine
from zhiju.file_rag.lexical import LEXICAL_VERSION
from zhiju.file_rag.storage import source_path
from zhiju.file_rag.vector_store import VectorStore, create_vector_client
from zhiju.settings import Settings

ROOT = Path(__file__).resolve().parents[4]
MARKER = b"zhiju-daily-v1"
KEEP_DAYS = 7


def _dump_database(snapshot: str, destination: Path) -> None:
    """使用容器内与服务同版本的工具，复用原件和索引清单所在的数据库快照。"""
    command = [
        "docker",
        "compose",
        "--env-file",
        "deploy/images.env",
        "--env-file",
        ".env",
        "exec",
        "-T",
        "postgres",
        "sh",
        "-ec",
        'exec pg_dump -Fc --no-owner --no-privileges -U "$POSTGRES_USER" '
        '-d "$POSTGRES_DB" --snapshot="$1"',
        "backup",
        snapshot,
    ]
    with destination.open("xb") as output:
        subprocess.run(
            command,
            cwd=ROOT,
            stdout=output,
            stderr=subprocess.PIPE,
            timeout=1800,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def _save_files(db: Connection, root: Path, archive: ZipFile) -> None:
    """原件提交后不可变。并发删除导致缺件时本轮失败，保留上次备份。"""
    archive.mkdir("files")
    query = text(
        "SELECT id, content_hash FROM document_uploads WHERE status <> 'deleted'"
    )
    for uid, digest in db.execute(query):
        source = source_path(root, uid)
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("原件摘要不匹配")
        archive.writestr("files/" + source.name, data)


def _save_vectors(db: Connection, client: QdrantClient, archive: ZipFile) -> None:
    """按数据库的不可变片段 ID 读取，避免复制运行中的 Qdrant 数据目录。"""
    generations = text("""
        SELECT id, space_signature, dimensions, lexical_version, chunk_count
        FROM index_generations WHERE status IN ('published','retired')
    """)
    chunks = text("SELECT id, text FROM document_chunks WHERE generation_id=:gid")
    with archive.open("vectors.jsonl", "w", force_zip64=True) as output:
        for gid, space, size, lexical, expected in db.execute(generations):
            if lexical not in (None, LEXICAL_VERSION):
                raise ValueError("不支持当前词法索引版本")
            rows = db.execution_options(yield_per=64).execute(chunks, {"gid": gid})
            count = 0
            for batch in rows.partitions(64):
                ids = [str(row.id) for row in batch]
                points = client.retrieve(
                    "zhiju_" + space, ids=ids, with_vectors=True, with_payload=True
                )
                # Qdrant 返回顺序与输入顺序可能不同。
                vectors = {
                    str(p.id): p.vector
                    for p in points
                    if p.payload
                    and p.payload.get("generation_id") == str(gid)
                    and isinstance(p.vector, list)
                    and len(p.vector) == size
                }
                if vectors.keys() != set(ids):
                    raise ValueError("索引向量缺失或代次不匹配")
                record = {
                    "generation": str(gid),
                    "space": space,
                    "size": size,
                    "ids": ids,
                    "vectors": [vectors[key] for key in ids],
                    "texts": [row.text for row in batch] if lexical else None,
                }
                output.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")
                count += len(ids)
            if count != expected or not count:
                raise ValueError("索引片段数量不符")


def restore_vectors(client: QdrantClient, archive: ZipFile) -> None:
    """仅向空实例回放已保存的向量，复用入库逻辑建立关键词索引。"""
    if client.get_collections().collections:
        raise ValueError("目标向量库必须为空")
    stores: dict[str, VectorStore] = {}
    with archive.open("vectors.jsonl") as source:
        for line in source:
            batch = json.loads(line)
            name = "zhiju_" + batch["space"]
            if name not in stores:
                stores[name] = VectorStore(client, name, batch["size"])
            stores[name].upsert(
                UUID(batch["generation"]),
                [UUID(key) for key in batch["ids"]],
                batch["vectors"],
                texts=batch["texts"],
            )


def _managed(path: Path) -> bool:
    """只轮换本命令写入的日备份，跳过手工归档、链接和无法识别的文件。"""
    if not re.fullmatch(r"zhiju-\d{4}-\d{2}-\d{2}\.zip", path.name):
        return False
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with ZipFile(path) as archive:
            return archive.comment == MARKER
    except BadZipFile:
        return False


def _publish(staged: Path, target: Path) -> None:
    """校验后在同一文件系统原子发布。备份失败或跳过的日期不占保留名额。"""
    with ZipFile(staged) as archive:
        if archive.comment != MARKER or archive.testzip() is not None:
            raise ValueError("备份校验失败")
    if (target.exists() or target.is_symlink()) and not _managed(target):
        raise FileExistsError("目标位置已有其他文件")
    staged.replace(target)
    backups = sorted(path for path in target.parent.iterdir() if _managed(path))
    for old in backups[:-KEEP_DAYS]:
        old.unlink()


def backup(directory: Path) -> Path:
    """宿主机从仓库 .env 读取配置，输出位置须预先限制访问权限。"""
    directory = directory.resolve()
    if not directory.is_dir() or directory.is_relative_to(ROOT):
        raise ValueError("请指定仓库外已存在的私有备份目录")
    settings = Settings(_env_file=ROOT / ".env")
    engine = create_database_engine(settings)
    try:
        with TemporaryDirectory(dir=directory) as work:
            dump = Path(work) / "database.dump"
            staged = Path(work) / "daily.zip"
            with (
                engine.connect() as db,
                closing(create_vector_client(settings)) as client,
                ZipFile(
                    staged, "x", compression=ZIP_DEFLATED, compresslevel=1
                ) as archive,
            ):
                db.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                )
                snapshot = db.scalar(text("SELECT pg_export_snapshot()"))
                now = datetime.now().astimezone()
                archive.comment = MARKER
                archive.writestr("backup-time.txt", now.isoformat())
                archive.write(ROOT / ".env", "development.env")
                archive.write(ROOT / "deploy/images.env", "images.env")
                _dump_database(snapshot, dump)
                archive.write(dump, "database.dump")
                _save_files(db, settings.data_root, archive)
                _save_vectors(db, client, archive)
            target = directory / f"zhiju-{now.date()}.zip"
            _publish(staged, target)
            return target
    finally:
        engine.dispose()


def main() -> int:
    """退出码供计划任务判断成败，不在日志中输出凭据、正文或外部响应。"""
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("save").add_argument("directory", type=Path)
    restore = commands.add_parser("restore-vectors")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--env-file", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "save":
            print(backup(args.directory))
        else:
            env = args.env_file.resolve(strict=True)
            if env == ROOT / ".env":
                raise ValueError("恢复须使用独立配置")
            with (
                ZipFile(args.archive) as archive,
                closing(create_vector_client(Settings(_env_file=env))) as client,
            ):
                restore_vectors(client, archive)
    except Exception as error:
        print(
            f"操作失败（{type(error).__name__}），请检查配置、存储和服务状态",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
