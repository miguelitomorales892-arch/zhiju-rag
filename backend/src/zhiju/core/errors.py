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
    """登录请求超过窗口限制。"""


class InvalidDocumentError(Exception):
    """文档名称、内容或资源限制不符合要求。"""
