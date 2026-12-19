"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

revision: str = ${repr(up_revision)}
down_revision: str | Sequence[str] | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    """应用本次结构变更；自动生成内容须审阅后执行。"""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """回退本次结构变更；执行前确认可能的数据损失。"""
    ${downgrades if downgrades else "pass"}
