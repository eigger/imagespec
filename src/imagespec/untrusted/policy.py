"""The limits that decide what an untrusted payload may do.

`UntrustedPolicy` collects every number and the element-type allowlist the
untrusted layer enforces. `DEFAULT_POLICY` holds the values tuned for e-paper
tags (small, fixed canvases); a label printer or any other host can derive its
own with `dataclasses.replace(DEFAULT_POLICY, ...)`.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

# Element types that were reviewed and can be bounded. Anything else is refused.
ALLOWED_TYPES: frozenset[str] = frozenset(
    {
        "text",
        "text_fit",
        "text_box",
        "multiline",
        "new_multiline",
        "rich_text",
        "table",
        "icon",
        "line",
        "rectangle",
        "rectangle_pattern",
        "circle",
        "ellipse",
        "arc",
        "polygon",
        "gauge",
        "progress_bar",
        "sparkline",
        "pie",
        "diagram",
        "qrcode",
        "barcode",
        "datamatrix",
        "battery",
        "star_rating",
        "legend",
        "plot",
        "dlimg",
        "group",
        "stack",
        "row",
        "column",
    }
)
CONTAINERS: frozenset[str] = frozenset({"group", "stack", "row", "column"})

DEFAULT_CANVAS = (1000, 1000)
"""The canvas assumed when the caller does not give one."""

PALETTES: dict[str, list[str]] = {
    "BW": ["black", "white"],
    "BWR": ["black", "white", "red"],
    "BWRY": ["black", "white", "red", "yellow"],
}
"""Named palettes of e-paper tags; any list of colors works as a palette."""
DEFAULT_PALETTE: tuple[str, ...] = tuple(PALETTES["BWRY"])


@dataclass(frozen=True)
class UntrustedPolicy:
    """Limits for payloads an untrusted party (an LLM, say) wrote.

    The defaults are the values used for e-paper tags. Fields:

    * `allowed_types`, `containers`: element types an untrusted payload may use,
      and which of them hold `elements`.
    * `max_*`, `*_factor`: structural limits (see `imagespec.untrusted.limits`).
      Most numbers are bounded relative to the canvas the validator is given.
    * `max_image_bytes`, `max_image_pixels`: largest `dlimg` image, downloaded
      or inline. `fetch_timeout_s`, `max_redirects`, `user_agent`: downloads.
    """

    allowed_types: frozenset[str] = ALLOWED_TYPES
    containers: frozenset[str] = CONTAINERS

    max_elements: int = 200
    max_nodes: int = 5000
    max_depth: int = 8
    max_string: int = 2000
    max_text_total: int = 20000
    max_font: int = 2048
    max_plot_seconds: int = 86400
    max_plot_entities: int = 4
    max_dpi: int = 600
    max_stars: int = 50
    max_pattern_cells: int = 10000
    max_dash_items: int = 50
    max_lines: int = 200
    max_text_work: int = 100_000
    container_area_factor: int = 8
    text_area_factor: int = 32

    max_image_bytes: int = 5 * 1024 * 1024
    max_image_pixels: int = 12_000_000
    fetch_timeout_s: float = 15.0
    max_redirects: int = 3
    user_agent: str = "imagespec-untrusted"

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serializable form (sets become sorted lists), for the worker job."""
        data: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            data[item.name] = sorted(value) if isinstance(value, frozenset) else value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UntrustedPolicy:
        """The inverse of `to_dict`; unknown keys are ignored, missing ones use the defaults."""
        known = {item.name for item in fields(cls)}
        values: dict[str, Any] = {}
        for key, value in data.items():
            if key not in known:
                continue
            values[key] = frozenset(value) if key in ("allowed_types", "containers") else value
        return cls(**values)


DEFAULT_POLICY = UntrustedPolicy()
