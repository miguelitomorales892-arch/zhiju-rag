"""非敏感模型修订、执行摘要及人工反馈。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_uploads", sa.Column("execution", JSONB(), nullable=True))
    op.add_column("index_generations", sa.Column("execution", JSONB(), nullable=True))
    op.create_table(
        "model_config_revisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("options", JSONB(), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_config_actor", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_config_revisions"),
    )
    op.create_table(
        "execution_traces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_trace_owner", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "turn_id",
            sa.Uuid(),
            sa.ForeignKey(
                "conversation_turns.id", name="fk_trace_turn", ondelete="CASCADE"
            ),
        ),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_execution_traces"),
    )
    op.create_index(
        "ix_traces_owner_created", "execution_traces", ["owner_id", "created_at"]
    )
    op.create_table(
        "answer_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "trace_id",
            sa.Uuid(),
            sa.ForeignKey(
                "execution_traces.id", name="fk_feedback_trace", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("comment", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_answer_feedback"),
        sa.UniqueConstraint("trace_id", name="uq_feedback_trace"),
        sa.CheckConstraint(
            "category IN ('missing','answer','citation','version','other')",
            name="ck_feedback_category",
        ),
        sa.CheckConstraint(
            "status IN ('pending','reviewed','resolved')", name="ck_feedback_status"
        ),
    )


def downgrade() -> None:
    op.drop_column("index_generations", "execution")
    op.drop_column("document_uploads", "execution")
    op.drop_table("answer_feedback")
    op.drop_table("execution_traces")
    op.drop_table("model_config_revisions")
