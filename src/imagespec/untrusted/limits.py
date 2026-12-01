"""Structural limits for payloads a language model wrote.

A single element can ask for far more memory or time than its payload size
suggests (a huge font, a billion-star rating, a dash of 0.000001 px). Rather
than chase individual numbers, an untrusted payload may use only element types
listed here, every number is bounded relative to the tag's canvas, text is
capped, and the few options that are loop counts get their own limits. Numbers
are read as imagespec reads them, so numeric strings count.
"""

from __future__ import annotations

import math
from typing import Any

from ..registry import get_spec
from ..spec import walk_fields
from ..utils import to_number
from .images import validate_dlimg_url
from .policy import ALLOWED_TYPES, DEFAULT_CANVAS, DEFAULT_POLICY, UntrustedPolicy

__all__ = ["ALLOWED_TYPES", "validate_untrusted_payload"]

_COORDS = frozenset(
    {
        "x",
        "y",
        "x_start",
        "y_start",
        "x_end",
        "y_end",
        "offset_y",
        "start_y",
        "x_offset",
        "y_offset",
        "y_padding",
    }
)
_FONTS = frozenset({"size", "min_size", "font_size", "legend_size", "swatch_size"})
# Gaps, padding and margins (the `layout` hints of a container's children too).
_SPACING = frozenset(
    {
        "gap",
        "padding",
        "padding_x",
        "padding_y",
        "padding_left",
        "padding_top",
        "padding_right",
        "padding_bottom",
        "margin",
        "margin_x",
        "margin_y",
        "margin_left",
        "margin_top",
        "margin_right",
        "margin_bottom",
    }
)
# Numbers every element may carry in `layout` (imagespec's LAYOUT_FIELDS).
_LAYOUT_NUMBERS = frozenset({"grow", "basis"} | _SPACING)
_ANGLES = frozenset({"start_angle", "end_angle", "rotate", "rotation"})
# Numbers that are data, not sizes.
_DATA = frozenset(
    {
        "min",
        "max",
        "low",
        "high",
        "progress",
        "level",
        "rating",
        "min_value",
        "max_value",
        "low_threshold",
        "value",
        "values",
        "data",
    }
)
# Text-bearing elements: (key holding the text, wraps its text itself).
_TEXT = {
    "text": ("value", False),
    "text_box": ("value", False),
    "multiline": ("value", False),
    "new_multiline": ("value", True),
    "text_fit": ("value", True),
}


def _number(value: Any) -> float | None:
    """A value as imagespec reads it (numeric strings count), or None if it is not a number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = to_number(value)
        except ValueError:
            # imagespec 1.2 refuses nan/inf here; 1.1 may not. Read them, so they are refused here.
            try:
                value = float(value.strip())
            except ValueError:
                return None
    if isinstance(value, int | float):
        return float(value)
    return None


class _Check:
    """The limits for one payload, and what it has used so far."""

    def __init__(self, canvas: tuple[int, int], decode: bool, policy: UntrustedPolicy) -> None:
        self.policy = policy
        self.width, self.height = canvas
        self.side = max(canvas)
        self.decode = decode
        self.font_cap = min(self.policy.max_font, 2 * self.side)
        self.nodes = 0
        self.elements = 0
        self.text_total = 0
        self.container_area = 0.0
        self.plot_entities: set[str] = set()
        self.numeric: frozenset[str] = frozenset()
        """Names the current element declares as numbers: only those strings count as numbers."""

    # ── numbers ──────────────────────────────────────────────────────────

    def number(self, key: str, value: float) -> None:
        if not math.isfinite(value):
            raise ValueError(f"{key} must be a finite number")
        if key in _DATA:
            return
        if key in _COORDS:
            low, high = -self.side, 2 * self.side
            if not low <= value <= high:
                raise ValueError(f"{key}={value:g} is far outside the {self.width}x{self.height} canvas")
        elif key in _FONTS:
            if not 0 <= value <= self.font_cap:
                raise ValueError(f"{key}={value:g} is over the {self.font_cap} px font size limit")
        elif key in _SPACING:
            if abs(value) > self.side:
                raise ValueError(f"{key}={value:g} is over the {self.side} px limit")
        elif key in ("xsize", "ysize"):
            if abs(value) > self.side:
                raise ValueError(f"{key}={value:g} is over the {self.side} px canvas size")
        elif key in _ANGLES:
            if abs(value) > 3600:
                raise ValueError(f"{key}={value:g} is not a sensible angle")
        elif key == "duration":
            if abs(value) > self.policy.max_plot_seconds:
                raise ValueError(f"duration={value:g} is over the {self.policy.max_plot_seconds} second limit")
        elif key == "dpi":
            if not 0 < value <= self.policy.max_dpi:
                raise ValueError(f"dpi must be between 1 and {self.policy.max_dpi}")
        elif key == "max_lines":
            if not 0 <= value <= self.policy.max_lines:
                raise ValueError(f"max_lines is over {self.policy.max_lines}")
        elif key == "grid":
            if value < 2:
                raise ValueError("grid must be at least 2")
        elif key == "tick_every":
            if value < 0.01:
                raise ValueError("tick_every must be at least 0.01")
        elif abs(value) > 2 * self.side:
            raise ValueError(f"{key}={value:g} is over twice the {self.width}x{self.height} canvas")

    def text(self, key: str, value: str) -> None:
        if key == "url":
            return
        if len(value) > self.policy.max_string:
            raise ValueError(f"a text of {len(value)} characters is over the {self.policy.max_string} limit")
        self.text_total += len(value)
        if self.text_total > self.policy.max_text_total:
            raise ValueError(f"the payload has more than {self.policy.max_text_total} characters of text")
        if key == "dash":
            self.dash([part for part in value.split(",") if part.strip()])

    def basis(self, value: str) -> None:
        """`layout.basis` as a number of px, or a percentage of the container."""
        raw = value.strip()
        percent = raw.endswith("%")
        number = _number(raw[:-1] if percent else raw)
        if number is None or not math.isfinite(number):
            raise ValueError("layout basis must be a number or a percentage like '50%'")
        if percent and not 0 <= number <= 100:
            raise ValueError("a layout basis percentage must be from 0 to 100")
        if not percent and abs(number) > 2 * self.side:
            raise ValueError(f"layout basis={number:g} is over twice the canvas")

    def dash(self, parts: list[Any]) -> None:
        if len(parts) > self.policy.max_dash_items:
            raise ValueError(f"dash has more than {self.policy.max_dash_items} items")
        for part in parts:
            number = _number(part)
            if number is None or not 1 <= number <= 2 * self.side:
                raise ValueError("every dash length must be a number from 1 to twice the canvas size")

    # ── generic values ───────────────────────────────────────────────────

    def scan(self, value: Any, key: str, depth: int) -> None:
        """Bound a value of any kind that is not itself an element."""
        if depth > self.policy.max_depth:
            raise ValueError("payload is nested too deeply")
        self.nodes += 1
        if self.nodes > self.policy.max_nodes:
            raise ValueError(f"payload has more than {self.policy.max_nodes} values")
        if isinstance(value, str):
            if key == "basis":
                self.basis(value)
            self.text(key, value)
            number = _number(value) if key in self.numeric else None
            if number is not None:
                self.number(key, number)
        elif isinstance(value, bool):
            return
        elif isinstance(value, int | float):
            self.number(key, float(value))
        elif isinstance(value, list):
            if key == "dash":
                self.dash(value)
            for item in value:
                self.scan(item, key, depth + 1)
        elif isinstance(value, dict):
            for sub_key, item in value.items():
                self.scan(item, str(sub_key), depth + 1)

    # ── elements ─────────────────────────────────────────────────────────

    def elements_of(self, items: Any, depth: int) -> None:
        if depth > self.policy.max_depth:
            raise ValueError("payload is nested too deeply")
        if not isinstance(items, list):
            raise ValueError("elements must be a list")
        for item in items:
            self.element(item, depth)

    def element(self, node: Any, depth: int) -> None:
        if not isinstance(node, dict):
            raise ValueError("every element must be an object")
        self.nodes += 1
        self.elements += 1
        if self.elements > self.policy.max_elements:
            raise ValueError(f"payload has more than {self.policy.max_elements} elements")
        kind = node.get("type")
        if not isinstance(kind, str) or kind not in self.policy.allowed_types:
            raise ValueError(
                f"element type {kind!r} is not allowed; use one of: " + ", ".join(sorted(self.policy.allowed_types))
            )
        if "class" in node:
            raise ValueError("`class` is not allowed; use `layout` for a child's grow, basis and margins")
        if kind == "dlimg":
            validate_dlimg_url(node.get("url"), decode=self.decode, policy=self.policy)
        spec = get_spec(kind)
        if spec is None:
            raise ValueError(f"element type {kind!r} is not allowed (imagespec has no such element)")
        self.numeric = frozenset(
            field.name
            for _path, field in walk_fields(spec.fields)
            if field.kind in ("number", "integer") or (field.kind == "array" and field.items == "number")
        )
        for key, value in node.items():
            if key == "elements" and kind in self.policy.containers:
                continue
            self.scan(value, str(key), depth + 1)
        if kind in self.policy.containers:
            self.container(node, kind)
            self.elements_of(node.get("elements", []), depth + 1)
        self.specific(kind, node, spec)

    def get(self, node: dict, spec: Any, name: str) -> float:
        """A number of an element, or the spec's default."""
        number = _number(node.get(name))
        if number is not None:
            return number
        field = spec.field(name) if spec is not None else None
        default = _number(field.default) if field is not None else None
        return default if default is not None else 0.0

    def container(self, node: dict, kind: str) -> None:
        """Count the area a container (and what it hugs) covers against the budget."""
        children = [c for c in node.get("elements", []) if isinstance(c, dict)]

        def num(source: dict, *names: str) -> float:
            for name in names:
                if (number := _number(source.get(name))) is not None and math.isfinite(number):
                    return abs(number)
            return 0.0

        horizontal = kind == "row" or str(node.get("direction", "")).lower() in (
            "row",
            "horizontal",
        )
        flow = kind != "group"
        sizes = []
        for child in children:
            layout: dict = child["layout"] if isinstance(child.get("layout"), dict) else {}
            width = num(child, "width", "xsize") + num(layout, "margin_left", "margin_x", "margin") * 2
            height = (num(child, "height", "ysize") or 1.5 * num(child, "size")) + num(
                layout, "margin_top", "margin_y", "margin"
            ) * 2
            sizes.append((width, height))
        gaps = num(node, "gap") * max(len(children) - 1, 0) if flow else 0.0
        if flow and horizontal:
            hug_w, hug_h = sum(w for w, _ in sizes) + gaps, max((h for _, h in sizes), default=0.0)
        elif flow:
            hug_w, hug_h = max((w for w, _ in sizes), default=0.0), sum(h for _, h in sizes) + gaps
        else:
            hug_w, hug_h = (
                max((w for w, _ in sizes), default=0.0),
                max((h for _, h in sizes), default=0.0),
            )
        hug_w += num(node, "padding_left", "padding_x", "padding") + num(node, "padding_right", "padding_x", "padding")
        hug_h += num(node, "padding_top", "padding_y", "padding") + num(node, "padding_bottom", "padding_y", "padding")
        declared_w = _number(node.get("width"))
        declared_h = _number(node.get("height"))
        width = hug_w if declared_w is None else declared_w
        height = hug_h if declared_h is None else declared_h
        if width > 4 * self.side or height > 4 * self.side:
            raise ValueError("a container (group, stack, row, column) would be far larger than the canvas")
        self.container_area += width * height
        if self.container_area > self.policy.container_area_factor * self.width * self.height:
            raise ValueError("the containers (group, stack, row, column) cover too much area")

    def specific(self, kind: str, node: dict, spec: Any) -> None:
        limit = 4 * self.side
        if kind == "plot":
            for series in node.get("data") or []:
                if isinstance(series, dict):
                    self.plot_entities.add(str(series.get("entity", "")))
            if len(self.plot_entities) > self.policy.max_plot_entities:
                raise ValueError(f"plots may read at most {self.policy.max_plot_entities} entities")
        elif kind == "star_rating":
            if self.get(node, spec, "max") > self.policy.max_stars:
                raise ValueError(f"star_rating max is over {self.policy.max_stars}")
        elif kind == "rectangle_pattern":
            if max(self.get(node, spec, "x_repeat"), 0) * max(self.get(node, spec, "y_repeat"), 0) > (
                self.policy.max_pattern_cells
            ):
                raise ValueError(f"rectangle_pattern repeats over {self.policy.max_pattern_cells} cells")
        elif kind == "qrcode":
            modules = min(177, math.ceil(math.sqrt(28 * len(str(node.get("data", ""))) + 400)))
            side = (modules + 2 * max(self.get(node, spec, "border"), 0)) * self.get(node, spec, "boxsize")
            if side > limit:
                raise ValueError("the qrcode would be much larger than the canvas")
        elif kind == "datamatrix":
            modules = min(144, math.ceil(math.sqrt(16 * len(str(node.get("data", ""))) + 100)) + 2)
            if modules * self.get(node, spec, "boxsize") > limit:
                raise ValueError("the datamatrix would be much larger than the canvas")
        elif kind == "barcode":
            dpi = self.get(node, spec, "dpi") or 300
            modules = 11 * len(str(node.get("data", ""))) + 35
            width_mm = modules * self.get(node, spec, "module_width") + 2 * self.get(node, spec, "quiet_zone")
            height_mm = (
                self.get(node, spec, "module_height")
                + self.get(node, spec, "text_distance")
                + self.get(node, spec, "font_size")
            )
            if max(width_mm, height_mm) * dpi / 25.4 > limit:
                raise ValueError("the barcode would be much larger than the canvas")
        if kind in _TEXT:
            self.text_extent(kind, node, spec)

    def text_extent(self, kind: str, node: dict, spec: Any) -> None:
        """Text that cannot fit anywhere near the canvas would only cost memory and time."""
        key, wraps = _TEXT[kind]
        value = node.get(key)
        if not isinstance(value, str | int | float) or isinstance(value, bool):
            return
        text = str(value)
        size = self.get(node, spec, "size")
        spacing = self.get(node, spec, "line_spacing" if kind == "text_fit" else "spacing")
        if abs(spacing) > 2 * size:
            raise ValueError("line spacing is over twice the font size")
        if kind == "text_fit":
            # It shrinks into its box, trying each size from `size` down to `min_size`.
            tries = max(size - self.get(node, spec, "min_size") + 1, 1)
            if tries * len(text) > self.policy.max_text_work:
                raise ValueError("text_fit would try too many sizes for this much text")
        limit = _number(node.get("max_width" if kind == "text" else "width"))
        wraps = wraps or limit is not None
        factor = 2 * self.policy.text_area_factor if wraps else self.policy.text_area_factor
        if len(text) * size * size > factor * self.width * self.height:
            raise ValueError("the text is far too large for the canvas")
        if kind == "text_fit":
            return
        lines = text.split("\n")
        width = max(len(line) for line in lines) * size
        count = len(lines)
        if wraps and limit is not None and limit > 0:
            count = sum(max(1, math.ceil(len(line) * size / limit)) for line in lines)
            width = min(width, limit)
        height = count * (1.5 * size + spacing)
        if width > 4 * self.side or height > 4 * self.side:
            raise ValueError("the text would be far larger than the canvas")
        rotation = _number(node.get("rotation"))
        if rotation and rotation % 90 and (width + height) ** 2 / 2 > 4 * self.width * self.height:
            raise ValueError("the rotated text would need far more memory than the canvas")


def validate_untrusted_payload(
    payload: Any,
    decode: bool = True,
    canvas: tuple[int, int] | None = None,
    policy: UntrustedPolicy = DEFAULT_POLICY,
) -> None:
    """Check a payload a language model wrote (ValueError).

    Only element types the `policy` allows, numbers bounded relative to
    `canvas` (the working canvas, width x height), capped text, limited loop
    counts and plot history, and every `dlimg` URL. With `decode` an inline
    image is decoded far enough to check its size, which takes time: call it
    off the event loop.
    """
    check = _Check(canvas or DEFAULT_CANVAS, decode, policy)
    check.elements_of(payload, 0)
