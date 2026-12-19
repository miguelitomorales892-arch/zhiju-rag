from unittest.mock import Mock

import pytest

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.url_fetch import (
    FetchOptions,
    fetch_page,
    normalize_url,
    resolve_public,
)
from zhiju.file_rag.web_page import extract_web_page


@pytest.mark.parametrize(
    "url",
    [
        "http://docs.example.com/a",
        "https://evil.test/",
        "https://docs.example.com.evil.test/",
        "https://user:pass@docs.example.com/",
        "https://docs.example.com:8443/",
        "https://127.0.0.1/",
        "https://docs.example.com/\\evil",
        "https://docs.example.com/\nX: y",
    ],
)
def test_url_rejects_disallowed_destinations(url: str) -> None:
    with pytest.raises(InvalidDocumentError):
        normalize_url(url, ["docs.example.com"])


def test_normalization_removes_fragment_and_preserves_query() -> None:
    assert (
        normalize_url(
            "https://DOCS.EXAMPLE.COM:443/guide?q=1#part", ["docs.example.com"]
        )
        == "https://docs.example.com/guide?q=1"
    )


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "192.168.1.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
def test_dns_answers_must_all_be_public(
    monkeypatch: pytest.MonkeyPatch, ip: str
) -> None:
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.socket.getaddrinfo",
        lambda *args, **kwargs: [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", (ip, 443)),
        ],
    )
    with pytest.raises(InvalidDocumentError):
        resolve_public("docs.example.com")


def test_redirect_is_revalidated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.resolve_public", lambda host: ["93.184.216.34"]
    )
    response = Mock(status=302)
    response.getheader.side_effect = lambda key, default=None: {
        "Location": "https://127.0.0.1/secret"
    }.get(key, default)
    connection = Mock()
    connection.getresponse.return_value = response
    factory = Mock(return_value=connection)
    monkeypatch.setattr("zhiju.file_rag.url_fetch.PinnedHTTPSConnection", factory)
    with pytest.raises(InvalidDocumentError):
        fetch_page(
            "https://docs.example.com/",
            FetchOptions(allowed_hosts=["docs.example.com"]),
        )
    assert factory.call_count == 1
    connection.close.assert_called_once()


def test_login_page_is_rejected_and_scripts_not_extracted() -> None:
    with pytest.raises(InvalidDocumentError, match="登录"):
        extract_web_page('<html><form><input type="password"></form></html>')
    result = extract_web_page(
        '<html><title>Guide v2</title><main><h1 id="config">Config</h1><p>Timeout 37 seconds</p><script>SECRET</script></main></html>'
    )
    assert "37 seconds" in result.text and "SECRET" not in result.text
    assert result.title == "Guide v2"


@pytest.mark.parametrize(
    "headers,body,status",
    [
        ({"Content-Length": "2048"}, b"", 200),
        ({"Content-Length": "invalid"}, b"", 200),
        ({"Content-Encoding": "gzip"}, b"compressed", 200),
        ({"Content-Type": "application/pdf"}, b"pdf", 200),
        ({}, b"x" * 1100, 200),
        ({}, b"", 401),
        ({}, b"", 403),
        ({}, b"", 500),
        ({}, b"\xff\xfe", 200),
        ({"Content-Length": "100"}, b"<p>short</p>", 200),
    ],
)
def test_response_limits_fail_closed(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], body: bytes, status: int
) -> None:
    from io import BytesIO

    response = Mock(status=status)
    all_headers = {"Content-Type": "text/html", **headers}
    response.getheader.side_effect = lambda key, default=None: all_headers.get(
        key, default
    )
    response.read1.side_effect = BytesIO(body).read
    connection = Mock()
    connection.getresponse.return_value = response
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.resolve_public", lambda host: ["93.184.216.34"]
    )
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.PinnedHTTPSConnection", lambda *args: connection
    )
    with pytest.raises(InvalidDocumentError):
        fetch_page(
            "https://docs.example.com/",
            FetchOptions(allowed_hosts=["docs.example.com"], max_bytes=1024),
        )
    connection.close.assert_called_once()


def test_pinned_connection_uses_ip_and_original_tls_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zhiju.file_rag.url_fetch import PinnedHTTPSConnection

    raw = Mock()
    tls = Mock()
    monkeypatch.setattr("zhiju.file_rag.url_fetch.socket.socket", lambda *args: raw)
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.ssl.create_default_context", lambda: tls
    )
    connection = PinnedHTTPSConnection("docs.example.com", "93.184.216.34", 2)
    connection.connect()
    raw.connect.assert_called_once_with(("93.184.216.34", 443))
    tls.wrap_socket.assert_called_once_with(raw, server_hostname="docs.example.com")
    connection.close()


def test_isolated_timeout_releases_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from zhiju.file_rag.url_fetch import fetch_isolated

    def timeout(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired("internal", 1)

    monkeypatch.setattr("zhiju.file_rag.url_fetch.subprocess.run", timeout)
    for _ in range(3):
        with pytest.raises(InvalidDocumentError, match="超时"):
            fetch_isolated(
                "https://docs.example.com/",
                FetchOptions(allowed_hosts=["docs.example.com"]),
            )


def test_void_tags_do_not_drop_main_body() -> None:
    result = extract_web_page(
        '<html><nav>menu</nav><div role="main"><h1>Guide</h1><img src="ignore"/><br/><p>Timeout 37 seconds</p></div><footer>footer</footer></html>'
    )
    assert (
        "37 seconds" in result.text
        and "menu" not in result.text
        and "footer" not in result.text
    )


@pytest.mark.parametrize("hidden", ["template", "noscript", "object"])
def test_hidden_wrapper_cannot_supply_main_body(hidden: str) -> None:
    result = extract_web_page(
        f"<{hidden}><main><p>INERT_TEMPLATE_ONLY</p></main></{hidden}><body><p>Visible documentation</p></body>"
    )
    assert "Visible documentation" in result.text
    assert "INERT_TEMPLATE_ONLY" not in result.text


@pytest.mark.parametrize("location,budget", [("/", 3), ("/next", 0)])
def test_redirect_loop_and_budget_are_bounded(
    monkeypatch: pytest.MonkeyPatch, location: str, budget: int
) -> None:
    response = Mock(status=302)
    response.getheader.side_effect = lambda key, default=None: (
        location if key == "Location" else default
    )
    connection = Mock()
    connection.getresponse.return_value = response
    factory = Mock(return_value=connection)
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.resolve_public", lambda host: ["93.184.216.34"]
    )
    monkeypatch.setattr("zhiju.file_rag.url_fetch.PinnedHTTPSConnection", factory)
    with pytest.raises(InvalidDocumentError, match="重定向"):
        fetch_page(
            "https://docs.example.com/",
            FetchOptions(allowed_hosts=["docs.example.com"], max_redirects=budget),
        )
    assert factory.call_count == 1


def test_fetch_sends_no_credentials_or_compression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from io import BytesIO

    response = Mock(status=200)
    response.getheader.side_effect = lambda key, default=None: (
        "text/html" if key == "Content-Type" else default
    )
    response.read1.side_effect = BytesIO(
        b"<h1>Guide</h1><p>Timeout 37 seconds.</p>"
    ).read
    connection = Mock()
    connection.getresponse.return_value = response
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.resolve_public", lambda host: ["93.184.216.34"]
    )
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.PinnedHTTPSConnection", lambda *args: connection
    )
    result = fetch_page(
        "https://docs.example.com/", FetchOptions(allowed_hosts=["docs.example.com"])
    )
    assert "37 seconds" in result.text
    headers = connection.request.call_args.kwargs["headers"]
    assert headers["Accept-Encoding"] == "identity"
    assert (
        "Cookie" not in headers
        and "Authorization" not in headers
        and "Proxy-Authorization" not in headers
    )


def test_tls_failure_closes_raw_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import ssl

    from zhiju.file_rag.url_fetch import PinnedHTTPSConnection

    raw = Mock()
    tls = Mock()
    tls.wrap_socket.side_effect = ssl.SSLError("test certificate failure")
    monkeypatch.setattr("zhiju.file_rag.url_fetch.socket.socket", lambda *args: raw)
    monkeypatch.setattr(
        "zhiju.file_rag.url_fetch.ssl.create_default_context", lambda: tls
    )
    with pytest.raises(ssl.SSLError):
        PinnedHTTPSConnection("docs.example.com", "93.184.216.34", 1).connect()
    raw.close.assert_called_once()
