"""Render one untrusted payload and exit (run as `python -m imagespec.untrusted._worker`).

An LLM-written payload can still ask for more memory or time than anyone
predicted, so it is drawn here, in a child process that caps its own memory
and CPU time before anything is rendered or read. The parent
(`imagespec.untrusted.sandbox`) also enforces a wall-clock timeout and kills
this process when it is over.

The resource limits come from the `IMAGESPEC_WORKER_LIMITS` environment
variable (a JSON object with `data_bytes`, `address_space_bytes`,
`cpu_seconds`; missing keys use the defaults below) so they are in place
before the job, and with it the untrusted payload, is read.

Protocol: a JSON job on stdin; PNG bytes on stdout and exit 0, or exit 2 with
`ERROR: <reason>` on stderr for a refusal, exit 3 when memory ran out.
The memory cap is not enforced on every platform (macOS ignores RLIMIT_AS); the
parent's timeout and RLIMIT_CPU still apply there.
"""

import contextlib
import os
import sys

DATA_BYTES = 1024 * 1024 * 1024
ADDRESS_SPACE_BYTES = 1536 * 1024 * 1024
CPU_SECONDS = 15
LIMITS_ENV = "IMAGESPEC_WORKER_LIMITS"


def _limit_resources(
    data_bytes: int = DATA_BYTES,
    address_space_bytes: int = ADDRESS_SPACE_BYTES,
    cpu_seconds: int = CPU_SECONDS,
) -> None:
    try:
        import resource
    except ImportError:  # not a POSIX platform: the parent's timeout is all there is
        return
    # On Linux the data segment (heap and private mappings) is the number that tracks real
    # memory; the address space also counts shared libraries and thread stacks. Elsewhere a
    # best-effort address-space cap (macOS ignores it).
    memory = (
        ("RLIMIT_DATA", data_bytes, data_bytes)
        if sys.platform.startswith("linux")
        else ("RLIMIT_AS", address_space_bytes, address_space_bytes)
    )
    for name, soft, hard in (memory, ("RLIMIT_CPU", cpu_seconds, cpu_seconds + 1)):
        with contextlib.suppress(AttributeError, ValueError, OSError):  # not supported here
            resource.setrlimit(getattr(resource, name), (soft, hard))


def _configured_limits() -> tuple[int, int, int]:
    """The limits the parent asked for (the defaults when it named none)."""
    import json

    try:
        limits = json.loads(os.environ.get(LIMITS_ENV) or "{}")
        return (
            int(limits.get("data_bytes", DATA_BYTES)),
            int(limits.get("address_space_bytes", ADDRESS_SPACE_BYTES)),
            int(limits.get("cpu_seconds", CPU_SECONDS)),
        )
    except (ValueError, TypeError, AttributeError):
        return DATA_BYTES, ADDRESS_SPACE_BYTES, CPU_SECONDS


def main() -> int:
    # Running as `-m imagespec.untrusted._worker` has already imported imagespec and
    # Pillow (the package comes first), but nothing from the job: the limits are in
    # place before the payload is read. Memory and CPU used by the imports count
    # towards them anyway (RLIMIT_AS/DATA cap the total, RLIMIT_CPU is cumulative).
    _limit_resources(*_configured_limits())
    import json

    try:
        job = json.loads(sys.stdin.buffer.read())
        from imagespec import RenderError
        from imagespec.untrusted import core
        from imagespec.untrusted import limits as payload_limits
        from imagespec.untrusted.policy import UntrustedPolicy

        policy = UntrustedPolicy.from_dict(job.get("policy") or {})
        canvas = (int(job["width"]), int(job["height"]))
        if int(job.get("rotate", 0)) % 180:
            canvas = canvas[::-1]
        try:
            if job.get("validate", True):  # the parent always asks; tests of the limits do not
                payload_limits.validate_untrusted_payload(job["payload"], True, canvas, policy)
            png = core.render_untrusted_job(job)
        except (RenderError, ValueError) as err:
            # imagespec reports an element's MemoryError as a RenderError.
            if isinstance(err.__cause__ or err.__context__, MemoryError) or "MemoryError" in str(err):
                sys.stderr.write("ERROR: the render ran out of memory\n")
                return 3
            sys.stderr.write(f"ERROR: {err}\n")
            return 2
    except MemoryError:
        sys.stderr.write("ERROR: the render ran out of memory\n")
        return 3
    except Exception as err:
        sys.stderr.write(f"ERROR: {type(err).__name__}: {err}\n")
        return 2
    sys.stdout.buffer.write(png)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
