"""基于冻结文档相关性标注的排序指标，不依赖模型评分。"""

import math
from collections.abc import Mapping, Sequence


def rank_metrics(
    judgments: Mapping[str, int], retrieved: Sequence[str], *, k: int = 5
) -> dict[str, float | int | None]:
    """计算文档级nDCG/MRR/Recall；按首次出现去重后取K。

    相关性为0～3整数，nDCG使用2**grade-1增益。未标注文档按0增益，
    另报unjudged，避免把不完整标注误称为完整负例。无正例返回不适用。
    本指标不替代要求覆盖全部必要事实的证据组Recall。
    """
    if type(k) is not int or k < 1:
        raise ValueError("K必须为正整数")
    if any(
        not isinstance(doc, str)
        or not doc.strip()
        or type(grade) is not int
        or not 0 <= grade <= 3
        for doc, grade in judgments.items()
    ) or any(not isinstance(doc, str) or not doc.strip() for doc in retrieved):
        raise ValueError("文档ID或相关性等级无效")
    ranked = list(dict.fromkeys(retrieved))[:k]
    positives = {doc for doc, grade in judgments.items() if grade > 0}
    scores = [judgments.get(doc, 0) for doc in ranked]
    ideal = sorted(judgments.values(), reverse=True)[:k]
    dcg = sum((2**grade - 1) / math.log2(i + 2) for i, grade in enumerate(scores))
    idcg = sum((2**grade - 1) / math.log2(i + 2) for i, grade in enumerate(ideal))
    first = next((i + 1 for i, grade in enumerate(scores) if grade > 0), None)
    return {
        "k": k,
        "retrieved_documents": len(ranked),
        "positive_documents": len(positives),
        "unjudged": sum(doc not in judgments for doc in ranked),
        "ndcg": dcg / idcg if idcg else None,
        "mrr": (1 / first if first else 0.0) if positives else None,
        "recall": len(positives.intersection(ranked)) / len(positives)
        if positives
        else None,
    }
