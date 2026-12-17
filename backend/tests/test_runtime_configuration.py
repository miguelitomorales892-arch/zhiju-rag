"""非敏感运行配置的验证、版本与索引空间边界。"""

import pytest
from pydantic import SecretStr, ValidationError

from zhiju.knowledge_base.indexing import space_signature
from zhiju.model_gateway.configuration import (
    ModelOptions,
    apply_options,
    config_version,
)
from zhiju.settings import Settings


def test_model_configuration_is_independent_and_does_not_export_credentials() -> None:
    base = Settings(
        _env_file=None, llm_api_key=SecretStr("test-secret"), embedding_model="embed-a"
    )
    options = ModelOptions.from_settings(base)
    assert "test-secret" not in options.model_dump_json()
    answer = apply_options(base, options.model_copy(update={"llm_model": "answer-b"}))
    assert config_version(base) != config_version(answer)
    assert space_signature(base) == space_signature(answer)
    reasoning = base.model_copy(update={"llm_reasoning_effort": "high"})
    assert config_version(reasoning) != config_version(base)
    assert apply_options(reasoning, options).llm_reasoning_effort == "high"
    embed = apply_options(
        base, options.model_copy(update={"embedding_model": "embed-b"})
    )
    assert space_signature(base) != space_signature(embed)
    assert embed.llm_api_key == base.llm_api_key


@pytest.mark.parametrize(
    "values",
    [
        {"llm_api_key": "bad"},
        {"llm_base_url": "https://evil.example"},
        {"llm_timeout_seconds": 301},
        {"embedding_dimensions": 0},
        {"llm_model": "bad\nmodel"},
        {"context_max_tokens": 9000, "context_window_tokens": 2048},
    ],
)
def test_model_options_reject_invalid_or_secret_fields(
    values: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        ModelOptions.model_validate(values)
