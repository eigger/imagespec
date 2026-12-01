"""Image loading limits for payloads written by a language model.

A payload from an LLM can be steered by text the agent read somewhere
(prompt injection), so its `dlimg` elements get far less than a payload an
administrator wrote: no local files, and remote images only over https from
hosts whose addresses are all public. The fetcher resolves the host itself,
connects to the address it checked (so a DNS answer that changes in between
does nothing), follows a few redirects and re-checks every hop.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import http.client
import io
import ipaddress
import socket
import ssl
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from PIL import Image

from ..exceptions import RenderError
from .policy import DEFAULT_POLICY, UntrustedPolicy

MAX_UNTRUSTED_IMAGE_BYTES = DEFAULT_POLICY.max_image_bytes
"""Largest image an untrusted payload may load by default (downloaded or inline)."""
MAX_UNTRUSTED_IMAGE_PIXELS = DEFAULT_POLICY.max_image_pixels
"""Largest decoded size (width x height) an untrusted payload may load by default."""
FETCH_TIMEOUT_S = DEFAULT_POLICY.fetch_timeout_s
"""Default deadline for one download, redirects included."""
MAX_REDIRECTS = DEFAULT_POLICY.max_redirects

_CHUNK = 64 * 1024

# NAT64 well-known prefix (RFC 6052): the last 32 bits are an IPv4 address.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def is_public_address(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether an address is on the public internet.

    Rejects private, loopback, link-local, shared (CGNAT), multicast, reserved
    and unspecified addresses, and IPv6 forms that carry an IPv4 address
    (IPv4-mapped, 6to4, Teredo, NAT64) unless that address is public too.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded: list[ipaddress.IPv4Address] = []
        if ip.ipv4_mapped is not None:
            embedded.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            embedded.append(ip.sixtofour)
        if ip.teredo is not None:
            embedded.extend(ip.teredo)
        if ip in _NAT64:
            embedded.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if any(not is_public_address(v4) for v4 in embedded):
            return False
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_reserved
        and not ip.is_unspecified
        and not getattr(ip, "is_site_local", False)
    )


def resolve_public_addresses(host: str, port: int, timeout: float = FETCH_TIMEOUT_S) -> list[str]:
    """The addresses of `host`, all of which must be public (blocking DNS, bounded by `timeout`)."""
    result: list[Any] = []

    def lookup() -> None:
        try:
            result.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except (OSError, UnicodeError, ValueError) as err:
            result.append(err)

    thread = threading.Thread(target=lookup, daemon=True, name="imagespec image DNS")
    thread.start()
    thread.join(max(timeout, 0))
    if not result:
        raise RenderError(f"image host {host!r} did not resolve in time (timed out)")
    if isinstance(result[0], Exception):
        raise RenderError(f"image host {host!r} cannot be resolved: {result[0]}") from result[0]
    addresses = list(dict.fromkeys(info[4][0] for info in result[0]))
    if not addresses:
        raise RenderError(f"image host {host!r} has no address")
    for address in addresses:
        if not is_public_address(address.split("%", 1)[0]):
            raise RenderError(f"image host {host!r} is not a public address; refused")
    return addresses


def _split(url: str) -> tuple[str, int, str]:
    """(host, port, request target) of an https URL, or RenderError."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port or 443
    except ValueError as err:
        raise RenderError(f"invalid image URL: {err}") from err
    if parts.scheme.lower() != "https":
        raise RenderError("only https image URLs are allowed")
    if not parts.hostname:
        raise RenderError("image URL has no host")
    if parts.username is not None or parts.password is not None:
        raise RenderError("image URLs with credentials are not allowed")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return parts.hostname, port, target


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to an address that was already checked, verifying the host's certificate."""

    def __init__(
        self, host: str, port: int, address: str, timeout: float, context: ssl.SSLContext | None = None
    ) -> None:
        super().__init__(host, port, timeout=timeout)
        self._address = address
        self._tls = context or ssl.create_default_context()

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        try:
            # Handshake after the TLS socket is attached to the connection, so the
            # deadline watchdog (which shuts `self.sock` down) can end a slow one.
            wrapped = self._tls.wrap_socket(sock, server_hostname=self.host, do_handshake_on_connect=False)
        except BaseException:
            sock.close()
            raise
        self.sock = wrapped
        wrapped.do_handshake()


def _read_body(response: Any, deadline: float, max_bytes: int) -> bytes:
    """Read a response body up to a byte cap; the watchdog in _fetch_once ends a slow one."""
    body = bytearray()
    while chunk := response.read1(_CHUNK):
        body += chunk
        if len(body) > max_bytes:
            raise RenderError(f"image exceeds the {max_bytes} byte limit")
        if time.monotonic() > deadline:
            raise RenderError("image download timed out")
    return bytes(body)


def _fetch_once(
    host: str,
    port: int,
    target: str,
    addresses: list[str],
    deadline: float,
    max_bytes: int,
    *,
    context: ssl.SSLContext | None = None,
    user_agent: str = DEFAULT_POLICY.user_agent,
) -> tuple[int, str | None, bytes]:
    """One GET without following redirects: (status, Location, body).

    A timer shuts the socket down at the deadline, so a server that answers a
    byte at a time (a socket timeout applies to each read, not to the whole
    download) cannot hold the thread: connecting, headers and body are all
    covered.
    """
    last_error: Exception | None = None
    for address in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RenderError("image download timed out")
        connection = _PinnedHTTPSConnection(host, port, address, remaining, context)
        expired = threading.Event()

        def cut(connection: Any = connection, expired: threading.Event = expired) -> None:
            expired.set()
            sock = connection.sock
            if sock is not None:
                with contextlib.suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

        watchdog = threading.Timer(remaining, cut)
        watchdog.daemon = True
        watchdog.start()
        try:
            connection.request("GET", target, headers={"User-Agent": user_agent, "Accept": "image/*"})
            response = connection.getresponse()
            if 300 <= response.status < 400:
                return response.status, response.getheader("Location"), b""
            if response.status != 200:
                return response.status, None, b""
            declared = response.getheader("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise RenderError(f"image is {declared} bytes, over the {max_bytes} byte limit")
            body = _read_body(response, deadline, max_bytes)
            if expired.is_set():
                raise RenderError("image download timed out")
            if declared and declared.isdigit() and len(body) != int(declared):
                raise RenderError("image download was cut short")
            return 200, None, body
        except (OSError, http.client.HTTPException) as err:
            if expired.is_set() or time.monotonic() >= deadline:
                raise RenderError("image download timed out") from err
            last_error = err
        finally:
            watchdog.cancel()
            connection.close()
    raise RenderError(f"image download from {host!r} failed: {last_error}")


def fetch_public_image(
    url: str, *, policy: UntrustedPolicy = DEFAULT_POLICY, ssl_context: ssl.SSLContext | None = None
) -> bytes:
    """Download an image from a public https host (blocking; for imagespec's image_fetcher).

    `ssl_context` verifies the server certificate; it defaults to
    `ssl.create_default_context()`.
    """
    deadline = time.monotonic() + policy.fetch_timeout_s
    for _hop in range(policy.max_redirects + 1):
        host, port, target = _split(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RenderError("image download timed out")
        addresses = resolve_public_addresses(host, port, remaining)
        if time.monotonic() >= deadline:
            raise RenderError("image download timed out")
        status, location, body = _fetch_once(
            host,
            port,
            target,
            addresses,
            deadline,
            policy.max_image_bytes,
            context=ssl_context,
            user_agent=policy.user_agent,
        )
        if 300 <= status < 400:
            if not location:
                raise RenderError(f"image host answered {status} without a Location")
            url = urllib.parse.urljoin(url, location)
            continue
        if status != 200:
            raise RenderError(f"image host answered HTTP {status}")
        check_image_size(body, policy)
        return body
    raise RenderError("image URL redirected too many times")


def make_image_fetcher(
    policy: UntrustedPolicy = DEFAULT_POLICY, ssl_context: ssl.SSLContext | None = None
) -> Callable[[str], bytes]:
    """`fetch_public_image` with its policy and TLS context bound, for `RenderContext(image_fetcher=...)`."""

    def fetcher(url: str) -> bytes:
        return fetch_public_image(url, policy=policy, ssl_context=ssl_context)

    return fetcher


def check_image_size(data: bytes, policy: UntrustedPolicy = DEFAULT_POLICY) -> None:
    """Refuse an image whose decoded size is huge (reads the header only)."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
    except Exception as err:
        raise RenderError(f"not a readable image: {err}") from err
    if width * height > policy.max_image_pixels:
        raise RenderError(f"image is {width}x{height} pixels, over the {policy.max_image_pixels} pixel limit")


def decode_data_url(url: str) -> bytes:
    """The bytes of a `data:` URL, read as imagespec reads them; ValueError if it is malformed.

    No size check: call `validate_dlimg_url` first for an untrusted URL.
    """
    meta, sep, raw = url[5:].partition(",")
    if not sep:
        raise ValueError("dlimg: invalid data URL")
    if meta.endswith(";base64"):
        try:
            return base64.b64decode(raw + "=" * (-len(raw) % 4))
        except (ValueError, binascii.Error) as err:
            raise ValueError("dlimg: invalid base64 in data URL") from err
    return urllib.parse.unquote_to_bytes(raw)


def validate_dlimg_url(url: Any, *, decode: bool = True, policy: UntrustedPolicy = DEFAULT_POLICY) -> None:
    """Allow `data:` URLs and https URLs only; raises ValueError otherwise.

    With `decode`, an inline image is also decoded far enough to check its
    byte and pixel size.
    """
    if not isinstance(url, str):
        raise ValueError("dlimg: url must be a string")
    lowered = url.strip().lower()
    if lowered.startswith("https://"):
        try:
            _split(url.strip())
        except RenderError as err:
            raise ValueError(f"dlimg: {err}") from err
        return
    if lowered.startswith("data:"):
        # base64 inflates by 4/3; the cap is on the decoded image.
        limit = policy.max_image_bytes
        if len(url) > limit * 4 // 3 + 1024:
            raise ValueError(f"dlimg: inline image is over {limit} bytes")
        if decode:
            data = decode_data_url(url.strip())
            if len(data) > limit:
                raise ValueError(f"dlimg: inline image is over {limit} bytes")
            try:
                check_image_size(data, policy)
            except RenderError as err:
                raise ValueError(f"dlimg: {err}") from err
        return
    raise ValueError("dlimg: url must be an https:// URL or a data: URL (local files and http are not allowed)")
