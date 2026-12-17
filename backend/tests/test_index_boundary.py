"""索引入口必须由已登录身份访问。"""

from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from zhiju.main import create_app
from zhiju.settings import Settings


def test_index_routes_require_identity() -> None:
    with patch(
        "zhiju.main.create_database_engine", return_value=create_engine("sqlite://")
    ):
        with TestClient(create_app(Settings(_env_file=None))) as client:
            response = client.post(
                "/retrieval/search", json={"query": "test", "knowledge_base_ids": []}
            )
            assert response.status_code == 401
