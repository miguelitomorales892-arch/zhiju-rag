"""保存有界澄清候选与用户选择，不改变旧问答记录。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns", sa.Column("target_context", JSONB(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("conversation_turns", "target_context")
