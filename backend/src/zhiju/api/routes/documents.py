"""授权后解析 multipart，逐文件提交与返回结果。"""

import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.responses import PlainTextResponse, Response

from zhiju.api.dependencies import AdminUser, AppSettings, CurrentUser, Database
from zhiju.api.schemas.documents import (
    ReparseRequest,
    ReviewRequest,
    UploadResult,
    UploadReviewRequest,
    UploadView,
)
from zhiju.core.errors import ConflictError, InvalidDocumentError
from zhiju.file_rag.storage import source_path
from zhiju.knowledge_base import documents

router = APIRouter(tags=["文档申请与处理"])


@router.post(
    "/knowledge-bases/{knowledge_base_id}/uploads",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            }
                        },
                        "required": ["files"],
                    }
                }
            },
        }
    },
)
async def submit_uploads(
    knowledge_base_id: UUID,
    request: Request,
    user: CurrentUser,
    engine: Database,
    settings: AppSettings,
) -> list[UploadResult]:
    """一个批次逐文件处理，失败文件不会抹掉其他成功结果。"""
    async with request.form(
        max_files=settings.upload_batch_limit, max_fields=0
    ) as form:
        files = form.getlist("files")
        if (
            not files
            or any(key != "files" for key in form)
            or any(not isinstance(file, UploadFile) for file in files)
        ):
            raise HTTPException(status_code=422, detail="请通过 files 字段上传文件")
        results: list[UploadResult] = []
        for file in files:
            if not isinstance(file, UploadFile):
                continue
            filename = file.filename or ""
            try:
                if file.content_type not in (
                    "application/pdf",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "text/html",
                    "text/plain",
                    "text/markdown",
                    "text/x-markdown",
                    "application/octet-stream",
                ):
                    raise InvalidDocumentError("文件内容类型不受支持")
                item = await run_in_threadpool(
                    documents.submit_upload,
                    engine,
                    settings.data_root,
                    user.id,
                    knowledge_base_id,
                    filename,
                    file.file,
                    settings.upload_max_bytes,
                )
                results.append(
                    UploadResult(
                        filename=filename, upload=UploadView.model_validate(item)
                    )
                )
            except (InvalidDocumentError, ConflictError) as error:
                results.append(UploadResult(filename=filename, error=str(error)))
            except OSError:
                results.append(
                    UploadResult(filename=filename, error="原件存储暂不可用")
                )
        return results


@router.get("/knowledge-bases/{knowledge_base_id}/uploads")
def list_uploads(
    knowledge_base_id: UUID,
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[UploadView]:
    """只列出当前身份有权查看的申请。"""
    return [
        UploadView.model_validate(item)
        for item in documents.list_uploads(
            engine, user, knowledge_base_id, offset, limit
        )
    ]


@router.get("/uploads/{upload_id}")
def get_upload(upload_id: UUID, user: CurrentUser, engine: Database) -> UploadView:
    """查看实际状态，不提供虚假的处理百分比。"""
    return UploadView.model_validate(documents.get_upload(engine, user, upload_id))


@router.post("/uploads/{upload_id}/review")
def review_upload(
    upload_id: UUID, body: UploadReviewRequest, admin: AdminUser, engine: Database
) -> UploadView:
    """批准后自动解析并入库，需质量复核的文档等待管理员确认。"""
    return UploadView.model_validate(
        documents.review_upload(
            engine,
            admin.id,
            upload_id,
            body.decision,
            document_id=body.document_id,
            product_version=body.product_version,
        )
    )


@router.post("/uploads/{upload_id}/cancel")
def cancel_upload(upload_id: UUID, user: CurrentUser, engine: Database) -> UploadView:
    """取消未完成任务；已运行任务在发布结果前再次检查状态。"""
    return UploadView.model_validate(
        documents.change_upload(engine, user, upload_id, "cancel")
    )


@router.post("/uploads/{upload_id}/retry")
def retry_upload(upload_id: UUID, user: CurrentUser, engine: Database) -> UploadView:
    """重新排队已审批且失败的不可变原件。"""
    return UploadView.model_validate(
        documents.change_upload(engine, user, upload_id, "retry")
    )


@router.get("/uploads/{upload_id}/preview", response_class=PlainTextResponse)
def preview_upload(
    upload_id: UUID, user: CurrentUser, engine: Database
) -> PlainTextResponse:
    """以纯文本提供解析预览，不执行 Markdown/HTML 中的内容。"""
    item = documents.get_upload(engine, user, upload_id, include_text=True)
    if (
        item.status not in ("parsed", "needs_review", "url_preview")
        or item.parsed_text is None
    ):
        raise ConflictError("文本尚未解析完成")
    return PlainTextResponse(
        item.parsed_text,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/uploads/{upload_id}/original")
def download_original(
    upload_id: UUID, user: CurrentUser, engine: Database, settings: AppSettings
) -> Response:
    """授权后提供原件附件，HTML 永不以内联网页执行。"""
    item = documents.get_upload(engine, user, upload_id)
    try:
        with source_path(settings.data_root, upload_id).open("rb") as source:
            content = source.read(settings.upload_max_bytes + 1)
        if (
            len(content) > settings.upload_max_bytes
            or hashlib.sha256(content).hexdigest() != item.content_hash
        ):
            raise ConflictError("原件内容已改变或超过限制")
    except OSError:
        raise ConflictError("原件暂不可用") from None
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


@router.post("/uploads/{upload_id}/quality-review")
def review_quality(
    upload_id: UUID, body: ReviewRequest, admin: AdminUser, engine: Database
) -> UploadView:
    """管理员核对原件与识别结果后继续索引或取消。"""
    return UploadView.model_validate(
        documents.review_quality(engine, admin.id, upload_id, body.decision)
    )


@router.post("/uploads/{upload_id}/reparse")
def reparse_upload(
    upload_id: UUID,
    body: ReparseRequest,
    admin: AdminUser,
    engine: Database,
    settings: AppSettings,
) -> UploadView:
    """调整方案时创建新处理版本，不覆盖旧引用。"""
    try:
        return UploadView.model_validate(
            documents.reparse_upload(
                engine,
                settings.data_root,
                admin.id,
                upload_id,
                settings.upload_max_bytes,
                body.mode,
            )
        )
    except OSError:
        raise ConflictError("原件存储暂不可用") from None
