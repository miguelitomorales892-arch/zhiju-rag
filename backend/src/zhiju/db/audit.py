"""管理变更的最小记录。只在已授权的写事务中调用。"""

from uuid import UUID

from sqlalchemy.orm import Session

from zhiju.db.models import AdminAudit


def record_admin_action(
    session: Session,
    actor_id: UUID,
    action: str,
    target_type: str,
    target_id: UUID | int,
    target_name: str | None = None,
) -> None:
    """随业务变更一起提交或回滚。名称仅记录账号或库名，资料以标识定位。"""
    session.add(
        AdminAudit(
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            target_name=target_name,
        )
    )
