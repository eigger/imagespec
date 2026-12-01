"""Rendering of an untrusted payload, shared by the worker process and in-process callers.

`render_untrusted_job` is what the child process runs. It needs neither a
host framework nor the sandbox, so a host may also call it directly (for
example in tests, or to compare the pixels of a sandboxed render).
"""

from __future__ import annotations

import base64
import os
import ssl
from collections.abc import Callable, Iterable, Mapping, Sequence
from io import BytesIO
from typing import Any

from PIL import Image

from ..context import RenderContext
from ..core import render
from ..dispatch import render_element
from ..state import RenderState
from .images import make_image_fetcher
from .policy import DEFAULT_PALETTE, DEFAULT_POLICY, UntrustedPolicy

DEFAULT_FONT = "NotoSansKR-Regular.ttf"


def encode_png(image: Image.Image) -> bytes:
    """PNG-encode a rendered image."""
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def make_font_resolver(font_dirs: Iterable[str]) -> Callable[[str], str | None]:
    """Fonts by file name from these directories, in order (never a path from a payload)."""
    dirs = list(font_dirs)

    def font_resolver(name: str) -> str | None:
        base_name = os.path.basename(name)
        for directory in dirs:
            path = os.path.join(directory, base_name)
            if os.path.exists(path):
                return path
        return None

    return font_resolver


def prepare_elements(payload: Sequence[dict], context: RenderContext) -> list[dict]:
    """Lower free-angle groups to portable images in the render worker.

    Only quarter turns of a group are drawn natively. Rasterizing just the
    groups with a free angle keeps alpha/layer order.
    """
    prepared = []
    for element in payload:
        item = dict(element)
        if "elements" in item:
            item["elements"] = prepare_elements(item["elements"], context)
        angle = float(item.get("rotate", 0) or 0)
        if item.get("type") == "group" and angle % 90:
            width, height = round(item["width"]), round(item["height"])
            state = RenderState(Image.new("RGBA", (width, height)), width, height, context)
            render_element(state, {**item, "x": 0, "y": 0, "rotate": 0})
            tile = state.img.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
            item = {
                "type": "dlimg",
                "x": item.get("x", 0),
                "y": item.get("y", 0),
                "xsize": tile.width,
                "ysize": tile.height,
                "url": "data:image/png;base64," + base64.b64encode(encode_png(tile)).decode(),
                "dither": item.get("dither", False),
            }
        prepared.append(item)
    return prepared


class Sample(dict):
    """One history sample, readable as a dict and as a State (attribute access)."""

    @property
    def state(self) -> str:
        return self["state"]

    @property
    def last_changed(self) -> str:
        return self["last_changed"]


def untrusted_context(
    *,
    font_dirs: Iterable[str] = (),
    palette: Any = DEFAULT_PALETTE,
    history: Mapping[str, list[dict[str, str]]] | None = None,
    default_font: str = DEFAULT_FONT,
    policy: UntrustedPolicy = DEFAULT_POLICY,
    ssl_context: ssl.SSLContext | None = None,
) -> RenderContext:
    """A context for a payload a language model wrote.

    No local images, a small download cap, only public https hosts, and
    history only from what the host fetched beforehand (`history` maps an
    entity id to rows of `{"state": ..., "last_changed": ...}`).
    """
    recorded = history or {}

    def history_provider(entity_ids: Sequence[str], start: Any, end: Any) -> dict[str, Any]:
        return {entity: [Sample(row) for row in recorded[entity]] for entity in entity_ids if entity in recorded}

    return RenderContext(
        font_resolver=make_font_resolver(font_dirs),
        history_provider=history_provider,
        default_font=default_font,
        palette=palette,
        allow_local_images=False,
        max_image_bytes=policy.max_image_bytes,
        image_fetcher=make_image_fetcher(policy, ssl_context),
    )


def render_untrusted_job(job: Mapping[str, Any]) -> bytes:
    """Render a job (see `imagespec.untrusted.sandbox`) to PNG bytes; RenderError on refusal."""
    policy = UntrustedPolicy.from_dict(job.get("policy") or {})
    cafile = job.get("cafile")
    context = untrusted_context(
        font_dirs=job.get("font_dirs") or (),
        palette=job.get("palette") or DEFAULT_PALETTE,
        history=job.get("history") or {},
        default_font=job.get("default_font") or DEFAULT_FONT,
        policy=policy,
        ssl_context=ssl.create_default_context(cafile=cafile) if cafile else None,
    )
    payload = prepare_elements(job["payload"], context)
    image = render(
        payload=payload,
        width=int(job["width"]),
        height=int(job["height"]),
        rotate=int(job.get("rotate", 0)),
        rotate_mode=job.get("rotate_mode", "canvas"),
        background=job.get("background", "white"),
        dither=bool(job.get("dither", False)),
        context=context,
    )
    return encode_png(image)
