"""第 1 章。直调函数与进程内请求对照，无需启动服务。"""

import sys
from pathlib import Path

import fastapi
import pytest
import zhiju
from fastapi.testclient import TestClient
from pydantic import SecretStr
from zhiju.api.routes.health import check_health
from zhiju.main import create_app
from zhiju.settings import Settings


def inspect_project() -> None:
    """核对实际导入的代码和手册行号。"""
    print("Python", sys.executable, sys.version.split()[0])
    print("FastAPI", fastapi.__version__, "pytest", pytest.__version__)
    print("zhiju", zhiju.__file__)
    manual = (
        Path(__file__).resolve().parents[3] / "app/docs/examples/星桥网关运维手册.md"
    )
    for number, line in enumerate(
        manual.read_text(encoding="utf-8-sig").splitlines(), 1
    ):
        print(f"{number:2}  {line}")


def compare_requests() -> None:
    """观察同一函数的返回值和经过 HTTP 路由后的结果。"""
    data = check_health()
    print(type(data), data["status"])

    # 本次使用虚构配置。健康检查和未匹配的路径都不会调用数据库。
    config = Settings(
        _env_file=None,
        app_env="test",
        postgres_host="127.0.0.1",
        postgres_port=1,
        postgres_db="demo",
        postgres_user="demo",
        postgres_password=SecretStr("unused-demo"),
    )
    app = create_app(config)
    with TestClient(app) as client:
        for path in ["/health", "/health-typo"]:
            response = client.get(path)
            print(path, response.status_code, response.json())
            print("cache", response.headers.get("cache-control"))


if __name__ == "__main__":
    inspect_project()
    compare_requests()
