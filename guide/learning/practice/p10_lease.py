"""用同一代次、两名领取者和手动时钟理解租约与重复写入。"""

from importlib.util import find_spec
from uuid import uuid4, uuid5


def can_renew(
    state: str, owner: str | None, caller: str, until: int | None, now: int
) -> bool:
    """只演示领取凭据和截止时刻，真实检查还需要数据库事务和授权。"""
    return state == "building" and owner == caller and until is not None and now < until


def main() -> None:
    for second in (179, 180, 181):
        allowed = can_renew("building", "A", "A", 180, second)
        print(second, allowed)

    late = can_renew("building", "B", "A", 363, 185)
    current = can_renew("building", "B", "B", 363, 185)
    cancelled = can_renew("cancelled", None, "B", 363, 190)
    print("迟到者、当前持有人、取消后", late, current, cancelled)
    assert not late and current and not cancelled, "核对 owner 和 caller 是否相同"

    generation, other = uuid4(), uuid4()
    point = uuid5(generation, "7")
    repeated = uuid5(generation, "7")
    rebuilt = uuid5(other, "7")
    print("同代重试、换代重建", point == repeated, point == rebuilt)
    assert point == repeated and point != rebuilt
    print("可找到 Celery", find_spec("celery") is not None)


if __name__ == "__main__":
    main()
