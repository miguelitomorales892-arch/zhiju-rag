import pytest
from pytest import MonkeyPatch


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: MonkeyPatch) -> None:
    """使用虚构配置并清理宿主覆盖，测试不读取开发 .env 或连接开发库。"""
    for name in ("APP_ENV", "API_HOST", "API_PORT", "ZHIJU_ENV_FILE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": "5432",
        "POSTGRES_DB": "zhiju_test",
        "POSTGRES_USER": "test_user",
        "POSTGRES_PASSWORD": "test-only-password",
    }.items():
        monkeypatch.setenv(name, value)
