"""仅配置本应用的脱敏问答诊断，不开启第三方 HTTP 调试日志。"""

import logging


def configure_chat_logging() -> None:
    logger = logging.getLogger("zhiju.chat")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
