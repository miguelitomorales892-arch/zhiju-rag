"""受控HTTPS单页抓取：域名白名单、逐跳公网检查、固定IP的TLS连接。"""

import ipaddress
import json
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from pydantic import BaseModel, Field, ValidationError

from zhiju.core.errors import InvalidDocumentError, RateLimitError
from zhiju.file_rag.web_page import extract_web_page

_FETCH_SLOTS = threading.BoundedSemaphore(2)


class FetchOptions(BaseModel):
    allowed_hosts: list[str] = Field(default_factory=list)
    max_bytes: int = Field(default=2 * 1024 * 1024, ge=1, le=10 * 1024 * 1024)
    timeout_seconds: float = Field(default=15, ge=1, le=45)
    max_redirects: int = Field(default=3, ge=0, le=5)


class FetchedPage(BaseModel):
    source_url: str
    final_url: str
    fetched_at: datetime
    html: str
    title: str
    text: str
    version: str | None = None


def normalize_url(url: str, allowed_hosts: list[str]) -> str:
    """只接受精确白名单HTTPS域名与443端口；片段不发送至远端。"""
    if (
        not 0 < len(url) <= 2048
        or any(ord(char) <= 32 or ord(char) == 127 for char in url)
        or "\\" in url
    ):
        raise InvalidDocumentError("URL 包含非法字符或超过长度限制")
    try:
        parsed = urlsplit(url)
        host = (
            (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        )
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            raise ValueError("scheme or credentials")
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or ".." in host:
            raise ValueError("hostname")
        if host not in {item.lower().rstrip(".") for item in allowed_hosts}:
            raise InvalidDocumentError("URL 域名不在允许列表中")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("IP literal")
    except ValueError, UnicodeError:
        raise InvalidDocumentError("仅允许无凭据、标准端口的 HTTPS 文档地址") from None
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
    return urlunsplit(("https", host, path, query, ""))


def resolve_public(host: str) -> list[str]:
    """全部DNS结果必须为公网单播；拒绝映射、隧道和NAT64转换地址。"""
    addresses: list[str] = []
    for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        value = row[4][0]
        if row[0] not in (socket.AF_INET, socket.AF_INET6) or not isinstance(
            value, str
        ):
            raise InvalidDocumentError("域名返回不支持的网络地址")
        if value not in addresses:
            addresses.append(value)
    if not addresses:
        raise InvalidDocumentError("域名没有可用公网地址")
    for value in addresses:
        address = ipaddress.ip_address(value)
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise InvalidDocumentError("URL 解析到不允许访问的网络地址")
        if isinstance(address, ipaddress.IPv6Address) and (
            address.ipv4_mapped is not None
            or address.sixtofour is not None
            or address.teredo is not None
            or address in ipaddress.ip_network("64:ff9b::/96")
            or address in ipaddress.ip_network("64:ff9b:1::/48")
        ):
            raise InvalidDocumentError("URL 不允许地址转换或隧道网络")
    return addresses


class PinnedHTTPSConnection(HTTPSConnection):
    """仅连接已检查IP；TLS SNI和证书仍验证原域名，无二次DNS解析。"""

    def __init__(self, host: str, address: str, timeout: float) -> None:
        self.tls_context = ssl.create_default_context()
        super().__init__(host, port=443, timeout=timeout, context=self.tls_context)
        self.address = address

    def connect(self) -> None:
        family = socket.AF_INET6 if ":" in self.address else socket.AF_INET
        raw = socket.socket(family, socket.SOCK_STREAM)
        try:
            raw.settimeout(self.timeout)
            raw.connect((self.address, 443))
            self.sock = self.tls_context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def fetch_page(url: str, options: FetchOptions) -> FetchedPage:
    """抓取静态HTML；不发送凭据、Cookie、代理或浏览器身份，逐跳验证。"""
    original = normalize_url(url, options.allowed_hosts)
    current = original
    deadline = time.monotonic() + options.timeout_seconds
    visited: set[str] = set()
    try:
        for hop in range(options.max_redirects + 1):
            current = normalize_url(current, options.allowed_hosts)
            if current in visited:
                raise InvalidDocumentError("网页重定向形成循环")
            visited.add(current)
            parts = urlsplit(current)
            addresses = resolve_public(parts.hostname or "")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise InvalidDocumentError("网页抓取超时")
            connection = PinnedHTTPSConnection(
                parts.hostname or "", addresses[0], min(5, remaining)
            )
            try:
                connection.request(
                    "GET",
                    urlunsplit(("", "", parts.path, parts.query, "")),
                    headers={
                        "User-Agent": "ZhiJu-DocumentImport/1.0",
                        "Accept": "text/html, application/xhtml+xml",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    },
                )
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location or hop == options.max_redirects:
                        raise InvalidDocumentError("网页重定向缺少目标或超过次数限制")
                    current = urljoin(current, location)
                    continue
                if response.status != 200:
                    raise InvalidDocumentError(
                        f"网站拒绝访问或返回错误（HTTP {response.status}）"
                    )
                if (
                    response.getheader("Content-Encoding") or "identity"
                ).lower() != "identity":
                    raise InvalidDocumentError(
                        "不接受压缩网页响应，请选择可直接访问的文档页"
                    )
                content_type = (
                    (response.getheader("Content-Type") or "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if content_type not in {"text/html", "application/xhtml+xml"}:
                    raise InvalidDocumentError("URL 导入仅支持静态 HTML 网页")
                length = response.getheader("Content-Length")
                if length and (not length.isdigit() or int(length) > options.max_bytes):
                    raise InvalidDocumentError("网页响应大小超过限制或长度无效")
                chunks: list[bytes] = []
                size = 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise InvalidDocumentError("网页抓取超时")
                    if connection.sock is not None:
                        connection.sock.settimeout(min(5, remaining))
                    chunk = response.read1(min(65536, options.max_bytes - size + 1))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > options.max_bytes:
                        raise InvalidDocumentError("网页响应大小超过限制")
                if length is not None and size != int(length):
                    raise InvalidDocumentError("网页响应未完整接收")
                html = b"".join(chunks).decode("utf-8")
                page = extract_web_page(html)
                return FetchedPage(
                    source_url=original,
                    final_url=current,
                    fetched_at=datetime.now(UTC),
                    html=html,
                    title=page.title,
                    text=page.text,
                    version=page.version,
                )
            finally:
                connection.close()
    except OSError, HTTPException, UnicodeError:
        raise InvalidDocumentError(
            "网页连接、证书、编码或响应失败，请检查公开页面是否可访问"
        ) from None
    raise InvalidDocumentError("网页重定向超过限制")


def fetch_isolated(url: str, options: FetchOptions) -> FetchedPage:
    """总时限涵盖DNS/慢响应与解析；参数走stdin，不出现在进程命令行。"""
    normalize_url(url, options.allowed_hosts)
    if not _FETCH_SLOTS.acquire(blocking=False):
        raise RateLimitError("网页抓取繁忙，请稍后重试")
    try:
        try:
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "zhiju.file_rag.url_fetch"],
                input=json.dumps({"url": url, "options": options.model_dump()}),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=options.timeout_seconds + 2,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise InvalidDocumentError("网页抓取超时") from None
        if result.returncode:
            raise InvalidDocumentError(
                result.stdout
                if result.stdout.startswith("抓取失败：")
                else "网页抓取进程失败"
            )
        try:
            return FetchedPage.model_validate_json(result.stdout)
        except ValidationError:
            raise InvalidDocumentError("网页抓取结果结构无效") from None
    finally:
        _FETCH_SLOTS.release()


def main() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    try:
        request = json.load(sys.stdin)
        result = fetch_page(
            request["url"], FetchOptions.model_validate(request["options"])
        )
        sys.stdout.write(result.model_dump_json())
    except Exception as error:
        sys.stdout.write(
            "抓取失败："
            + (
                str(error)
                if isinstance(error, InvalidDocumentError)
                else "网页无法安全读取或解析"
            )
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
