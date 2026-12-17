"""索引与检索入口的身份和并发限制。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from zhiju.api.dependencies import get_current_user, get_runtime_settings
from zhiju.core.errors import ConflictError
from zhiju.db.models import User
from zhiju.knowledge_base.retrieval_types import SearchResult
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


def test_search_and_debug_share_slots_and_release_after_failure() -> None:
    settings = Settings(_env_file=None)
    app = create_app(settings)
    actors = [uuid4() for _ in range(6)]
    entered = Barrier(6, timeout=5)
    release = Event()

    def current_user(actor: UUID) -> User:
        return User(id=actor, is_admin=True)

    def search(
        engine: object,
        config: Settings,
        actor: UUID,
        query: str,
        *args: object,
        **kwargs: object,
    ) -> SearchResult:
        if query == "慢检索":
            entered.wait()
            assert release.wait(5)
            if actor == actors[0]:
                raise ConflictError("索引已更新")
        return SearchResult([], "keyword", "test", {"total_ms": 1})

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_runtime_settings] = lambda: settings
    with (
        patch(
            "zhiju.main.create_database_engine", return_value=create_engine("sqlite://")
        ),
        patch("zhiju.knowledge_base.retrieval.search_detailed", search),
        TestClient(app) as client,
        ThreadPoolExecutor(max_workers=5) as pool,
    ):
        body = {"query": "慢检索", "knowledge_base_ids": [str(uuid4())]}
        running = [
            pool.submit(client.post, f"/retrieval/search?actor={actor}", json=body)
            for actor in actors[:5]
        ]
        probe = {**body, "query": "查版本"}
        try:
            entered.wait()
            duplicate = client.post(f"/retrieval/debug?actor={actors[0]}", json=probe)
            assert duplicate.status_code == 429 and "账号" in duplicate.json()["detail"]
            full = client.post(f"/retrieval/debug?actor={actors[5]}", json=probe)
            assert full.status_code == 429 and "繁忙" in full.json()["detail"]
            assert "retry-after" not in full.headers
        finally:
            release.set()
        assert [job.result().status_code for job in running] == [
            409,
            200,
            200,
            200,
            200,
        ]
        retry = client.post(f"/retrieval/search?actor={actors[0]}", json=probe)
        assert retry.status_code == 200
