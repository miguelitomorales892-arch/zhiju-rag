import os
from argparse import ArgumentParser
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from zhiju.settings import Settings


def main() -> None:
    """读取指定配置文件，启动 API 服务。"""
    parser = ArgumentParser(description="启动知据 API")
    parser.add_argument(
        "--env-file",
        type=Path,
        required=True,
        help=".env 配置文件的路径",
    )
    parser.add_argument(
        "--no-reload", action="store_true", help="容器运行时关闭开发环境的热重载"
    )
    args = parser.parse_args()

    env_file = args.env_file.resolve()
    if not env_file.is_file():
        parser.error(f"配置文件不存在：{env_file}")

    try:
        settings = Settings(_env_file=env_file)
    except ValidationError as error:
        parser.error(f"配置无效：{error}")

    # 仅传递配置路径，让 Windows 热重载子进程读取同一文件；不展开密码。
    os.environ["ZHIJU_ENV_FILE"] = str(env_file)

    uvicorn.run(
        "zhiju.main:create_app",
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.app_env == "development" and not args.no_reload,
        # RequestTrace 已按路由模板记录访问，不再由 Uvicorn 重复输出原始 URL。
        access_log=False,
    )


if __name__ == "__main__":
    main()
