"""受控单页网页预览、确认与刷新入口。"""

from uuid import UUID

from fastapi import APIRouter, HTTPException

from zhiju.api.dependencies import AdminUser, AppSettings, Database
from zhiju.api.schemas.documents import (
    ReviewRequest,
    UploadView,
    UrlPreviewRequest,
    UrlPreviewResult,
)
from zhiju.core.errors import ConflictError, InvalidDocumentError
from zhiju.knowledge_base import url_imports

router = APIRouter(tags=["网页导入"])


@router.post("/knowledge-bases/{knowledge_base_id}/url-preview")
def preview_url(
    knowledge_base_id: UUID,
    body: UrlPreviewRequest,
    admin: AdminUser,
    engine: Database,
    settings: AppSettings,
) -> UrlPreviewResult:
    """仅管理员可触发出站抓取，返回待确认的不可变预览。"""
    try:
        upload, unchanged = url_imports.preview_url(
            engine,
            settings,
            admin.id,
            knowledge_base_id,
            body.url,
            body.product_version,
        )
        return UrlPreviewResult(
            upload=UploadView.model_validate(upload), unchanged=unchanged
        )
    except InvalidDocumentError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except OSError:
        raise ConflictError("网页原件存储暂不可用") from None


@router.post("/uploads/{upload_id}/url-confirm")
def confirm_url(
    upload_id: UUID, body: ReviewRequest, admin: AdminUser, engine: Database
) -> UploadView:
    return UploadView.model_validate(
        url_imports.confirm_url(engine, admin.id, upload_id, body.decision)
    )


@router.post("/uploads/{upload_id}/url-refresh")
def refresh_url(
    upload_id: UUID, admin: AdminUser, engine: Database, settings: AppSettings
) -> UrlPreviewResult:
    try:
        upload, unchanged = url_imports.refresh_url(
            engine, settings, admin.id, upload_id
        )
        return UrlPreviewResult(
            upload=UploadView.model_validate(upload), unchanged=unchanged
        )
    except InvalidDocumentError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except OSError:
        raise ConflictError("网页原件存储暂不可用") from None
