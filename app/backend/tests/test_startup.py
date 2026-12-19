import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import create_engine

from zhiju.__main__ import main
from zhiju.main import create_app


@pytest.mark.parametrize("flags", [[], ["--no-reload"]])
def test_cli_passes_explicit_env_file_to_application_factory(
    tmp_path: Path, monkeypatch: MonkeyPatch, flags: list[str]
) -> None:
    """从任意目录启动时，应用工厂仍读取命令行指定的同一配置文件。"""
    env_file = tmp_path / "local.env"
    env_file.write_text("POSTGRES_DB=file_selected_db\n", encoding="utf-8")
    monkeypatch.delenv("POSTGRES_DB")
    monkeypatch.setattr("sys.argv", ["zhiju", "--env-file", str(env_file), *flags])
    # main 的进程环境写入也应在测试结束后恢复。
    monkeypatch.setenv("ZHIJU_ENV_FILE", "old-path")
    with patch("zhiju.__main__.uvicorn.run") as run:
        main()
    assert os.environ["ZHIJU_ENV_FILE"] == str(env_file.resolve())
    assert run.call_args.args == ("zhiju.main:create_app",)
    assert run.call_args.kwargs["factory"] is True
    assert run.call_args.kwargs["reload"] == (not flags)
    assert run.call_args.kwargs["access_log"] is False

    engine = create_engine("sqlite://")
    with patch("zhiju.main.create_database_engine", return_value=engine) as create:
        with TestClient(create_app()) as client:
            assert client.get("/health").status_code == 200
    assert create.call_args.args[0].postgres_db == "file_selected_db"


def test_factory_requires_explicit_configuration() -> None:
    """禁止应用工厂按当前目录猜测实际 .env。"""
    with pytest.raises(RuntimeError, match="--env-file"):
        create_app()
