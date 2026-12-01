"""Image loading limits for payloads an LLM wrote."""

from __future__ import annotations

import base64
import socket
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from imagespec import RenderError
from imagespec.untrusted import (
    decode_data_url,
    fetch_public_image,
    images,
    is_public_address,
    resolve_public_addresses,
    validate_untrusted_payload,
)


def png_bytes(size=(8, 8)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, "red").save(buffer, "PNG")
    return buffer.getvalue()


def data_url(size=(8, 8)) -> str:
    return "data:image/png;base64," + base64.b64encode(png_bytes(size)).decode()


def addrinfo(*addresses: str):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 443)) for a in addresses]


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "192.168.1.5",
        "172.16.0.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "ff02::1",
        "fec0::1",
        "::ffff:10.0.0.1",
        "::ffff:127.0.0.1",
        "64:ff9b::a00:1",
        "2002:7f00:1::",
        "not an address",
    ],
)
def test_non_public_addresses_are_refused(address: str) -> None:
    assert not is_public_address(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_address(address)


def test_resolve_requires_every_address_to_be_public() -> None:
    with (
        patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34", "10.0.0.5")),
        pytest.raises(RenderError, match="not a public address"),
    ):
        resolve_public_addresses("rebind.example", 443)
    with patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34")):
        assert resolve_public_addresses("example.com", 443) == ["93.184.216.34"]
    with (
        patch("socket.getaddrinfo", side_effect=socket.gaierror("nope")),
        pytest.raises(RenderError, match="cannot be resolved"),
    ):
        resolve_public_addresses("nowhere.invalid", 443)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/a.png",
        "file:///etc/passwd",
        "ftp://example.com/a",
        "https://u:p@x.com/a",
    ],
)
def test_fetch_refuses_other_urls(url: str) -> None:
    with pytest.raises(RenderError):
        fetch_public_image(url)


def test_fetch_refuses_private_host_without_connecting() -> None:
    with (
        patch("socket.getaddrinfo", return_value=addrinfo("127.0.0.1")),
        patch.object(images, "_fetch_once") as fetch,
        pytest.raises(RenderError, match="not a public"),
    ):
        fetch_public_image("https://localhost/a.png")
    fetch.assert_not_called()


def test_fetch_checks_every_redirect_hop() -> None:
    answers = {"good.example": ["93.184.216.34"], "inner.example": ["10.1.2.3"]}

    def resolve(host, port, **kwargs):
        return addrinfo(*answers[host])

    with (
        patch("socket.getaddrinfo", side_effect=resolve),
        patch.object(images, "_fetch_once", return_value=(302, "https://inner.example/x", b"")) as fetch,
        pytest.raises(RenderError, match="not a public"),
    ):
        fetch_public_image("https://good.example/a.png")
    assert fetch.call_count == 1

    with (
        patch("socket.getaddrinfo", side_effect=resolve),
        patch.object(images, "_fetch_once", return_value=(302, "http://good.example/x", b"")),
        pytest.raises(RenderError, match="only https"),
    ):
        fetch_public_image("https://good.example/a.png")


def test_fetch_limits_redirects_and_returns_image() -> None:
    with (
        patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34")),
        patch.object(images, "_fetch_once", return_value=(302, "/again", b"")),
        pytest.raises(RenderError, match="too many times"),
    ):
        fetch_public_image("https://good.example/a.png")

    results = [(301, "/b.png", b""), (200, None, png_bytes())]
    with (
        patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34")),
        patch.object(images, "_fetch_once", side_effect=results) as fetch,
    ):
        assert fetch_public_image("https://good.example/a.png") == png_bytes()
    assert fetch.call_args.args[2] == "/b.png"


def test_fetch_refuses_huge_pixel_count() -> None:
    big = png_bytes((6000, 6000))
    with (
        patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34")),
        patch.object(images, "_fetch_once", return_value=(200, None, big)),
        pytest.raises(RenderError, match="pixel limit"),
    ):
        fetch_public_image("https://good.example/a.png")


def test_fetch_once_caps_the_body_and_reports_status() -> None:
    class Response:
        def __init__(self, status, body=b"", headers=None):
            self.status, self._body, self._headers = status, body, headers or {}

        def getheader(self, name):
            return self._headers.get(name)

        def read1(self, size):
            chunk, self._body = self._body[:size], self._body[size:]
            return chunk

    def connection(response):
        conn = MagicMock()
        conn.getresponse.return_value = response
        return conn

    def run(response, limit=100):
        with patch.object(images, "_PinnedHTTPSConnection", return_value=connection(response)):
            return images._fetch_once("x.example", 443, "/a", ["93.184.216.34"], images.time.monotonic() + 5, limit)

    assert run(Response(200, b"abc")) == (200, None, b"abc")
    assert run(Response(404))[0] == 404
    assert run(Response(302, headers={"Location": "/z"})) == (302, "/z", b"")
    with pytest.raises(RenderError, match="exceeds"):
        run(Response(200, b"x" * 500))
    with pytest.raises(RenderError, match="bytes, over"):
        run(Response(200, b"x", {"Content-Length": "500"}))


@pytest.mark.parametrize(
    "url",
    [
        "/etc/passwd",
        "relative.png",
        "file:///etc/passwd",
        "http://localhost/a.png",
        "http://example.com/a.png",
        "ftp://example.com/a.png",
        "https://u:p@example.com/a.png",
        "data:",
        "data:image/png;base64,!!!notbase64!!!",
        "data:image/png;base64," + base64.b64encode(b"not an image").decode(),
        None,
    ],
)
def test_validate_rejects_urls(url) -> None:
    with pytest.raises(ValueError):
        validate_untrusted_payload([{"type": "dlimg", "url": url}])


def test_validate_accepts_https_and_data_and_walks_containers() -> None:
    validate_untrusted_payload(
        [
            {"type": "dlimg", "url": "https://example.com/a.png"},
            {"type": "group", "elements": [{"type": "dlimg", "url": data_url()}]},
        ]
    )
    with pytest.raises(ValueError):
        validate_untrusted_payload(
            [
                {
                    "type": "group",
                    "elements": [{"type": "stack", "elements": [{"type": "dlimg", "url": "/etc/passwd"}]}],
                }
            ]
        )


def test_validate_limits_extents_and_pixels() -> None:
    with pytest.raises(ValueError, match="canvas"):
        validate_untrusted_payload([{"type": "dlimg", "url": data_url(), "xsize": 100000}])
    with pytest.raises(ValueError, match="pixel limit"):
        validate_untrusted_payload([{"type": "dlimg", "url": data_url((6000, 6000))}])


def test_decode_data_url_reads_base64_and_percent_encoding() -> None:
    assert decode_data_url(data_url()) == png_bytes()
    assert decode_data_url("data:image/png;base64," + base64.b64encode(b"abcd").decode().rstrip("=")) == b"abcd"
    assert decode_data_url("data:text/plain,a%20b") == b"a b"
    with pytest.raises(ValueError, match="invalid data URL"):
        decode_data_url("data:image/png;base64")
    with pytest.raises(ValueError, match="invalid base64"):
        decode_data_url("data:image/png;base64,A")
