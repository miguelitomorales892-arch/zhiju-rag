"""业务错误不依赖 FastAPI，由 HTTP 边界统一转换。"""


class UnauthenticatedError(Exception):
    """凭据无效或身份已失效。"""


class ForbiddenError(Exception):
    """当前身份不允许执行操作。"""


class NotFoundError(Exception):
    """资源不存在或对当前账号不可见。"""


class ConflictError(Exception):
    """当前状态或唯一约束与请求冲突。"""


class RateLimitError(Exception):
    """请求超过频率或并发限制，仅有明确等待窗口时建议重试时间。"""

    def __init__(self, message: str, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class InvalidDocumentError(Exception):
    """文档名称、内容或资源限制不符合要求。"""
