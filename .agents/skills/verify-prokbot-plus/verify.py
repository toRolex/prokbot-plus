#!/usr/bin/env -S uv run --no-project --python 3.12 --with playwright==1.48.0 python -B
"""Drive a disposable ProkBot Plus web client with the repository's browser flows."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[3]
flows = runpy.run_path(str(ROOT / "web/tests/browser-flows.py"))


def doctor(fixture, version):
    for origin in (fixture.admin, fixture.origin, fixture.control):
        url = urlsplit(origin)
        assert url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
    assert fixture.process.poll() is None
    with urlopen(fixture.admin + "/healthz", timeout=5) as response:
        health = json.load(response)
    with urlopen(fixture.origin + "/web/api/session", timeout=5) as response:
        session = json.load(response)
    assert health["ok"] and health["initialized"], "Host is not initialized"
    assert session["available"] and not session["paired"], "Expected a fresh, enabled web client"
    assert session["rendererVersion"] == fixture.version == version, "Wrong renderer"
    assert not fixture.call("/received")["devices"], "Unexpected existing devices"


def drive(fixture, device, evidence, record):
    def observe(response):
        # A ticket, a pairing code or a cookie must never enter the transcript.
        path = urlsplit(response.url).path
        if path in {"/web/api/pair", "/web/api/logout", "/admin/api/web-client/open",
                    "/admin/api/web-client", "/api/sendPrompt"}:
            record(f"{response.request.method} {path} {response.status}")

    with flows["sync_playwright"]() as playwright:
        options = {name: (engine, opts) for name, engine, opts in flows["devices"](playwright)}
        if device not in options:
            raise ValueError("Choose an exact device name: " + ", ".join(options))
        engine, opts = options[device]
        browser = getattr(playwright, engine).launch()
        record(f"Browser {engine} {browser.version} | {device}")
        run = flows["Run"](fixture, browser, device, opts, evidence)
        try:
            run.page.on("response", observe)
            record("Pairing | open Demo Bot link, reject invalid code, submit fresh code")
            flows["sign_in"](run)
            record("Workspace | check image and notifications, click Send message, reload")
            flows["workspace"](run, phone=opts["viewport"]["width"] < 600)
            sends = fixture.call("/received")["sends"]
            message = f"Hello from {device}"
            assert len(sends) == 1 and message in json.dumps(sends[0]), "Expected exactly one demo prompt"
            record(f"Received one prompt: {message} | reload passed")
            if device == "Windows Chrome":
                record("Account | Settings > Sign Out, reopen renderer")
                flows["sign_out"](run)
                run.shot("signed-out")
                record("Device revoked | admin open, legacy link, disable web client")
                flows["admin_open"](run)
                run.shot("disabled")
                record("Admin open and redirect passed | disabled state visible")
        finally:
            run.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=os.getenv(
        "PROKBOT_WEB_TEST_SOURCE", ROOT / "inputs/Grok_Bot_1.1.0_Setup.exe"))
    parser.add_argument("--device", default="Windows Chrome")
    parser.add_argument("--doctor", action="store_true", help="Stop after the read-only readiness check")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    if not args.source.is_file():
        parser.error("Set PROKBOT_WEB_TEST_SOURCE or pass --source with a local Windows installer")

    source = args.source.resolve()
    os.umask(0o077)
    os.chdir(ROOT)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    base = ROOT / ".cache/verify-prokbot-plus"
    base.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print(f"Evidence: {evidence}", flush=True)

    def record(line):
        print(line, flush=True)
        with (evidence / "steps.txt").open("a", encoding="utf-8") as log:
            print(line, file=log)

    try:
        with tempfile.TemporaryDirectory(prefix="prokbot-check-") as scratch:
            os.environ["TMPDIR"] = os.environ["TEMP"] = os.environ["TMP"] = scratch
            record("Build | local Windows input, no upload")
            build = json.loads(subprocess.check_output([
                "node", "web/patchers/patch.mjs", "--source", str(source), "--output", scratch,
            ]))
            record(f"Renderer {build['rendererVersion']} | ZIP SHA-256 {build['sha256']}")
            record("Launch | fresh Host and web client")
            fixture = flows["Fixture"](Path(build["output"]))
            try:
                doctor(fixture, build["rendererVersion"])
                record(f"READY pid={fixture.process.pid} admin={fixture.admin} web={fixture.origin}")
                if not args.doctor:
                    drive(fixture, args.device, evidence, record)
            finally:
                try:
                    fixture.close()
                except subprocess.TimeoutExpired:
                    fixture.process.kill()
                    fixture.process.wait()
                    raise
                assert fixture.process.returncode == 0, "Fixture did not exit cleanly"
        record("CLEAN | fixture exited and scratch removed")
        record("PASS doctor" if args.doctor else f"PASS {args.device}")
    except BaseException as error:
        record(f"FAIL {type(error).__name__}")
        raise


if __name__ == "__main__":
    main()
