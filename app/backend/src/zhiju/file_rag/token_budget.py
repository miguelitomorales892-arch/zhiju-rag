"""本地token估算；缺少模型分词数据时明确使用保守字节预算。"""

import hashlib
from functools import lru_cache
from pathlib import Path

from tokenizers import Tokenizer


@lru_cache(maxsize=4)
def _load_tokenizer(path: Path) -> tuple[Tokenizer, str]:
    """模型数据只读且不执行Python，文件更新后需重启进程使缓存失效。"""
    try:
        data = path.read_bytes()
        return Tokenizer.from_str(data.decode("utf-8")), hashlib.sha256(
            data
        ).hexdigest()
    except Exception:
        raise ValueError("本地tokenizer文件缺失或格式无效") from None


class TokenCounter:
    """不将本地估算当供应商计费；协议附加token由上下文组装单独预留。"""

    def __init__(self, path: Path | None = None) -> None:
        self._tokenizer: Tokenizer | None = None
        self.fingerprint: str | None = None
        if path is not None:
            self._tokenizer, self.fingerprint = _load_tokenizer(path.resolve())
        self.method = "local_tokenizer_estimate" if path else "utf8_bytes_conservative"

    def count(self, text: str) -> int:
        if self._tokenizer is None:
            return len(text.encode("utf-8"))
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def prefix(self, text: str, budget: int) -> str:
        """返回原文前缀，绝不通过decode token产生替换字符或伪造偏移。"""
        if budget <= 0:
            return ""
        if self._tokenizer is None:
            return text.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
        if self.count(text) <= budget:
            return text
        low, high = 0, len(text)
        # BPE前缀计数不必严格单调；这里只承诺已核验的可容纳前缀，不承诺最长。
        while low < high:
            middle = (low + high + 1) // 2
            if self.count(text[:middle]) <= budget:
                low = middle
            else:
                high = middle - 1
        return text[:low]
