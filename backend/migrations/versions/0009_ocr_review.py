"""OCR 解析报告与独立质量复核。"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document_uploads",
        sa.Column(
            "processing_version", sa.Integer(), server_default="1", nullable=False
        ),
    )
    op.add_column(
        "document_uploads",
        sa.Column("parse_mode", sa.String(10), server_default="auto", nullable=False),
    )
    op.drop_index("uq_document_uploads_content", table_name="document_uploads")
    op.create_index(
        "uq_document_uploads_content",
        "document_uploads",
        ["knowledge_base_id", "content_hash", "processing_version"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('rejected', 'cancelled', 'deleted')"),
    )
    op.add_column(
        "document_uploads", sa.Column("parse_report", sa.JSON(), nullable=True)
    )
    op.add_column(
        "document_uploads", sa.Column("quality_reviewed_by", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "document_uploads",
        sa.Column("quality_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_upload_quality_reviewer",
        "document_uploads",
        "users",
        ["quality_reviewed_by"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("ck_document_uploads_status", "document_uploads", type_="check")
    op.create_check_constraint(
        "ck_document_uploads_status",
        "document_uploads",
        "status IN ('pending','rejected','queued','processing','needs_review','parsed','failed','cancelled','deleted')",
    )


def downgrade() -> None:
    # 多个有效处理版本存在时，旧唯一约束会拒绝降级；事务回滚，不能删除用户版本。
    op.drop_index("uq_document_uploads_content", table_name="document_uploads")
    op.create_index(
        "uq_document_uploads_content",
        "document_uploads",
        ["knowledge_base_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('rejected', 'cancelled', 'deleted')"),
    )
    op.drop_column("document_uploads", "parse_mode")
    op.drop_column("document_uploads", "processing_version")
    # 不能把尚未确认的识别结果降级成可索引状态。
    op.execute(
        "UPDATE document_uploads SET status='failed', error_code='ocr_review_required', parsed_text=NULL WHERE status='needs_review'"
    )
    op.drop_constraint("ck_document_uploads_status", "document_uploads", type_="check")
    op.create_check_constraint(
        "ck_document_uploads_status",
        "document_uploads",
        "status IN ('pending','rejected','queued','processing','parsed','failed','cancelled','deleted')",
    )
    op.drop_constraint(
        "fk_upload_quality_reviewer", "document_uploads", type_="foreignkey"
    )
    for column in ("parse_report", "quality_reviewed_by", "quality_reviewed_at"):
        op.drop_column("document_uploads", column)
