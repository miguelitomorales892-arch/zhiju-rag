"""深入检索账号日预算。"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deep_usage",
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("reserved_tokens", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name="fk_deep_usage_actor", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("actor_id", "day", name="pk_deep_usage"),
    )


def downgrade() -> None:
    op.drop_table("deep_usage")
