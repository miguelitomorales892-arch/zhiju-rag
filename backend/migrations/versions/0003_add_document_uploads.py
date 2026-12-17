"""新增不可变上传申请与文本处理状态。"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """仅新增上传记录；原件由本地运行目录持久化。"""
    op.create_table(
        "document_uploads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column(
            "status", sa.String(20), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column(
            "attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("parsed_text", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "next_dispatch_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_uploads"),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_bases.id"],
            name="fk_document_uploads_knowledge_base",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name="fk_document_uploads_uploader",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name="fk_document_uploads_reviewer",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'rejected', 'queued', 'processing', 'parsed', 'failed', 'cancelled', 'deleted')",
            name="ck_document_uploads_status",
        ),
        sa.CheckConstraint(
            "byte_size > 0 AND attempts >= 0", name="ck_document_uploads_sizes"
        ),
    )
    op.create_index(
        "uq_document_uploads_content",
        "document_uploads",
        ["knowledge_base_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('rejected', 'cancelled', 'deleted')"),
    )
    op.create_index(
        "ix_document_uploads_dispatch",
        "document_uploads",
        ["status", "next_dispatch_at"],
    )
    op.create_index("ix_document_uploads_uploader", "document_uploads", ["uploaded_by"])


def downgrade() -> None:
    """回退删除申请记录，不擅自删除磁盘原件。"""
    op.drop_table("document_uploads")
