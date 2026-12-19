"""根据已核验的单价与供应商用量估算费用；不代替账单或货币硬限额。"""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TokenPrice(BaseModel):
    """固定模型/地域/档位的价格快照；缓存输入是总输入的子集。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    model: str = Field(min_length=1)
    region: str = Field(min_length=1)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    checked_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_url: str = Field(pattern=r"^https://")
    input_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    cached_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    output_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    max_input_tokens: int = Field(gt=0)
    pricing_basis: str = "published_list_price"


def estimate_cost(
    price: TokenPrice,
    *,
    model: str,
    region: str,
    input_tokens: int | None,
    output_tokens: int | None,
    cached_tokens: int | None = None,
) -> dict[str, Any]:
    """缺少用量/档位不匹配返回未知；缓存未报告按无折扣上界估算，不猜实际折扣。"""
    for value in (input_tokens, output_tokens, cached_tokens):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("Token用量必须是非负整数或未知")
    if cached_tokens is not None and (
        input_tokens is None or cached_tokens > input_tokens
    ):
        raise ValueError("缓存Token不能超过总输入或脱离总输入计量")
    result: dict[str, Any] = {
        "status": "unknown",
        "amount": None,
        "currency": price.currency,
        "price": price.model_dump(mode="json"),
        "is_invoice": False,
        "cache_discount": "reported" if cached_tokens is not None else "not_assumed",
    }
    if model != price.model or region != price.region:
        result["reason"] = "model_or_region_mismatch"
    elif input_tokens is None or output_tokens is None:
        result["reason"] = "missing_usage"
    elif input_tokens > price.max_input_tokens:
        result["reason"] = "outside_price_tier"
    else:
        cached = cached_tokens or 0
        amount = (
            (input_tokens - cached) * price.input_per_million
            + cached * price.cached_per_million
            + output_tokens * price.output_per_million
        ) / Decimal(1000000)
        result.update(status="estimated", amount=format(amount, "f"))
    return result
