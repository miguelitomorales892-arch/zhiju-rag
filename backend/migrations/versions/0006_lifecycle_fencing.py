"""解析任务使用独立领取令牌，索引任务可显式取消。"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_uploads", sa.Column("lease_token", sa.Uuid()))
    op.drop_constraint(
        "ck_index_generations_status", "index_generations", type_="check"
    )
    op.create_check_constraint(
        "ck_index_generations_status",
        "index_generations",
        "status IN ('queued','building','failed','cancelled','published','retired','deleting','delete_failed','deleted')",
    )


def downgrade() -> None:
    # 降级保留记录并转为不可发布的失败任务，避免旧版本不认识取消状态。
    op.execute(
        "UPDATE index_generations SET status='failed', error_code='task_cancelled' WHERE status='cancelled'"
    )
    op.drop_constraint(
        "ck_index_generations_status", "index_generations", type_="check"
    )
    op.create_check_constraint(
        "ck_index_generations_status",
        "index_generations",
        "status IN ('queued','building','failed','published','retired','deleting','delete_failed','deleted')",
    )
    op.drop_column("document_uploads", "lease_token")
