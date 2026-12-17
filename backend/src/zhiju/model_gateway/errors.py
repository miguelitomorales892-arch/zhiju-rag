"""供应商错误归一化，不引用响应体或带凭据的异常字符串。"""


def response_code(status: int) -> str:
    """将供应商状态映射为可公开的有限错误原因。"""
    if status in (401, 403):
        return "credentials"
    if status == 402:
        return "payment_required"
    if status == 429:
        return "rate_limited"
    if status in (400, 404, 422):
        return "unsupported"
    return "unavailable"


def safe_message(code: str) -> str:
    """返回固定错误文案，不插入上游正文或地址。"""
    return {
        "credentials": "模型凭据无效或无访问权限",
        "payment_required": "模型服务返回 402，请联系管理员检查余额和计费状态",
        "rate_limited": "模型服务限流，请稍后重试",
        "unsupported": "模型或请求能力不支持，请核对模型名称和参数",
        "timeout": "模型服务请求超时",
    }.get(code, "模型服务暂不可用或响应无效")
