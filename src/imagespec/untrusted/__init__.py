"""Safety layer for payloads written by an untrusted party (an LLM, say).

An untrusted payload gets far less than one an administrator wrote: only
reviewed element types, numbers bounded relative to the canvas, capped text,
no local files, remote images only over https from public hosts, and rendering
in a resource-limited child process. Nothing here depends on a host framework.

    from imagespec.untrusted import Sandbox, validate_untrusted_payload

    validate_untrusted_payload(payload, True, (296, 128))      # ValueError
    image = await Sandbox(font_dirs=[...]).render(payload, 296, 128, palette="4")

See `UntrustedPolicy` for the limits a host can change.
"""

from __future__ import annotations

from .core import (
    DEFAULT_FONT,
    Sample,
    encode_png,
    make_font_resolver,
    prepare_elements,
    render_untrusted_job,
    untrusted_context,
)
from .images import (
    check_image_size,
    decode_data_url,
    fetch_public_image,
    is_public_address,
    make_image_fetcher,
    resolve_public_addresses,
    validate_dlimg_url,
)
from .limits import validate_untrusted_payload
from .policy import (
    ALLOWED_TYPES,
    CONTAINERS,
    DEFAULT_CANVAS,
    DEFAULT_PALETTE,
    DEFAULT_POLICY,
    PALETTES,
    UntrustedPolicy,
)
from .sandbox import MAX_OUTPUT_BYTES, RENDER_TIMEOUT_S, Sandbox, SandboxError

__all__ = [
    "ALLOWED_TYPES",
    "CONTAINERS",
    "DEFAULT_CANVAS",
    "DEFAULT_FONT",
    "DEFAULT_PALETTE",
    "DEFAULT_POLICY",
    "MAX_OUTPUT_BYTES",
    "PALETTES",
    "RENDER_TIMEOUT_S",
    "Sample",
    "Sandbox",
    "SandboxError",
    "UntrustedPolicy",
    "check_image_size",
    "decode_data_url",
    "encode_png",
    "fetch_public_image",
    "is_public_address",
    "make_font_resolver",
    "make_image_fetcher",
    "prepare_elements",
    "render_untrusted_job",
    "resolve_public_addresses",
    "untrusted_context",
    "validate_dlimg_url",
    "validate_untrusted_payload",
]
