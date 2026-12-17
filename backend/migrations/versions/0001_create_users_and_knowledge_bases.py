"""建立应用账号与公共知识库；历史结构独立于之后修改的 ORM 模型。"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """只新增两张业务表及其索引，不处理已有的手工验证表。"""
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(64, collation="C"), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("username", name="uq_users_username"),
        sa.CheckConstraint(
            "username ~ '^[a-z][a-z0-9_]{2,63}$'", name="ck_users_username_format"
        ),
        sa.CheckConstraint(
            "length(btrim(password_hash)) > 0", name="ck_users_password_hash_not_blank"
        ),
    )
    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100, collation="C"), nullable=False),
        sa.Column(
            "description", sa.Text(), server_default=sa.text("''"), nullable=False
        ),
        sa.Column("project_tag", sa.String(100), nullable=True),
        sa.Column("default_product_version", sa.String(100), nullable=True),
        sa.Column(
            "status", sa.String(20), server_default=sa.text("'active'"), nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_knowledge_bases"),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_knowledge_bases_created_by",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "length(btrim(name)) > 0 AND name = btrim(name) AND name !~ '^[[:space:]]|[[:space:]]$'",
            name="ck_knowledge_bases_name_format",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'archived', 'deleting', 'delete_failed', 'deleted')",
            name="ck_knowledge_bases_status",
        ),
    )
    op.create_index("ix_knowledge_bases_created_by", "knowledge_bases", ["created_by"])
    op.create_index(
        "uq_knowledge_bases_name_not_deleted",
        "knowledge_bases",
        ["name"],
        unique=True,
        postgresql_where=sa.text("status != 'deleted'"),
    )


def downgrade() -> None:
    """删除本版本两表及其数据；仅在确认可丢弃的环境执行回退。"""
    op.drop_index("uq_knowledge_bases_name_not_deleted", table_name="knowledge_bases")
    op.drop_index("ix_knowledge_bases_created_by", table_name="knowledge_bases")
    op.drop_table("knowledge_bases")
    op.drop_table("users")
