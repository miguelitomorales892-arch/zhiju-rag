"""逻辑文档、独立索引代次与可追溯片段。"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """只增加新表，不修改原件与账号。"""
    op.create_table(
        "documents",
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "knowledge_base_id",
            sa.Uuid(),
            sa.ForeignKey(
                "knowledge_bases.id",
                name="fk_documents_knowledge_base",
                ondelete="RESTRICT",
            ),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("current_generation_id", sa.Uuid()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('active','deleting','delete_failed','deleted')",
            name="ck_documents_status",
        ),
    )
    op.create_index("ix_documents_knowledge_base", "documents", ["knowledge_base_id"])
    op.create_table(
        "index_generations",
        sa.PrimaryKeyConstraint("id", name="pk_index_generations"),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey(
                "documents.id",
                name="fk_index_generations_document",
                ondelete="RESTRICT",
            ),
            nullable=False,
        ),
        sa.Column(
            "upload_id",
            sa.Uuid(),
            sa.ForeignKey(
                "document_uploads.id",
                name="fk_index_generations_upload",
                ondelete="RESTRICT",
            ),
            nullable=False,
        ),
        sa.Column(
            "requested_by",
            sa.Uuid(),
            sa.ForeignKey(
                "users.id", name="fk_index_generations_requester", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("space_signature", sa.String(64), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("splitting_version", sa.String(100), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column(
            "next_dispatch_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('queued','building','failed','published','retired','deleting','delete_failed','deleted')",
            name="ck_index_generations_status",
        ),
    )
    op.create_index(
        "uq_index_generations_candidate",
        "index_generations",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','building')"),
    )
    op.create_index(
        "ix_index_generations_dispatch",
        "index_generations",
        ["status", "next_dispatch_at"],
    )
    op.create_table(
        "document_chunks",
        sa.PrimaryKeyConstraint("id", name="pk_document_chunks"),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "generation_id",
            sa.Uuid(),
            sa.ForeignKey(
                "index_generations.id",
                name="fk_document_chunks_generation",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("title_path", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "generation_id", "ordinal", name="uq_document_chunks_ordinal"
        ),
    )


def downgrade() -> None:
    """按依赖逆序移除本次新增对象。"""
    op.drop_table("document_chunks")
    op.drop_table("index_generations")
    op.drop_table("documents")
