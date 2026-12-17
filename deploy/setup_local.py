"""在无网络的 Python 容器中为首次本地部署创建私有 .env。"""

import secrets
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


def _prompt(label: str, default: str = "", *, secret: bool = False) -> str:
    """密钥只接受隐藏输入。所有外部值写入 Compose 单引号字面量。"""
    prompt = f"{label} [{default}]：" if default else f"{label}："
    while True:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            value = (getpass(prompt) if secret else input(prompt)).strip() or default
        if secret and (not value.isascii() or " " in value):
            print("密钥应为不含空格的 ASCII 字符，请核对后重试。")
            continue
        if value.isprintable() and "'" not in value and "\\" not in value:
            return value
        print("输入不能包含控制字符、单引号或反斜杠，请重新输入。")


def _base_url(label: str, suffix: str, default: str = "") -> str:
    """兼容从供应商文档粘贴完整接口地址的情况。"""
    while True:
        value = _prompt(label, default).rstrip("/")
        try:
            url = urlsplit(value)
            port = url.port
        except ValueError:
            print("请检查地址中的主机和端口。")
            continue
        if (
            url.scheme == "https"
            and url.hostname
            and port != 0
            and not any(c in value for c in " @?#{}<>")
        ):
            return value.removesuffix(suffix) if url.path.endswith(suffix) else value
        print("请填写实际的 HTTPS 服务根地址，去掉账号、参数和占位符。")


def _model_settings() -> dict[str, str]:
    print("入库和问答会向模型服务发送资料和问题，可能收费。此向导不会调用模型。")
    key = _prompt("DeepSeek API Key（输入隐藏，直接回车跳过模型配置）", secret=True)
    if not key:
        print("已跳过。可先登录管理，入库和问答前请在 .env 补齐模型配置并重新启动。")
        return {}
    model = _prompt("回答模型名", "deepseek-flash")
    base_url = _base_url(
        "回答服务根地址", "/chat/completions", "https://api.deepseek.com"
    )
    print(
        "向量服务需单独配置。请从控制台复制 OpenAI 兼容的 HTTPS 地址，示例见 docs/deployment.md。"
    )
    embedding_url = _base_url("向量服务根地址", "/embeddings")
    embedding_model = _prompt("向量模型名", "text-embedding-v4")
    while True:
        dimensions = _prompt("向量维度（1～4096）", "1024")
        if (
            dimensions.isascii()
            and dimensions.isdecimal()
            and len(dimensions) <= 4
            and 1 <= int(dimensions) <= 4096
        ):
            break
        print("维度须为 1～4096 之间的整数，请核对模型设置。")
    embedding_key = _prompt("向量服务 API Key（输入隐藏）", secret=True)
    while not embedding_key:
        embedding_key = _prompt("请填写向量服务 API Key（输入隐藏）", secret=True)
    return {
        "LLM_API_KEY": key,
        "LLM_MODEL": model,
        "LLM_BASE_URL": base_url,
        "EMBEDDING_BASE_URL": embedding_url,
        "EMBEDDING_MODEL": embedding_model,
        "EMBEDDING_DIMENSIONS": dimensions,
        "EMBEDDING_API_KEY": embedding_key,
    }


def create_config(root: Path) -> None:
    """写完后再创建硬链接，避免半写文件或并发启动覆盖另一份配置。"""
    target = root / ".env"
    if target.exists():
        raise FileExistsError
    template = (root / ".env.example").read_text(encoding="utf-8")
    tag = f"local-{secrets.token_hex(5)}"
    values = {
        "ZHIJU_TAG": tag,
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "REDIS_PASSWORD": secrets.token_hex(24),
        "QDRANT_API_KEY": secrets.token_hex(24),
    }
    # 单引号阻止 Compose 展开密钥中的 $，也保留 # 等特殊字符。
    values.update({key: f"'{value}'" for key, value in _model_settings().items()})
    with NamedTemporaryFile(
        "w", dir=root, prefix=".env.", encoding="utf-8", delete_on_close=False
    ) as temp:
        temp.write(f"COMPOSE_PROJECT_NAME=zhiju-{tag}\n")
        for line in template.splitlines():
            name = line.partition("=")[0]
            if name in values:
                line = f"{name}={values.pop(name)}"
            temp.write(line + "\n")
        if values:
            raise ValueError(".env.example 缺少必要配置项，请检查源码包。")
        temp.close()
        target.hardlink_to(temp.name)


def main() -> int:
    """从项目根目录运行，现有配置保持不变。"""
    try:
        create_config(Path.cwd())
    except FileExistsError:
        print("已有 .env，沿用现有配置。")
    except EOFError, KeyboardInterrupt:
        print("\n已取消首次配置。", file=sys.stderr)
        return 130
    except GetPassWarning:
        print("无法隐藏密钥，请使用交互式终端。", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"无法创建 .env，{error}", file=sys.stderr)
        return 1
    else:
        print("已生成三项存储凭据并写入 .env。请妥善保存，不要随源码分享。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
