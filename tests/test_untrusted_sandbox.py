"""Rendering an untrusted payload in a resource-limited child process."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import resource
import sys
import textwrap
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image, ImageChops

from imagespec.untrusted import (
    DEFAULT_POLICY,
    PALETTES,
    Sandbox,
    SandboxError,
    _worker,
    render_untrusted_job,
)
from imagespec.untrusted import sandbox as sandbox_module

PAYLOAD = [
    {"type": "rectangle", "x_start": 2, "y_start": 2, "x_end": 60, "y_end": 30, "fill": "red"},
    {"type": "text", "x": 4, "y": 36, "value": "Milk 1.99", "size": 16, "color": "black"},
    {"type": "line", "x_start": 0, "x_end": 100, "y_start": 50, "dash": [4, 2], "fill": "yellow"},
]
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_DATA is only enforced on Linux")


def job(payload=None, **extra):
    return {
        "payload": PAYLOAD if payload is None else payload,
        "width": 128,
        "height": 64,
        "palette": PALETTES["BWRY"],
        "rotate": 0,
        "background": "white",
        "font_dirs": [],
        "history": {},
        "cafile": None,
        **extra,
    }


def fake_sandbox(tmp_path, body: str, **options) -> Sandbox:
    path = tmp_path / "worker.py"
    path.write_text(textwrap.dedent(body))
    return Sandbox(command=[sys.executable, str(path)], **options)


def in_process(payload, **extra):
    with Image.open(io.BytesIO(render_untrusted_job(job(payload, **extra)))) as image:
        return image.convert("RGB")


def test_worker_renders_what_the_process_renders() -> None:
    sandbox = Sandbox()
    for rotate in (0, 90):
        image = asyncio.run(
            sandbox.render(PAYLOAD, 128, 64, palette=PALETTES["BWRY"], rotate=rotate, background="white")
        )
        expected = in_process(PAYLOAD, rotate=rotate)
        assert image.size == expected.size == (128, 64)
        assert ImageChops.difference(image, expected).getbbox() is None


def test_one_bit_variable_canvas() -> None:
    payload = [{"type": "text", "x": 2, "y": 2, "value": "Hi", "size": 20, "color": "black"}]
    image = asyncio.run(Sandbox().render(payload, 96, 40, palette="bw"))
    assert image.size == (96, 40)
    assert {px for _, px in image.getcolors()} <= {(0, 0, 0), (255, 255, 255)}


def test_worker_refuses_what_the_validator_would_not_let_through() -> None:
    sandbox = Sandbox()
    # Past the static checks (a plain https URL), the worker's own fetcher refuses a private host.
    element = {"type": "dlimg", "x": 0, "y": 0, "xsize": 8, "ysize": 8, "url": "https://127.0.0.1/a.png"}
    with pytest.raises(SandboxError, match="not a public address"):
        asyncio.run(sandbox.render([element], 128, 64))
    # And without the worker's validator, a local file is still refused by the renderer.
    local = {**element, "url": "/etc/hosts"}
    with pytest.raises(SandboxError, match="local file paths are disabled"):
        asyncio.run(sandbox.run_job(job([local], validate=False)))
    with pytest.raises(SandboxError, match="not allowed"):
        asyncio.run(sandbox.render([{"type": "shell"}], 128, 64))


def test_worker_validates_again() -> None:
    bomb = [{"type": "text", "x": 0, "y": 0, "value": "W" * 5000, "size": 4000}]
    with pytest.raises(SandboxError, match="characters"):
        asyncio.run(Sandbox().run_job(job(bomb)))


def test_policy_reaches_the_worker() -> None:
    from dataclasses import replace

    sandbox = Sandbox(policy=replace(DEFAULT_POLICY, max_string=3))
    with pytest.raises(SandboxError, match="over the 3 limit"):
        asyncio.run(sandbox.run_job(job([{"type": "text", "x": 0, "y": 0, "value": "abcdef"}])))


@linux_only
def test_memory_bomb_is_stopped_in_the_child() -> None:
    # Past the static validator on purpose: this is what the limit is for.
    bomb = [
        {
            "type": "text",
            "x": 0,
            "y": 0,
            "value": ("W" * 20 + "\n") * 95,
            "size": 200,
            "spacing": 1200,
            "rotation": 45,
        }
    ]
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with pytest.raises(SandboxError, match=r"memory|stopped|failed"):
        asyncio.run(Sandbox().run_job(job(bomb, validate=False)))
    grown_mb = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1024
    assert grown_mb < 200


def test_slow_render_times_out_and_is_killed(tmp_path) -> None:
    pid_file = tmp_path / "pid"
    sandbox = fake_sandbox(
        tmp_path,
        f"""
        import os, sys, time
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(60)
        """,
    )

    async def go() -> float:
        started = asyncio.get_running_loop().time()
        with pytest.raises(SandboxError, match=r"longer than 0\.5 seconds"):
            await sandbox.run_job(job(), timeout=0.5)
        return asyncio.get_running_loop().time() - started

    assert asyncio.run(go()) < 5
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("import sys; sys.stderr.write('ERROR: nope\\n'); sys.exit(2)", "nope"),
        ("import sys; sys.exit(3)", "out of memory"),
        ("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", "stopped"),
        ("import sys; sys.stdout.buffer.write(b'x' * (17 * 1024 * 1024))", "too much output"),
        ("import sys; sys.exit(9)", "failed"),
    ],
)
def test_worker_failures_have_clear_messages(tmp_path, body, message) -> None:
    with pytest.raises(SandboxError, match=message):
        asyncio.run(fake_sandbox(tmp_path, body).run_job(job()))


def test_output_cap_is_configurable(tmp_path) -> None:
    sandbox = fake_sandbox(tmp_path, "import sys; sys.stdout.buffer.write(b'x' * 2000)", max_output_bytes=1000)
    with pytest.raises(SandboxError, match="too much output"):
        asyncio.run(sandbox.run_job(job()))


def test_renders_run_one_at_a_time() -> None:
    sandbox = Sandbox()
    running = peak = 0

    async def fake_run(job, timeout=None):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.05)
        running -= 1
        buffer = io.BytesIO()
        Image.new("RGB", (128, 64), "white").save(buffer, "PNG")
        return buffer.getvalue()

    sandbox.run_job = fake_run  # type: ignore[method-assign]

    async def go():
        return await asyncio.gather(*(sandbox.render(PAYLOAD, 128, 64) for _ in range(4)))

    assert len(asyncio.run(go())) == 4
    assert peak == 1


def test_prefetched_history_is_drawn_for_plots() -> None:
    now = datetime.now(UTC)
    history = {
        "sensor.a": [
            {"state": "10", "last_changed": (now - timedelta(hours=3)).isoformat()},
            {"state": "12", "last_changed": (now - timedelta(hours=2)).isoformat()},
            {"state": "20", "last_changed": (now - timedelta(hours=1)).isoformat()},
            {"state": "15", "last_changed": (now - timedelta(minutes=5)).isoformat()},
        ]
    }
    plot = {
        "type": "plot",
        "data": [{"entity": "sensor.a", "color": "red"}],
        "x_start": 0,
        "y_start": 0,
        "x_end": 127,
        "y_end": 63,
        "duration": 4 * 3600,
    }
    group = {"type": "group", "x": 0, "y": 0, "width": 128, "height": 64, "elements": [plot]}
    image = asyncio.run(Sandbox().render([group], 128, 64, history=history))
    assert ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()


def test_plot_without_prefetched_history_is_an_error() -> None:
    plot = {"type": "plot", "data": [{"entity": "sensor.secret"}], "x_end": 127, "y_end": 63}
    with pytest.raises(SandboxError, match="no recorded data"):
        asyncio.run(Sandbox().run_job(job([plot])))


@linux_only
def test_the_largest_allowed_payload_renders_within_the_limits() -> None:
    side = int(DEFAULT_POLICY.max_image_pixels**0.5) - 1
    buffer = io.BytesIO()
    Image.new("RGB", (side, side), "red").save(buffer, "PNG")
    assert buffer.tell() < 5 * 1024 * 1024
    url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
    element = {"type": "dlimg", "x": 0, "y": 0, "xsize": 1600, "ysize": 1200, "url": url, "mode": "fit"}
    sandbox = Sandbox()
    image = asyncio.run(sandbox.render([element], 1600, 1200))
    assert image.size == (1600, 1200)
    # A free-angle group is lowered to an image of its own in the worker, the heaviest path.
    group = {"type": "group", "x": 0, "y": 0, "width": 1600, "height": 1200, "rotate": 45, "elements": [element]}
    assert asyncio.run(sandbox.render([group], 1600, 1200)).size == (1600, 1200)


def test_limits_reach_the_child_through_its_environment(tmp_path) -> None:
    # The fake worker never reads stdin: the limits must not depend on the job.
    sandbox = fake_sandbox(
        tmp_path,
        """
        import json, sys
        from imagespec.untrusted import _worker
        sys.stdout.write(json.dumps(_worker._configured_limits()))
        """,
        data_bytes=123456789,
        cpu_seconds=7,
    )
    data, address_space, cpu = json.loads(asyncio.run(sandbox.run_job(job())))
    assert (data, cpu) == (123456789, 7)
    assert address_space == _worker.ADDRESS_SPACE_BYTES
    assert sandbox_module.LIMITS_ENV == _worker.LIMITS_ENV


def test_worker_applies_its_limits_before_reading_the_job(monkeypatch) -> None:
    order: list[str] = []
    monkeypatch.setenv(_worker.LIMITS_ENV, json.dumps({"cpu_seconds": 5}))
    monkeypatch.setattr(_worker, "_limit_resources", lambda *limits: order.append(f"limits {limits[2]}"))

    class Stdin:
        class buffer:  # noqa: N801 - mimics sys.stdin.buffer
            @staticmethod
            def read() -> bytes:
                order.append("read")
                return b"not json"

    monkeypatch.setattr(sys, "stdin", Stdin)
    assert _worker.main() == 2
    assert order == ["limits 5", "read"]


def test_child_environment_carries_no_secrets(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SUPERVISOR_TOKEN", "secret")
    sandbox = fake_sandbox(tmp_path, "import json, os, sys; sys.stdout.write(json.dumps(dict(os.environ)))")
    env = json.loads(asyncio.run(sandbox.run_job(job())))
    assert "SUPERVISOR_TOKEN" not in env
    assert "SUPERVISOR_TOKEN" not in sandbox_module._environment()
    assert {"PYTHONPATH", _worker.LIMITS_ENV} <= set(env)


def test_working_directory_does_not_shadow_modules(tmp_path, monkeypatch) -> None:
    # `-P`: a json.py (or types.py) in the working directory must not be imported by the worker.
    (tmp_path / "json.py").write_text("raise SystemExit(42)\n")
    monkeypatch.chdir(tmp_path)
    image = asyncio.run(Sandbox().render(PAYLOAD, 128, 64))
    assert image.size == (128, 64)


def test_cancelled_render_kills_the_child(tmp_path) -> None:
    pid_file = tmp_path / "pid"
    sandbox = fake_sandbox(
        tmp_path,
        f"""
        import os, time
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(60)
        """,
    )

    async def go() -> None:
        task = asyncio.create_task(sandbox.run_job(job()))
        while not pid_file.exists() or not pid_file.read_text():
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_worker_that_cannot_start_is_a_sandbox_error(tmp_path) -> None:
    sandbox = Sandbox(command=[str(tmp_path / "missing")])
    with pytest.raises(SandboxError, match="could not be started"):
        asyncio.run(sandbox.run_job(job()))


def test_one_sandbox_serves_several_event_loops() -> None:
    sandbox = Sandbox()

    async def fake_run(job, timeout=None):
        await asyncio.sleep(0.01)
        buffer = io.BytesIO()
        Image.new("RGB", (128, 64), "white").save(buffer, "PNG")
        return buffer.getvalue()

    sandbox.run_job = fake_run  # type: ignore[method-assign]

    async def go():
        return await asyncio.gather(*(sandbox.render(PAYLOAD, 128, 64) for _ in range(3)))

    for _ in range(2):  # contention binds an asyncio lock to its loop
        assert len(asyncio.run(go())) == 3
