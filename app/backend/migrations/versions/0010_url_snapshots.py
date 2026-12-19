"""受控网页快照与来源元数据。"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name, size in (
        ("source_url", 2048),
        ("final_url", 2048),
        ("source_version", 100),
        ("source_title", 255),
    ):
        op.add_column(
            "document_uploads", sa.Column(name, sa.String(size), nullable=True)
        )
    op.add_column(
        "document_uploads",
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint("ck_document_uploads_status", "document_uploads", type_="check")
    op.create_check_constraint(
        "ck_document_uploads_status",
        "document_uploads",
        "status IN ('pending','rejected','queued','processing','needs_review','url_preview','parsed','failed','cancelled','deleted')",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE document_uploads SET status='cancelled' WHERE status='url_preview'"
    )
    op.drop_constraint("ck_document_uploads_status", "document_uploads", type_="check")
    op.create_check_constraint(
        "ck_document_uploads_status",
        "document_uploads",
        "status IN ('pending','rejected','queued','processing','needs_review','parsed','failed','cancelled','deleted')",
    )
    for name in (
        "source_url",
        "final_url",
        "source_version",
        "source_title",
        "fetched_at",
    ):
        op.drop_column("document_uploads", name)
