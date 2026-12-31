"""F77: what the program logs must reach the operator when the server is started the documented way."""
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def serve(tmp_path, *args, also=None):
    """Start the server as in README, make two requests (and what ``also`` does with its address), stop it;
    everything it wrote."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("AXAR_")}, "PYTHONDONTWRITEBYTECODE": "1",
           "AXAR_POS_DEMO_IDENTITY": "1", "AXAR_POS_SEED_DEMO": "1", "AXAR_POS_DATABASE_URL": f"sqlite:///{tmp_path}/pos.db"}
    out = tmp_path / "out.txt"
    with out.open("w") as f:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "axar_pos.main:app", "--port", str(port), *args],
                             cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
        try:
            base = f"http://127.0.0.1:{port}/api/v1"
            for _ in range(300):
                try:
                    httpx.get(f"{base}/products", headers={"X-Request-ID": "request-one"}, timeout=5)
                    break
                except httpx.TransportError:
                    assert p.poll() is None, out.read_text()
                    time.sleep(0.1)
            httpx.post(f"{base}/auth/pin", json={"pin": "739154"},
                       headers={"X-Request-ID": "request-two", "Authorization": "Bearer hidden-token"}, timeout=5)
            if also:
                also(base)
        finally:
            p.terminate()
            p.wait(20)
    return out.read_text()


def requests(text):
    return [json.loads(m) for m in re.findall(r'\{"event": "http".*\}', text)]


def test_each_request_is_in_the_log_once_and_without_secrets(tmp_path):
    text = serve(tmp_path)
    assert [x["request_id"] for x in requests(text)] == ["request-one", "request-two"], text
    assert all(set(x) == {"event", "request_id", "method", "route", "status", "ms"} for x in requests(text))
    assert "739154" not in text and "hidden-token" not in text


def test_a_quieter_server_quiets_this_log_too(tmp_path):
    assert requests(serve(tmp_path, "--log-level", "warning")) == []


@pytest.mark.parametrize("level, seen", [("INFO", ["request-one", "request-two"]), ("WARNING", [])])
def test_the_operators_own_log_setup_is_kept(tmp_path, level, seen):
    setup = tmp_path / "log.json"
    setup.write_text(json.dumps({
        "version": 1, "disable_existing_loggers": False, "formatters": {"own": {"format": "OWN %(message)s"}},
        "handlers": {"own": {"class": "logging.StreamHandler", "formatter": "own"}},
        "root": {"handlers": ["own"], "level": "INFO"}, "loggers": {"axar": {"level": level}}}))
    text = serve(tmp_path, "--log-config", str(setup))
    assert [x["request_id"] for x in requests(text)] == seen, text
    assert text.count("OWN {") == len(seen)
