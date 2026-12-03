"""Opt-in integration check. Starts a temporary local gateway and opens three public pages."""
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch

import executors
from executors import PLACES, execute, web_result


def unused_port(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def test_environment(root, port):
    # Only take the executable search path from the operator. Do not inherit
    # live endpoints, provider keys, OpenClaw settings, channels or plugin dirs.
    state = root / "state"
    state.mkdir(mode=0o700)
    config = state / "openclaw.json"
    config.write_text(json.dumps({
        "gateway": {
            "port": port, "mode": "local", "bind": "loopback",
            "auth": {"mode": "token", "token": "${OPENCLAW_GATEWAY_TOKEN}"},
            "nodes": {"browser": {"mode": "off"}}, "controlUi": {"enabled": False},
        },
        "browser": {"enabled": True, "headless": True, "defaultProfile": "openclaw",
                    "profiles": {"openclaw": {"cdpPort": port + 100, "driver": "openclaw"}}},
        "plugins": {"allow": ["browser"]}, "cron": {"enabled": False},
        "agents": {"defaults": {"workspace": str(root / "workspace")}},
    }), encoding="utf-8")
    path = os.environ["PATH"]
    # The local OpenClaw installation may have cached its supported Node runtime.
    runtime = sorted((Path.home() / ".openclaw/tools/cli-node/tools").glob("node-v*/bin/node"))
    if runtime:
        path = str(runtime[-1].parent) + os.pathsep + path
    return {"PATH": path, "TMPDIR": str(root), "OPENCLAW_HOME": str(root),
            "OPENCLAW_STATE_DIR": str(state), "OPENCLAW_CONFIG_PATH": str(config),
            "OPENCLAW_GATEWAY_TOKEN": secrets.token_hex(32), "OPENCLAW_GATEWAY_PORT": str(port),
            "POBI_OPENCLAW_PORT": str(port), "OPENCLAW_SKIP_CHANNELS": "1",
            "OPENCLAW_SKIP_CRON": "1", "LANG": "en_US.UTF-8"}


def check_edited_tab(browser, *, on_article):
    """Leave an unsaved edit in the disposable browser at a known stage."""
    run = executors._run
    target = None
    url = PLACES["서울역"].url if on_article else "about:blank"

    def put_draft():
        edit = """() => {
          if (location.href !== %s) return false;
          const draft = document.createElement('textarea');
          draft.id = 'pobi-qa-draft';
          draft.value = 'local example';
          document.body.append(draft);
          draft.focus();
          draft.blur();
          return true;
        }""" % json.dumps(url)
        response = json.loads(run([*browser, "evaluate", "--target-id", target, "--fn", edit]))
        if response.get("targetId") != target or response.get("result") is not True:
            raise RuntimeError("Could not prepare the test draft")

    def intervene(argv):
        nonlocal target
        if (on_article and target and argv[:-1] == [*browser, "evaluate", "--target-id", target, "--fn"]
                and "document.querySelector('h1')" in argv[-1]):
            put_draft()
        raw = run(argv)
        if argv == [*browser, "open", "about:blank"]:
            target = json.loads(raw)["targetId"]
            if not on_article:
                put_draft()
        return raw

    with patch.object(executors, "_run", intervene):
        outcome = execute({"kind": "web_place", "place": "서울역"})
    expected = web_result(PLACES["서울역"]) if on_article else executors.WEB_TAB_CHANGED
    if outcome != expected or target is None:
        raise RuntimeError("Unexpected task outcome with a draft in the lookup tab")
    preserved = (f"() => location.href === {json.dumps(url)} && "
                 "document.getElementById('pobi-qa-draft')?.value === 'local example'")
    response = json.loads(run([*browser, "evaluate", "--target-id", target, "--fn", preserved]))
    if response.get("targetId") != target or response.get("result") is not True:
        raise RuntimeError("The test draft did not survive")
    print("Local draft preserved:", "article" if on_article else "blank tab", outcome[0], flush=True)


def main():
    if not shutil.which("openclaw"):
        raise SystemExit("OpenClaw CLI is required")
    candidates = random.sample(range(28000, 39000), 100)
    port = next(p for p in candidates if all(unused_port(p + n) for n in (0, 1, 2, 3, 4, 100, 101)))
    with tempfile.TemporaryDirectory(prefix="pobi-web-check-") as path:
        env = test_environment(Path(path), port)
        silent = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        gateway = subprocess.Popen(["openclaw", "gateway", "run", "--bind", "loopback", "--port", str(port)],
                                   env=env, start_new_session=True, **silent)
        browser = ["openclaw", "browser", "--browser-profile", "openclaw", "--port", str(port), "--json"]
        try:
            deadline = time.monotonic() + 60
            while gateway.poll() is None and time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        if subprocess.run([*browser, "status"], env=env, timeout=10, **silent).returncode == 0:
                            break
                except (OSError, subprocess.TimeoutExpired):
                    pass
                time.sleep(0.25)
            else:
                raise SystemExit("Temporary local gateway did not start")
            with patch.dict(os.environ, env, clear=True):
                for name, place in PLACES.items():
                    outcome = execute({"kind": "web_place", "place": name})
                    print(name, outcome[0], outcome[1] or outcome[2], flush=True)
                    if outcome != web_result(place):
                        raise SystemExit(1)
                check_edited_tab(browser, on_article=False)
                check_edited_tab(browser, on_article=True)
        finally:
            # Stop only the browser tied to this disposable gateway and its own child processes.
            if gateway.poll() is None:
                try:
                    subprocess.run([*browser, "stop"], env=env, timeout=15, **silent)
                except subprocess.TimeoutExpired:
                    pass
                os.killpg(gateway.pid, signal.SIGTERM)
                try:
                    gateway.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    os.killpg(gateway.pid, signal.SIGKILL)
                    gateway.wait()


if __name__ == "__main__":
    main()
