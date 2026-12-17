"""为索引代次增加版本、类型和关键词配置标识，旧代次保持向量可读。"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("index_generations", sa.Column("product_version", sa.String(100)))
    op.add_column("index_generations", sa.Column("document_type", sa.String(20)))
    op.add_column("index_generations", sa.Column("lexical_version", sa.String(100)))


def downgrade() -> None:
    op.drop_column("index_generations", "lexical_version")
    op.drop_column("index_generations", "document_type")
    op.drop_column("index_generations", "product_version")
