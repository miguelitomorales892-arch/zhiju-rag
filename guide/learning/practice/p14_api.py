"""第 14.7 节。16 次 HTTP 请求只交给内存替身，不连接服务、不读取配置。

原文切分、追问改写和请求模型来自项目。检索命中、权限、任务进度、
回答与会话存储均为教学模拟，响应仅列本练习用到的字段。
"""

import json
from collections.abc import Iterable
from pathlib import Path
from uuid import UUID

import httpx
from zhiju.api.schemas.accounts import LoginRequest
from zhiju.api.schemas.chat import ChatRequestBody
from zhiju.api.schemas.conversations import ConversationCreate
from zhiju.api.schemas.documents import UploadReviewRequest
from zhiju.api.schemas.indexing import SearchRequest
from zhiju.api.schemas.knowledge_bases import KnowledgeBaseCreate
from zhiju.chat.followups import resolve_question
from zhiju.file_rag.splitting import split_text

APP = Path(__file__).resolve().parents[3] / "app"
MANUAL = APP / "docs/examples/星桥网关运维手册.md"
OPTIONS = {"mode": "keyword", "rerank": False, "expand_context": False}
FIRST = "星桥网关返回 HTTP 401，能自动重试吗？"
SECOND = "那遇到 HTTP 503 呢？"


def frame(event: str, data: dict[str, object]) -> str:
    """项目的 SSE 格式为事件名、单行 JSON、空行。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class MockAPI:
    """只覆盖这个练习的固定路线。每次运行都从一个空会话开始。"""

    def __init__(self) -> None:
        self.kid, self.uid, self.did, self.gid, self.cid = (
            str(UUID(int=i)) for i in range(1, 6)
        )
        self.text = MANUAL.read_bytes().decode("utf-8-sig")
        self.chunks = split_text(self.text, markdown=True)
        self.history: list[dict[str, str]] = []
        self.calls = 0

    def hit(self, code: str) -> dict[str, object]:
        """直接找含错误码的段，不模拟 BM25 分数。"""
        part = next(c for c in self.chunks if code in c.text)
        return {
            "document_id": self.did,
            "generation_id": self.gid,
            "filename": MANUAL.name,
            "start_line": part.start_line,
            "end_line": part.end_line,
            "start_offset": part.start_offset,
            "end_offset": part.end_offset,
            "text": part.text,
        }

    def reply(self, body: ChatRequestBody) -> httpx.Response:
        """同一会话复用历史原问。两个固定答句仅演示事件和回读。"""
        assert str(body.conversation_id) == self.cid
        assert body.knowledge_base_ids == [UUID(self.kid)]
        assert body.options.mode == "keyword" and body.options.rerank is False
        history = [t["question"] for t in reversed(self.history)]
        resolved = resolve_question(body.question, history, scope_changed=False)
        if body.question == FIRST and not history:
            code, answer = "401", "HTTP 401 不自动重试 [E1]。"
        elif body.question == SECOND and history == [FIRST]:
            code, answer = "503", "HTTP 503 最多自动重试 3 次，每次重试前等 5 秒 [E1]。"
        else:
            raise ValueError("本练习只模拟约定的两轮问题")
        citation = {"id": "E1", **self.hit(code)}
        self.history.append(
            {
                "question": body.question,
                "retrieval_question": resolved.query,
                "status": "answered",
                "answer": answer,
            }
        )
        stream = (
            frame("start", {"request_id": f"demo-{len(self.history)}"})
            + frame("evidence", {"citations": [citation]})
            + frame("status", {"stage": "generating"})
            + frame("delta", {"text": answer})
            + frame(
                "done", {"status": "answered", "answer": answer, "citation_ids": ["E1"]}
            )
        )
        return httpx.Response(
            200, text=stream, headers={"Content-Type": "text/event-stream"}
        )

    def respond(self, request: httpx.Request) -> httpx.Response:
        """MockTransport 对每次调用执行此函数。未知路径直接报错。"""
        self.calls += 1
        path = request.url.path.removeprefix("/api/")
        route = f"{request.method} {path}"
        print(f"{self.calls:02} {route}")
        if route == "GET health/database":
            return httpx.Response(200, json={"database": "ok"})
        if route == "POST auth/login":
            LoginRequest.model_validate_json(request.content)
            return httpx.Response(200, json={"access_token": "fake-only"})
        assert request.headers["Authorization"] == "Bearer fake-only"
        if route == "GET auth/me":
            return httpx.Response(200, json={"username": "tester", "is_admin": True})
        if route == "POST knowledge-bases":
            KnowledgeBaseCreate.model_validate_json(request.content)
            return httpx.Response(201, json={"id": self.kid})
        if route == f"POST knowledge-bases/{self.kid}/uploads":
            assert (
                b'name="files"' in request.content
                and MANUAL.read_bytes() in request.content
            )
            entry = {
                "id": self.uid,
                "status": "pending",
                "original_name": MANUAL.name,
                "knowledge_base_id": self.kid,
            }
            return httpx.Response(200, json=[{"error": None, "upload": entry}])
        if route == f"POST uploads/{self.uid}/review":
            review = UploadReviewRequest.model_validate_json(request.content)
            assert review.decision == "approve" and review.product_version == "2.0"
            return httpx.Response(200, json={"status": "queued"})
        upload = {"id": self.uid, "status": "parsed", "error_code": None}
        generation = {
            "id": self.gid,
            "document_id": self.did,
            "upload_id": self.uid,
            "status": "published",
            "chunk_count": len(self.chunks),
            "error_code": None,
        }
        if route == f"GET uploads/{self.uid}":
            return httpx.Response(200, json=upload)
        if route == f"GET knowledge-bases/{self.kid}/index-generations":
            return httpx.Response(200, json=[generation])
        if route == "GET operations/summary":
            return httpx.Response(
                200,
                json={
                    "uploads": [{**upload, "execution": None}],
                    "indexes": [{**generation, "execution": {"stage": "publishing"}}],
                },
            )
        if route == "POST retrieval/search":
            search = SearchRequest.model_validate_json(request.content)
            assert search.knowledge_base_ids == [UUID(self.kid)]
            assert search.options.mode == "keyword" and search.options.rerank is False
            return httpx.Response(
                200,
                json={
                    "mode": "keyword",
                    "rerank_status": "disabled",
                    "results": [self.hit(search.query)],
                },
            )
        if route == f"GET documents/{self.did}/source":
            assert request.url.params["generation_id"] == self.gid
            return httpx.Response(200, text=self.text)
        if route == "POST conversations":
            ConversationCreate.model_validate_json(request.content)
            return httpx.Response(201, json={"id": self.cid})
        if route == "POST chat/stream":
            return self.reply(ChatRequestBody.model_validate_json(request.content))
        if route == f"GET conversations/{self.cid}":
            return httpx.Response(200, json={"turns": self.history})
        if route == "POST auth/logout":
            return httpx.Response(204)
        raise AssertionError(route)


def read_answer(lines: Iterable[str]) -> str:
    """本题要求有正文、answered 终态和有效编号。只消费项目的单行 data。"""
    event = ""
    text = ""
    known: set[str] = set()
    for line in lines:
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            data = json.loads(line[6:])
            if event == "error":
                raise RuntimeError(data["code"])
            if event == "evidence":
                known = {c["id"] for c in data["citations"]}
            if event == "delta":
                text += data["text"]
            if event == "done":
                if (
                    data["status"] != "answered"
                    or not text.strip()
                    or text != data["answer"]
                ):
                    raise RuntimeError("未交付预期正文")
                if (
                    data["citation_ids"] != ["E1"]
                    or "E1" not in known
                    or "[E1]" not in text
                ):
                    raise RuntimeError("引用编号异常")
                print("done", data["status"], text)
                return text
    raise RuntimeError("没有收到终止事件")


def ask(client: httpx.Client, kid: str, cid: str, question: str) -> str:
    """两次调用只改变问题，保持知识库、会话和检索选项相同。"""
    payload = {
        "question": question,
        "knowledge_base_ids": [kid],
        "conversation_id": cid,
        "options": OPTIONS,
    }
    with client.stream("POST", "chat/stream", json=payload) as response:
        response.raise_for_status()
        return read_answer(response.iter_lines())


def check_failures() -> None:
    """两个反例仅回放字符串，不增加 HTTP 次数，也不写入模拟历史。"""
    partial = frame("delta", {"text": "只有半句"})
    for tail in ("", frame("error", {"code": "model_timeout", "partial": True})):
        try:
            read_answer((partial + tail).splitlines())
        except RuntimeError as error:
            print("识别交付失败", error)
        else:
            raise AssertionError("不应把半句当成已交付")


def main() -> None:
    """按教材的 A 至 G 顺序走完一条模拟请求链。"""
    print("仅离线模拟，未连接真实服务。")
    api = MockAPI()
    with httpx.Client(
        base_url="https://practice.invalid/api/",
        transport=httpx.MockTransport(api.respond),
        trust_env=False,
    ) as client:
        # A、B。替身只校验请求格式，练习不用也不接受真实账号。
        health = client.get("health/database").raise_for_status().json()
        assert health["database"] == "ok"
        login = client.post(
            "auth/login", json={"username": "tester", "password": "example-only"}
        )
        client.headers["Authorization"] = (
            "Bearer " + login.raise_for_status().json()["access_token"]
        )
        me = client.get("auth/me").raise_for_status().json()
        assert me["is_admin"]
        kb = (
            client.post("knowledge-bases", json={"name": "练习星桥"})
            .raise_for_status()
            .json()
        )
        kid = kb["id"]

        # C、D。模拟一次轮询就看到发布，实际任务可能需要等待或报错。
        files = {"files": (MANUAL.name, MANUAL.read_bytes(), "text/markdown")}
        batch = (
            client.post(f"knowledge-bases/{kid}/uploads", files=files)
            .raise_for_status()
            .json()
        )
        assert batch[0]["error"] is None
        entry = batch[0]["upload"]
        uid = entry["id"]
        assert entry["knowledge_base_id"] == kid
        review = {"decision": "approve", "product_version": "2.0"}
        approved = (
            client.post(f"uploads/{uid}/review", json=review).raise_for_status().json()
        )
        upload = client.get(f"uploads/{uid}").raise_for_status().json()
        versions = (
            client.get(f"knowledge-bases/{kid}/index-generations")
            .raise_for_status()
            .json()
        )
        mine = [g for g in versions if g["upload_id"] == uid]
        if not mine or mine[0]["status"] != "published":
            raise RuntimeError("没有可用的发布代次")
        summary = client.get("operations/summary").raise_for_status().json()
        stage = next(
            (
                (row["execution"] or {}).get("stage")
                for row in summary["indexes"]
                if row["id"] == mine[0]["id"]
            ),
            None,
        )
        print("上传", entry["status"], approved["status"], upload["status"])
        print("索引", mine[0]["status"], mine[0]["chunk_count"], "段，阶段", stage)

        # E。按结果中的文档和发布代次读取对应原文，再验证半开区间。
        search = {
            "query": "HTTP 503",
            "knowledge_base_ids": [kid],
            "top_k": 5,
            "options": OPTIONS,
        }
        found = client.post("retrieval/search", json=search).raise_for_status().json()
        hit = next(h for h in found["results"] if "503" in h["text"])
        params = {"generation_id": hit["generation_id"]}
        resp = client.get(f"documents/{hit['document_id']}/source", params=params)
        origin = resp.raise_for_status().text
        excerpt = origin[hit["start_offset"] : hit["end_offset"]]
        assert hit["generation_id"] == mine[0]["id"] and excerpt == hit["text"]
        print(
            "原文行号",
            hit["start_line"],
            hit["end_line"],
            "切片一致",
            excerpt == hit["text"],
        )

        # F、G。流已结束后再回读，最后退出模拟会话。
        conv = (
            client.post("conversations", json={"title": "练习 401 和 503"})
            .raise_for_status()
            .json()
        )
        cid = conv["id"]
        answers = [ask(client, kid, cid, FIRST), ask(client, kid, cid, SECOND)]
        saved = client.get(f"conversations/{cid}").raise_for_status().json()
        turns = saved["turns"]
        assert [t["question"] for t in turns] == [FIRST, SECOND]
        assert [t["answer"] for t in turns if t["status"] == "answered"] == answers
        assert (
            FIRST in turns[1]["retrieval_question"]
            and SECOND in turns[1]["retrieval_question"]
        )
        print("追问原话", turns[1]["question"])
        print("检索问句", repr(turns[1]["retrieval_question"]))
        logout = client.post("auth/logout").raise_for_status()
        print("退出", logout.status_code, "模拟请求数", api.calls)
        assert logout.status_code == 204 and api.calls == 16
    check_failures()


if __name__ == "__main__":
    main()
