import pytest
from pydantic import SecretStr, ValidationError
from pytest import MonkeyPatch

from zhiju.db.session import create_database_engine
from zhiju.settings import Settings


def test_database_url_preserves_password_special_characters() -> None:
    """特殊字符不会被当成 URL 分隔符，默认输出不显示密码。"""
    password = "p@ss:/?#%$ word"
    settings = Settings(_env_file=None, postgres_password=SecretStr(password))
    engine = create_database_engine(settings)
    try:
        assert engine.url.password == password
        assert engine.url.drivername == "postgresql+psycopg"
        assert password not in str(engine.url)
        assert password not in repr(settings)
    finally:
        engine.dispose()


def test_missing_password_is_rejected(monkeypatch: MonkeyPatch) -> None:
    """没有默认数据库密码，缺失时必须报错。"""
    monkeypatch.delenv("POSTGRES_PASSWORD")
    with pytest.raises(ValidationError, match="postgres_password"):
        Settings(_env_file=None)


def test_validation_errors_hide_input_values(monkeypatch: MonkeyPatch) -> None:
    """配置校验错误文本不会把错误输入直接打印到终端。"""
    monkeypatch.setenv("POSTGRES_PORT", "sensitive-invalid-value")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)
    assert "sensitive-invalid-value" not in str(error.value)
