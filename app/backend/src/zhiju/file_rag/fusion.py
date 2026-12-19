"""按名次融合，不把不同检索器的原始分数直接相加。"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from zhiju.file_rag.vector_store import VectorHit


@dataclass(frozen=True)
class RankedHit:
    id: UUID
    score: float
    vector_rank: int | None = None
    vector_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None


def fuse_ranks(
    vector: Sequence[VectorHit], keyword: Sequence[VectorHit]
) -> list[RankedHit]:
    """两路等权RRF，k=60；同一路重复ID只计一次，并列按UUID稳定排序。"""
    lanes = []
    for hits in (vector, keyword):
        unique: dict[UUID, tuple[int, float]] = {}
        for hit in hits:
            if hit.id not in unique:
                unique[hit.id] = (len(unique) + 1, hit.score)
        lanes.append(unique)
    result = []
    for key in lanes[0].keys() | lanes[1].keys():
        vr, vs = lanes[0].get(key, (None, None))
        kr, ks = lanes[1].get(key, (None, None))
        score = sum(1 / (60 + rank) for rank in (vr, kr) if rank is not None)
        result.append(RankedHit(key, score, vr, vs, kr, ks))
    return sorted(result, key=lambda item: (-item.score, item.id.int))
