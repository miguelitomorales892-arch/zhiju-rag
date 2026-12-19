"""本地token估算与Unicode原文前缀预算，不依赖外部模型文件。"""

from pathlib import Path

import pytest

from zhiju.file_rag.token_budget import TokenCounter


def test_conservative_counter_preserves_unicode_and_prefix() -> None:
    counter = TokenCounter()
    assert counter.method == "utf8_bytes_conservative"
    assert counter.count("A中😀") == 8
    assert counter.prefix("A中😀后文", 7) == "A中"
    assert counter.prefix("中", 0) == ""


def test_local_tokenizer_and_bad_path_are_explicit(tmp_path: Path) -> None:
    from tokenizers import Tokenizer, models, pre_tokenizers

    tokenizer = Tokenizer(
        models.WordLevel({"[UNK]": 0, "hello": 1, "world": 2}, unk_token="[UNK]")
    )
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    path = tmp_path / "tokenizer.json"
    tokenizer.save(str(path))
    counter = TokenCounter(path)
    assert counter.method == "local_tokenizer_estimate"
    assert counter.count("hello world") == 2
    assert counter.count(counter.prefix("hello world", 1)) <= 1
    with pytest.raises(ValueError, match="tokenizer"):
        TokenCounter(tmp_path / "missing.json")
