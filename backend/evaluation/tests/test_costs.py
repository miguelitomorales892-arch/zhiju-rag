"""费用是可追溯估算；缓存不能重复收费，缺失用量不能被当作免费。"""

from decimal import Decimal

import pytest
from evaluation.costs import TokenPrice, estimate_cost


def price() -> TokenPrice:
    return TokenPrice(
        model="test",
        region="test",
        currency="CNY",
        checked_on="2026-11-06",
        source_url="https://example.invalid/pricing",
        input_per_million=Decimal("2"),
        cached_per_million=Decimal("0.4"),
        output_per_million=Decimal("8"),
        max_input_tokens=256000,
    )


def test_cache_is_subset_of_input_and_amount_is_decimal() -> None:
    result = estimate_cost(
        price(),
        model="test",
        region="test",
        input_tokens=1000,
        cached_tokens=200,
        output_tokens=100,
    )
    assert result["amount"] == "0.00248" and result["status"] == "estimated"


def test_missing_usage_stays_unknown_and_zero_is_valid() -> None:
    assert (
        estimate_cost(
            price(), model="test", region="test", input_tokens=None, output_tokens=None
        )["amount"]
        is None
    )
    assert (
        Decimal(
            estimate_cost(
                price(), model="test", region="test", input_tokens=0, output_tokens=0
            )["amount"]
        )
        == 0
    )


@pytest.mark.parametrize(
    "kwargs", [dict(cached_tokens=11), dict(input_tokens=-1), dict(input_tokens=True)]
)
def test_invalid_usage_rejected(kwargs: dict[str, int]) -> None:
    params = dict(input_tokens=10, output_tokens=1, **{})
    params.update(kwargs)
    with pytest.raises(ValueError):
        estimate_cost(price(), model="test", region="test", **params)


def test_wrong_region_or_price_tier_remains_unknown() -> None:
    assert (
        estimate_cost(
            price(), model="test", region="other", input_tokens=10, output_tokens=1
        )["status"]
        == "unknown"
    )
    assert (
        estimate_cost(
            price(), model="test", region="test", input_tokens=300000, output_tokens=1
        )["status"]
        == "unknown"
    )
