"""Render a payload a language model wrote, in a resource-limited child process.

Static checks (`imagespec.untrusted.limits`) catch what can be predicted; this
is the hard boundary for what cannot. The child (`imagespec.untrusted._worker`)
caps its memory and CPU, the parent caps wall-clock time and output size and
kills it on overrun. A `Sandbox` runs one render at a time, dry runs included.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import weakref
from collections.abc import Iterable, Mapping, Sequence
from io import BytesIO
from typing import Any

from PIL import Image

from ..exceptions import RenderError
from .limits import validate_untrusted_payload
from .policy import DEFAULT_PALETTE, DEFAULT_POLICY, UntrustedPolicy

_LOGGER = logging.getLogger(__name__)

RENDER_TIMEOUT_S = 20.0
"""Default wall-clock limit for one render (the child also has a 15 s CPU limit)."""
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
_MAX_STDERR = 4096
_PASS_ENV = ("PATH", "LANG", "LC_ALL", "TMPDIR", "HOME", "SSL_CERT_FILE", "SSL_CERT_DIR")
LIMITS_ENV = "IMAGESPEC_WORKER_LIMITS"
"""Environment variable carrying the child's resource limits (`_worker.LIMITS_ENV`; not
imported from there, so running the worker with `-m` does not find it already imported)."""
WORKER_COMMAND: tuple[str, ...] = (sys.executable, "-P", "-m", "imagespec.untrusted._worker")
"""How the worker is started (`-P`: the working directory is not put on the import path)."""


class SandboxError(RenderError):
    """An untrusted render was refused, failed, or was stopped (its message says why)."""


def _environment(limits: Mapping[str, int] | None = None) -> dict[str, str]:
    """A small environment: the paths the child imports from, its limits, nothing secret."""
    env = {key: os.environ[key] for key in _PASS_ENV if key in os.environ}
    # Fewer threads and allocator arenas mean less address space for the memory limit to count.
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", MALLOC_ARENA_MAX="2")
    # Dependencies may live in a virtual environment or a custom directory.
    env["PYTHONPATH"] = os.pathsep.join(path for path in sys.path if path)
    # Read by the worker before it reads the job, so the limits cover the payload.
    env[LIMITS_ENV] = json.dumps(dict(limits or {}))
    return env


def _default_cafile() -> str | None:
    try:
        import certifi
    except ImportError:
        return None
    return certifi.where()


async def _read(
    process: asyncio.subprocess.Process, stream: asyncio.StreamReader, cap: int, *, truncate: bool
) -> bytes:
    """Everything the child writes; past `cap` it is an error, or cut off for `truncate`."""
    data = bytearray()
    while chunk := await stream.read(65536):
        if len(data) + len(chunk) > cap:
            if not truncate:
                process.kill()
                raise SandboxError("The render produced too much output.")
            data += chunk[: cap - len(data)]
            continue
        data += chunk
    return bytes(data)


class Sandbox:
    """Renders untrusted payloads in a child process, one at a time.

    Create one per host (it owns the lock that serializes renders on each
    event loop) and reuse it.

    * `policy`: the limits applied by the static check and the worker.
    * `timeout`: wall-clock seconds for one render.
    * `max_output_bytes`: the most PNG data the child may write.
    * `font_dirs`: directories searched for fonts by file name.
    * `cafile`: CA bundle for image downloads in the child; defaults to
      `certifi`'s when it is installed, else the system store.
    * `command`: the worker command line (override in tests).
    * `data_bytes`, `address_space_bytes`, `cpu_seconds`: child resource limits.
    """

    def __init__(
        self,
        *,
        policy: UntrustedPolicy = DEFAULT_POLICY,
        timeout: float = RENDER_TIMEOUT_S,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
        font_dirs: Iterable[str] = (),
        default_font: str | None = None,
        cafile: str | None = None,
        command: Sequence[str] = WORKER_COMMAND,
        data_bytes: int | None = None,
        address_space_bytes: int | None = None,
        cpu_seconds: int | None = None,
    ) -> None:
        self.policy = policy
        self.timeout = timeout
        self.max_output_bytes = max_output_bytes
        self.font_dirs = [str(path) for path in font_dirs]
        self.default_font = default_font
        self.cafile = cafile if cafile is not None else _default_cafile()
        self.command = tuple(command)
        self._limits = {
            key: value
            for key, value in (
                ("data_bytes", data_bytes),
                ("address_space_bytes", address_space_bytes),
                ("cpu_seconds", cpu_seconds),
            )
            if value is not None
        }
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
            weakref.WeakKeyDictionary()
        )

    def _semaphore(self) -> asyncio.Semaphore:
        """The lock for the running loop (an asyncio lock cannot be shared between loops)."""
        loop = asyncio.get_running_loop()
        lock = self._locks.get(loop)
        if lock is None:
            lock = self._locks[loop] = asyncio.Semaphore(1)
        return lock

    async def run_job(self, job: Mapping[str, Any], timeout: float | None = None) -> bytes:
        """Run the worker on a job dict as is (no lock, no static check); PNG bytes or SandboxError."""
        timeout = self.timeout if timeout is None else timeout
        job = {"policy": self.policy.to_dict(), **job}
        try:
            process = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_environment(self._limits),
            )
        except OSError as spawn_error:
            _LOGGER.warning("Could not start the untrusted render worker: %s", spawn_error)
            raise SandboxError("The render worker could not be started.") from spawn_error
        assert process.stdin and process.stdout and process.stderr
        stdin, stdout, stderr = process.stdin, process.stdout, process.stderr

        async def converse() -> tuple[bytes, bytes]:
            stdin.write(json.dumps(job).encode())
            try:
                await stdin.drain()
                stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass  # the child already exited; its status says why
            out, err, _ = await asyncio.gather(
                _read(process, stdout, self.max_output_bytes, truncate=False),
                _read(process, stderr, _MAX_STDERR, truncate=True),
                process.wait(),
            )
            return out, err

        try:
            out, err = await asyncio.wait_for(converse(), timeout)
        except TimeoutError:
            raise SandboxError(f"The render took longer than {timeout:g} seconds.") from None
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

        code = process.returncode
        message = err.decode(errors="replace").strip()
        if code == 0:
            return out
        if code == 2 and message.startswith("ERROR: "):
            raise SandboxError(message[len("ERROR: ") :])
        if code == 3:
            raise SandboxError("The render ran out of memory.")
        if code is not None and code < 0:
            raise SandboxError("The render used too much time or memory and was stopped.")
        _LOGGER.warning("Untrusted render worker exited with %s: %s", code, message)
        raise SandboxError("The render failed.")

    async def render_png(
        self,
        payload: list[dict[str, Any]],
        width: int,
        height: int,
        *,
        palette: Any = DEFAULT_PALETTE,
        rotate: int = 0,
        rotate_mode: str = "canvas",
        background: str = "white",
        dither: bool = False,
        history: Mapping[str, list[dict[str, str]]] | None = None,
        font_dirs: Iterable[str] | None = None,
    ) -> bytes:
        """Render a payload for a `width` x `height` canvas; PNG bytes, or SandboxError.

        `width` and `height` are the unrotated canvas. `palette` is what
        imagespec accepts (a list of colors, or a name such as "4"); see
        `imagespec.untrusted.PALETTES` for the named e-paper tag ones.
        `history` is pre-fetched data for `plot` elements: entity id to rows
        of `{"state": ..., "last_changed": ...}`. A plot of another entity
        fails (the worker has no way to read anything).
        """
        rotated = int(rotate) % 180 != 0
        canvas = (int(height), int(width)) if rotated else (int(width), int(height))
        try:
            # The cheap static checks again (decoding inline images is the worker's job).
            validate_untrusted_payload(payload, False, canvas, self.policy)
        except ValueError as err:
            raise SandboxError(str(err)) from err
        job = {
            "payload": payload,
            "width": int(width),
            "height": int(height),
            "palette": palette if isinstance(palette, str) else list(palette),
            "rotate": int(rotate),
            "rotate_mode": rotate_mode,
            "background": background,
            "dither": dither,
            "font_dirs": self.font_dirs if font_dirs is None else [str(p) for p in font_dirs],
            "history": dict(history or {}),
            "cafile": self.cafile,
        }
        if self.default_font:
            job["default_font"] = self.default_font
        async with self._semaphore():
            return await self.run_job(job)

    async def render(self, payload: list[dict[str, Any]], width: int, height: int, **options: Any) -> Image.Image:
        """Like `render_png`, decoded to an RGB `PIL.Image` (the decoding runs in a thread)."""
        png = await self.render_png(payload, width, height, **options)

        def decode() -> Image.Image:
            with Image.open(BytesIO(png)) as image:
                return image.convert("RGB")

        return await asyncio.to_thread(decode)
