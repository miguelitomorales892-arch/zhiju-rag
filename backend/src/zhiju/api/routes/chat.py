"""鉴权后的 POST SSE；事件错误不伪装成 HTTP 成功完成。"""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import SecretStr
from starlette.responses import StreamingResponse

from zhiju.api.dependencies import CurrentUser, Database, RuntimeSettings, Token
from zhiju.api.schemas.chat import ChatRequestBody
from zhiju.chat.observation import observe_answer
from zhiju.chat.runtime import ChatRuntime
from zhiju.chat.turns import stream_task
from zhiju.chat.types import ChatRequest

router = APIRouter(tags=["问答"])


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequestBody,
    request: Request,
    user: CurrentUser,
    token: Token,
    engine: Database,
    settings: RuntimeSettings,
) -> StreamingResponse:
    runtime: ChatRuntime = request.app.state.chat_runtime
    job = runtime.start(
        user.id,
        observe_answer(
            engine,
            settings,
            user.id,
            UUID(request.state.request_id),
            stream_task(
                engine,
                settings,
                user.id,
                SecretStr(token),
                ChatRequest(
                    body.question,
                    body.knowledge_base_ids,
                    body.options,
                    body.conversation_id,
                    body.task,
                    body.generation_ids,
                    deep_search=body.deep_search,
                    request_id=UUID(request.state.request_id),
                ),
            ),
        ),
        total_timeout_seconds=60 if body.deep_search else None,
        model_timeout_seconds=settings.llm_timeout_seconds,
    )

    async def encode() -> AsyncIterator[str]:
        async with aclosing(job.events()) as events:
            async for event in events:
                data = json.dumps(event.data, ensure_ascii=False, default=str)
                yield f"event: {event.event}\ndata: {data}\n\n"

    return StreamingResponse(
        encode(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )
