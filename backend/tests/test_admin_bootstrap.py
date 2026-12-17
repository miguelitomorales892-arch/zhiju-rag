"""管理员初始化的输入边界与命令行行为，不连接开发数据库。"""

import sys
import warnings
from getpass import GetPassWarning
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pytest import CaptureFixture, MonkeyPatch
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from zhiju.auth.bootstrap import validate_credentials
from zhiju.cli import init_admin


@pytest.mark.parametrize(
    "username", ["ab", "Admin", "bad-name", "名字", "admin\n", "a" * 65]
)
def test_invalid_username_is_rejected(username: str) -> None:
    with pytest.raises(ValueError, match="用户名"):
        validate_credentials(username, "a valid test password")


@pytest.mark.parametrize(
    "password", ["", "short", " " * 20, "x" * 129, "valid password\ninvalid"]
)
def test_invalid_password_is_rejected(password: str) -> None:
    with pytest.raises(ValueError, match="密码"):
        validate_credentials("admin", password)


def test_password_accepts_unicode_and_preserves_spaces() -> None:
    validate_credentials("admin_1", " 含有空格的中文测试密码足够长 ")
    validate_credentials("admin", "x" * 6)
    validate_credentials("admin", "x" * 128)


def test_hidden_password_requires_confirmation(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    password = " a private test password "
    monkeypatch.setattr(init_admin, "getpass", Mock(side_effect=[password, password]))
    assert init_admin.read_password() == password
    monkeypatch.setattr(
        init_admin, "getpass", Mock(side_effect=[password, "different"])
    )
    with pytest.raises(ValueError, match="不一致"):
        init_admin.read_password()


def test_hidden_password_refuses_echo_fallback(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def cannot_hide(prompt: str) -> str:
        warnings.warn("cannot disable echo", GetPassWarning, stacklevel=2)
        pytest.fail("不应读取回显输入")

    monkeypatch.setattr(init_admin, "getpass", cannot_hide)
    with pytest.raises(ValueError, match="隐藏"):
        init_admin.read_password()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(ValueError, match="终端"):
        init_admin.read_password()


@pytest.mark.parametrize("failure", [None, "database", "cancel", "input"])
def test_command_outputs_no_password_and_disposes_engine(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: CaptureFixture[str],
    failure: str | None,
) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("APP_ENV=test\n", encoding="utf-8")
    engine = Mock()
    monkeypatch.setattr(init_admin, "create_database_engine", Mock(return_value=engine))
    monkeypatch.setattr("builtins.input", Mock(return_value="admin"))
    password = "private-test-password-only"
    monkeypatch.setattr(init_admin, "read_password", Mock(return_value=password))
    create = Mock(return_value=uuid4())
    monkeypatch.setattr(init_admin, "create_first_admin", create)
    if failure == "database":
        create.side_effect = OperationalError("SQL", {}, Exception(password))
    elif failure == "cancel":
        monkeypatch.setattr(
            init_admin, "read_password", Mock(side_effect=KeyboardInterrupt)
        )
    elif failure == "input":
        create.side_effect = ValueError("用户名不符合规则")
    result = init_admin.main(["--env-file", str(env_file)])
    assert result == (0 if failure is None else 130 if failure == "cancel" else 1)
    output = capsys.readouterr()
    assert password not in output.out + output.err
    assert ("管理员创建成功" in output.out) is (failure is None)
    engine.dispose.assert_called_once()


def test_command_requires_existing_config(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    assert init_admin.main(["--env-file", str(tmp_path / "missing.env")]) == 1
    assert "配置文件不存在" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("is_admin", "is_active"), [(True, True), (True, False), (False, True)]
)
def test_if_needed_skips_only_existing_admins(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: CaptureFixture[str],
    is_admin: bool,
    is_active: bool,
) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("APP_ENV=test\n", encoding="utf-8")
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE users (id TEXT PRIMARY KEY, is_admin BOOLEAN, is_active BOOLEAN)"
        )
        connection.exec_driver_sql(
            "INSERT INTO users VALUES (?, ?, ?)", (uuid4().hex, is_admin, is_active)
        )
    monkeypatch.setattr(init_admin, "create_database_engine", Mock(return_value=engine))
    username = Mock(return_value="first_admin")
    password = Mock(return_value="test-only-password")
    create = Mock(return_value=uuid4())
    monkeypatch.setattr("builtins.input", username)
    monkeypatch.setattr(init_admin, "read_password", password)
    monkeypatch.setattr(init_admin, "create_first_admin", create)

    assert init_admin.main(["--env-file", str(env_file), "--if-needed"]) == 0
    assert ("跳过" in capsys.readouterr().out) is is_admin
    if is_admin:
        username.assert_not_called()
        password.assert_not_called()
        create.assert_not_called()
    else:
        create.assert_called_once_with(
            engine, username.return_value, password.return_value
        )
