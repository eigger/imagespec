# Changelog

All notable changes to imagespec. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Starting with 1.0.0,
the project follows [Semantic Versioning](https://semver.org/): the public
Python API and payload contract stay backward compatible within a major
version. The 1.0.0 release includes the behavior changes accumulated since the
last beta release; they are listed under **Changed**.

`schema_version` in `schema/elements.json` is bumped whenever the payload
contract (keys, kinds, required-ness, `null` semantics) changes shape.

## [Unreleased]

## [1.3.0] — 2026-12-01

### Added

- `imagespec.untrusted`: a Home-Assistant-free safety layer for payloads written
  by an untrusted party such as an LLM, moved out of the hass-ble-esl
  integration so e-paper and label-printer hosts can share it. It has
  `validate_untrusted_payload` (element allowlist, canvas-relative number,
  text and loop limits), `fetch_public_image` / `validate_dlimg_url` (https and
  `data:` only, public hosts only, DNS-rebinding safe, redirect re-checks,
  size and pixel caps), and `Sandbox`, which renders in a memory/CPU-limited
  child process with a wall-clock timeout and an output cap. `decode_data_url`
  returns the bytes of a `data:` URL the way the renderer reads them.
- `UntrustedPolicy` / `DEFAULT_POLICY`: the allowed element types, limits and
  image caps as parameters; the defaults match the e-paper tag values.

## [1.2.1] — 2026-11-21

### Fixed

- Reject non-finite numeric strings and unsupported container rotations. Clip
  containers at negative offsets, keep positive subpixel outlines visible, and
  omit hidden children from stack layout.
- Resolve custom default fonts through the host resolver, redact font download
  URLs in warnings, and protect render caches against concurrent updates.
- Clip plots to the requested time window and plot area, preserve one-pixel
  progress fills, and support transparent barcode backgrounds.
- Preserve exact palette colors in ordered dithering, respect nested dither
  overrides, and prevent transparent pixels from diffusing quantization error.

## [1.2.0] — 2026-11-13

### Fixed

- `caching_resolver` enforces `max_bytes` while streaming (the body is never held in
  memory past the cap) and remembers a failed download for `failure_ttl` seconds
  (default 300, `0` disables): a network error, an HTTP error, a non-font or an
  oversized response now logs a warning and falls back to the bundled font instead of
  raising or re-downloading on every render.
- `scripts/inject_element_previews.py` is idempotent: re-running it no longer adds
  duplicate preview images to `docs/elements.md`.
- `plot`: a non-positive or non-finite `yaxis.tick_every` raised nothing and looped
  forever; it is now a `RenderError`, and the tick count is capped at one per pixel
  row. Fractional `tick_every` values no longer drop the top tick (ticks are placed
  by multiplication rather than accumulated addition, so a tick may move 1px).
- `plot`: empty history, a dict first sample, numeric `state` (including exponent-form floats such as `1e-05`), timezone-naive
  timestamps, `duration <= 0` and a data item without `entity` give clear errors or
  are accepted instead of leaking `IndexError`/`AttributeError`/`TypeError`.
- `validate()` no longer raises on overflowing `class` tokens (`gap-1e308`) or very
  deep nesting; the latter is reported as an issue.
- `caching_resolver`: tolerates the Windows `os.replace` race between concurrent
  downloads, expands `~` in `cache_dir`, and no longer caches responses that are
  not a loadable font or exceed `max_bytes` (default 50 MB) - it logs a warning and
  returns `None` so the bundled font is used.
- `google_fonts_resolver` raises `ValueError` for an unknown family.
- `pie`/`diagram`/`progress_bar`/`dlimg`: malformed `values`, missing `bars.color`,
  zero `ysize` and tiny `show_percentage` bars raise a descriptive `RenderError`.
  A trailing `;` in `pie`/`diagram` values is tolerated, and `text_fit` clamps
  `min_size` below 1 to 1.

### Changed

- `render()` argument errors (size, `rotate`, `rotate_mode`, `dither`) raise the new
  `RenderArgumentError`, a `RenderError` that is also a `ValueError`. `dither` is
  checked before drawing; whole-number float sizes such as `200.0` are accepted.
- A font that cannot be resolved logs a one-time warning before falling back to the
  default font.
- `RenderArgumentError` also subclasses `TypeError`, so callers that caught the
  `TypeError` formerly raised for a non-integer size or a bad `dither` type keep working.
- `dlimg` matches `http://`/`https://` case-insensitively (an `HTTP://` URL used to be
  treated as a local path and rejected). `plot` treats timezone-naive provider
  timestamps as UTC.
- Errors wrapped with the element index include the exception type when the message
  alone is bare (`KeyError: 'color'`); `dlimg` decode failures name the source
  and the byte count. `dlimg` fetch and size-limit errors no longer include credentials,
  the query string or the underlying exception text (only `ExcName (HTTP status)`).

### CI

- Added least-privilege `permissions`, a test run before
  publishing, and `tests/golden`, `schema` and example assets in the sdist.

## [1.1.1] — 2026-11-02

### Fixed

- A `rectangle` with `y_start == y_end` no longer leaks stray outline pixels on
  the row below it (a Pillow quirk). Zero-width and zero-height rectangles now
  render as a single line, also for `rectangle_pattern` tiles and for sub-pixel
  differences that round to the same row. A zero-height rectangle is always one
  pixel thick now; use `line` with `width` for a thicker divider.

### Added

- English and Korean common payload user guides and an offline minimal YAML
  example, covering host action boundaries, validation, device output settings
  and available assets. No renderer API, payload schema, dependency, version or
  release-policy changes.

## [1.1.0] — 2026-10-14

### Added

- **Element rotation**: elements without a type-specific `rotate` field can turn
  clockwise in 90-degree increments with `rotate: 0`, `90`, `180`, or `270`.
- **Schema contract**: `schema_version` 4 adds the common element `rotate` field.

## [1.0.1] — 2026-10-05

### Fixed

- **`dlimg` photo orientation**: apply EXIF orientation metadata so phone
  photos render upright by default; explicit `rotate` is applied afterward.

## [1.0.0] — 2026-10-03

First stable release. `imagespec` is used by the `hass-ble-esl` and
`hass-niimbot` integrations; the public renderer API, payload contract, and
schema are now declared stable for the 1.x series.

### Added

- **Stack layout** ([#30], [#38], [#39], [#42]): `stack`/`row`/`column` can
  stretch size-aware children, draw styled cards with background/outline/radius,
  grow nested cards into free space, and assign children a pixel or percentage
  `layout.basis`.
- **Validation and diagnostics** ([#26], [#27], [#28]): render errors include
  element paths; `validate()` and strict rendering report unknown colours; key
  and element type errors include suggestions.
- **Font caching** ([#29]): the per-context font cache is bounded with LRU
  eviction to keep long-running hosts from accumulating every font size used.
- **Text layout** ([#40], [#41]): multiline text supports default anchors, and
  long text in columns wraps to the available width instead of being clipped.
- **Schema contract**: `schema_version` 3 includes the payload fields and
  layout options added since 0.5.0.

### Changed

- **Layout measurements** ([#31], [#36]): stack offsets, padding, margins, and
  gaps round to the nearest pixel instead of truncating fractional values.
- **Text fitting and placement** ([#24], [#32], [#34], [#40]): rotated text
  respects anchors and background padding; multiline text keeps consistent
  placement; `new_multiline` fitting accounts for drawn glyph bounds.
- **Column text** ([#41]): long paragraphs wrap to the column width; explicit
  line breaks and lines that already fit are preserved.
- **Dithering** ([#25], [#43]): palette-aligned images skip unnecessary error
  diffusion, and per-element dither choices remain intact through global
  dithering and image rotation.
- **Stack sizing** ([#39], [#42]): `grow` fills a nested card's free main-axis
  space, and `layout.basis` sets its starting slot size.

### Fixed

- **Validation and rendering edge cases** ([#37], [#43], [#45]): non-finite
  layout values, invalid dash lengths, overlapping dither overrides, and
  rotated protection masks are handled without crashing or changing unrelated
  pixels.
- **Text and stack bounds** ([#43], [#45]): long, wrapped, anchored, and rotated
  text is measured without clipping, excessive square temporary layers, or
  results that vary with the canvas size.
- **Resolver concurrency** ([#43]): simultaneous cold font-cache lookups no
  longer race while writing the same temporary file.
- **Minimum dependency compatibility** ([#44]): tests support the oldest
  declared Pillow API while keeping current Pillow deprecation checks enabled.

### Compatibility

- Python 3.13 or newer is required.
- The schema version is 3. Consumers of the 0.5 payload schema should refresh
  `schema/elements.json` and validate payloads against the new contract.

## [0.5.0] — 2026-09-21

The payload becomes a checkable contract: every element declares its keys once,
and the JSON Schema, the reference, the template-string coercion and a runtime
validator are all derived from those declarations. Rendering output is
unchanged for valid payloads (all golden images pass byte-for-byte).

### Added

- **Element specs** ([#19]): `@element(..., fields=[num("x", required=True), ...])`
  declares each handler's keys, kinds, defaults and docs next to the code that
  reads them. `imagespec.get_spec(name)` / `imagespec.specs()` expose them.
- **`schema/elements.json`** (JSON Schema draft 2020-12, `schema_version: 2`)
  and **`docs/reference.md`** are generated from the specs by
  `scripts/export_schema.py`; CI fails if either drifts ([#19]). The schema has
  one `$def` per element with `additionalProperties: false`, so typos are
  rejected; `$defs/element` requires `x`/`y` while `$defs/stack_child` does not.
- **`imagespec.validate(payload) -> list[Issue]`** ([#20]): the same checks at
  runtime without a JSON Schema library — unknown types, undeclared keys,
  missing required keys, wrong kinds, enum and `dither` violations — with a
  path per issue (`[0].elements[2].fill: unknown key for 'circle'`). It applies
  the renderer's tolerance (template strings, `null`), so a payload that
  validates renders without a contract error.
- **`render(..., strict=True)`** ([#20]) runs `validate()` first and raises
  `RenderError` listing every issue. Default stays lenient.
- **Conditional requirements** ([#21]): `Field.required_when` — e.g.
  `new_multiline.width` is required when `fit_width` / `fit: width|true` — is
  emitted as JSON Schema `if/then`, enforced by `validate()` and shown in the
  reference.
- **Guard tests** ([#19], [#20], [#21]) parse each handler's AST: every key a
  handler reads must be declared; declared `required` ⇔ `require([...])`;
  declared defaults ⇔ `.get(key, literal)`; an optional key is never read as
  `element["key"]` without a guard. Every optional key of every preview payload
  set to `null` must validate and render.
- **Template-string coercion** ([#12]): numeric and boolean keys given as the
  strings Home Assistant templates produce (`"42"`, `"10.0"`, `"False"`) are
  converted once in dispatch, per element and per nested option dict, driven by
  the declared kinds ([#19]). Errors name the key and element
  (`'x_start' must be a number, got 'oops'`).
- **`dither`** accepts `1`/`0` and template strings (`"0"`, `"False"`) per
  element, in the schema and at runtime ([#19] review).
- **Golden-image tests** ([#13]): every element preview, every dither method and
  14 targeted scenes are compared pixel-exact; `pytest --update-golden`
  rewrites them after an intentional rendering change.
- **numpy-assisted dithering** ([#16]): optional; ordered screens ~5× and error
  diffusion up to ~2× faster, bit-identical to the pure-Python path (tested).
- **`dlimg` hardening** ([#16]): `RenderContext(max_image_bytes=...)` caps
  streamed downloads (20 MB default); `image_cache_ttl=<seconds>` reuses an
  unchanged image across renders (off by default); `image_fetcher` lets the
  host supply the download.
- **`py.typed`** shipped; `src/` is type-checked with mypy in CI ([#18]).
- `docs/integrating.md` — host integration guide ([#17]).

### Changed

- **Python ≥ 3.13** required ([#14]).
- **`null` on an optional key is the same as omitting it** ([#20] review):
  it is dropped before dispatch, so `y: null`, `size: null`, `bars: null` or a
  stack child's `x: null` no longer reach a handler as `None`. Exceptions keep
  their meaning: colour keys (`null` = no fill/outline), `dither`
  (`null` = no override), `visible` (`null` hides) and keys whose description
  says what `null` does (`ylegend`/`yaxis`/`yaxis.grid: null` disable).
- **`dither: null` per element** ([#20]) inherits the render-wide setting
  (same as omitting the key). Before, it flat-quantized that element in
  isolation — visible only when the render-wide `dither` is on.
- **`line`**: `y_end` defaults to `y_start` as documented ([#19] review);
  before, giving `y_start` without `y_end` raised `KeyError`.
- **`visible`** as a string ([#11]): `"False"`/`"off"`/`"no"`/`"0"`/`""`
  (case-insensitive) hide the element; before, any non-empty string showed it.
- **`plot` `low: 0` / `high: 0`** are honoured ([#11]); before, an explicit
  zero bound was dropped. `low`/`high` still only widen the range.
- **`progress_bar`** ([#11]): `progress` is clamped to 0–100 (the fill no
  longer paints past the outline); an unknown `direction` raises `RenderError`
  instead of drawing an empty bar.
- **`text` with `max_width`** ([#15]): a first word wider than `max_width` no
  longer leaves a blank first line.
- **Fractional coordinates** ([#11], [#12]): `x: 5.5` / `width: 10.4` render on
  every element; before, `text` (rotated), `group`, `dlimg`, `qrcode`,
  `barcode`, `datamatrix`, `rectangle_pattern` and `text_fit` raised on
  int-only PIL calls.
- **`new_multiline.fit`** is `"width"` | `"height"` | `true` in the schema and
  `validate()` ([#21]); the handler already ignored other values.
- **`sparkline.values`** as a string must be a `,`/`;`-separated list of
  numbers ([#21]); `validate()` reports `"oops"` instead of the handler dying
  in `float()`.
- The hand-written element table in the README is replaced by the generated
  `docs/reference.md` ([#19]).

### Fixed

- `plot` with `data: []` raised `TypeError`; now
  `RenderError("plot: 'data' must list at least one entity")` ([#18]).
- `multiline` without `offset_y` raised a bare `KeyError`; now a descriptive
  `RenderError` ([#11]).

### Removed

- The global `NUMERIC_KEYS` / `BOOL_KEYS` / `NUMERIC_LIST_KEYS` allow-lists from
  [#12] — superseded by the per-element specs ([#19]).
- `docs/migration.md` — replaced by `docs/integrating.md` ([#17]).

## [0.4.1] — 2026-09-19

- `datamatrix`: drop deprecated `getdata()`/`putdata()` recolour loop ([#10]).
- Pillow floor raised to 10.4; lowest-pinned-dependencies CI job ([#9]).

## [0.4.0] and earlier

Multi-algorithm palette dithering ([#6]), element schema export with CI sync
guards, rendered element previews, and the initial port of the rendering core.
See the git history.

[0.5.0]: https://github.com/eigger/imagespec/compare/v0.4.1...v0.5.0
[1.0.0]: https://github.com/eigger/imagespec/compare/v0.5.0...v1.0.0
[0.4.1]: https://github.com/eigger/imagespec/compare/v0.4.0...v0.4.1
[#6]: https://github.com/eigger/imagespec/pull/6
[#9]: https://github.com/eigger/imagespec/pull/9
[#10]: https://github.com/eigger/imagespec/pull/10
[#11]: https://github.com/eigger/imagespec/pull/11
[#12]: https://github.com/eigger/imagespec/pull/12
[#13]: https://github.com/eigger/imagespec/pull/13
[#14]: https://github.com/eigger/imagespec/pull/14
[#15]: https://github.com/eigger/imagespec/pull/15
[#16]: https://github.com/eigger/imagespec/pull/16
[#17]: https://github.com/eigger/imagespec/pull/17
[#18]: https://github.com/eigger/imagespec/pull/18
[#19]: https://github.com/eigger/imagespec/pull/19
[#20]: https://github.com/eigger/imagespec/pull/20
[#21]: https://github.com/eigger/imagespec/pull/21
[#24]: https://github.com/eigger/imagespec/pull/24
[#25]: https://github.com/eigger/imagespec/pull/25
[#26]: https://github.com/eigger/imagespec/pull/26
[#27]: https://github.com/eigger/imagespec/pull/27
[#28]: https://github.com/eigger/imagespec/pull/28
[#29]: https://github.com/eigger/imagespec/pull/29
[#30]: https://github.com/eigger/imagespec/pull/30
[#31]: https://github.com/eigger/imagespec/pull/31
[#32]: https://github.com/eigger/imagespec/pull/32
[#34]: https://github.com/eigger/imagespec/pull/34
[#36]: https://github.com/eigger/imagespec/pull/36
[#37]: https://github.com/eigger/imagespec/pull/37
[#38]: https://github.com/eigger/imagespec/pull/38
[#39]: https://github.com/eigger/imagespec/pull/39
[#40]: https://github.com/eigger/imagespec/pull/40
[#41]: https://github.com/eigger/imagespec/pull/41
[#42]: https://github.com/eigger/imagespec/pull/42
[#43]: https://github.com/eigger/imagespec/pull/43
[#44]: https://github.com/eigger/imagespec/pull/44
[#45]: https://github.com/eigger/imagespec/pull/45
