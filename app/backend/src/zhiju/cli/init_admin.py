"""交互式初始化第一个管理员，不接受命令行或环境变量中的账号密码。"""

import sys
import warnings
from argparse import ArgumentParser
from collections.abc import Sequence
from getpass import GetPassWarning, getpass
from pathlib import Path

from argon2.exceptions import HashingError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from zhiju.auth.bootstrap import admin_exists, create_first_admin
from zhiju.db.session import create_database_engine
from zhiju.settings import Settings


def read_password() -> str:
    """隐藏读取两次密码；无法禁止回显时拒绝继续，不降级到明文输入。"""
    if not sys.stdin.isatty():
        raise ValueError("请在交互式终端中运行此命令，例如 PyCharm 的 Terminal")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("管理员密码（6～128 个字符，输入不显示）：")
            confirmation = getpass("再次输入密码：")
    except GetPassWarning:
        raise ValueError(
            "当前终端无法隐藏密码，请改用系统终端或 PyCharm Terminal"
        ) from None
    if password != confirmation:
        raise ValueError("两次密码不一致，请重新运行命令")
    return password


def main(argv: Sequence[str] | None = None) -> int:
    """读取明确配置、交互创建并输出结果；取消或失败返回非零退出码。"""
    parser = ArgumentParser(description="初始化知据的第一个管理员")
    parser.add_argument(
        "--env-file", type=Path, required=True, help="数据库 .env 配置文件"
    )
    parser.add_argument(
        "--if-needed", action="store_true", help="已有管理员时跳过交互并成功退出"
    )
    args = parser.parse_args(argv)
    env_file = args.env_file.resolve()
    if not env_file.is_file():
        print("配置文件不存在，请检查 --env-file 路径", file=sys.stderr)
        return 1
    try:
        settings = Settings(_env_file=env_file)
    except ValidationError, OSError, UnicodeError:
        print("无法读取有效配置，请检查配置文件与 POSTGRES_* 字段", file=sys.stderr)
        return 1
    engine = create_database_engine(settings)
    try:
        if args.if_needed and admin_exists(engine):
            print("已存在管理员，跳过初始化。")
            return 0
        print(
            f"目标：{settings.app_env} / {settings.postgres_host}:"
            f"{settings.postgres_port} / {settings.postgres_db}"
        )
        print("仅初始化首个管理员；确认目标正确后输入，取消请按 Ctrl+C。")
        print("用户名使用 3～64 位小写英文字母、数字或下划线，以小写字母开头。")
        username = input("管理员用户名：")
        password = read_password()
        user_id = create_first_admin(engine, username, password)
        print(f"管理员创建成功：{username}（ID：{user_id}）")
        return 0
    except EOFError, KeyboardInterrupt:
        print("\n已取消初始化。", file=sys.stderr)
        return 130
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print(
            "数据库操作失败，请检查 PostgreSQL、连接配置及迁移状态；"
            "若刚才连接中断，请先核对账号是否已经创建。",
            file=sys.stderr,
        )
        return 1
    except HashingError:
        print("密码哈希生成失败，请检查运行环境后重试", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
