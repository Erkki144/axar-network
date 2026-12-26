"""Local Git/HTTP proof without SQLAlchemy or an AI provider."""
import json
import os
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from axar_build.local_patch import (OllamaTransport, PatchRefused, make_patch, private_output,
                                    prompt, read_source, save_proposal)

FILE = "products/axar-pos/axar_pos/demo.py"
OLD = "def amount():\n    return 1\n"
NEW = "def amount():\n    return 2\n"


def repo_fixture(root):
    root.mkdir()
    target = root / FILE
    target.parent.mkdir(parents=True)
    target.write_text(OLD)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "fixture"], check=True)
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()


@contextmanager
def fake_ollama(*, status=200, response=None, before_reply=None):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            if before_reply:
                before_reply()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "https://example.invalid/leak")
            self.end_headers()
            data = response if response is not None else {"done": True, "done_reason": "stop", "model": "local:7b",
                "message": {"content": json.dumps({"replacement": NEW})}, "prompt_eval_count": 20, "eval_count": 10}
            self.wfile.write(json.dumps(data).encode())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name)
        self.repo = folder / "repo"
        self.commit = repo_fixture(self.repo)
        self.output = folder / "out"
        self.output.mkdir(mode=0o700)
        self.source = read_source(self.repo, self.commit, FILE)

    def test_patch_really_applies_and_source_checkout_unchanged(self):
        (self.repo / FILE).write_text("uncommitted draft\n")
        source = read_source(self.repo, self.commit, FILE)
        self.assertEqual(source.text, OLD)
        diff = make_patch(source, json.dumps({"replacement": NEW}))
        root, manifest = save_proposal(self.output, "AXB-0001", source, diff, 42)
        self.assertIn(b"+    return 2", (root / "proposal.patch").read_bytes())
        self.assertEqual((self.repo / FILE).read_text(), "uncommitted draft\n")
        self.assertEqual(json.loads((root / "manifest.json").read_text()), manifest)
        self.assertTrue(manifest["patch_apply_verified"])
        self.assertFalse(manifest["tests_run"] or manifest["pushed"] or manifest["release_approved"])

    def test_no_traversal_config_or_unpinned_ref(self):
        for path in ("../secret.py", "products/axar-pos/.env.py", "products/axar-pos/../other.py", ".github/workflows/test.yml"):
            with self.subTest(path=path), self.assertRaises(PatchRefused):
                read_source(self.repo, self.commit, path)
        with self.assertRaises(PatchRefused):
            read_source(self.repo, "HEAD", FILE)
        with self.assertRaises(PatchRefused):
            read_source((self.repo / FILE).parent, self.commit, FILE)

    def test_git_symlink_is_not_source(self):
        target = self.repo / FILE
        target.unlink()
        target.symlink_to("/etc/passwd")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=x", "-c", "user.email=x@y.invalid",
                        "commit", "-qm", "link"], check=True)
        head = subprocess.check_output(["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True).strip()
        with self.assertRaises(PatchRefused):
            read_source(self.repo, head, FILE)

    def test_no_model_path_command_duplicate_or_empty_replace(self):
        for data in ({"replacement": NEW,"path":"../../secrets"}, {"replacement": None}, {"replacement": OLD},
                     {"replacement": ""}, {"replacement": "def x():\n    pass"}, {"command":"rm -rf /"}):
            with self.subTest(data=data), self.assertRaises(PatchRefused):
                make_patch(self.source, json.dumps(data))
        with self.assertRaises(PatchRefused):
            make_patch(self.source, '{"replacement":"x\\n","replacement":"y\\n"}')

    def test_redacted_source_task_and_generated_credentials_refused(self):
        with self.assertRaises(PatchRefused):
            prompt(self.source, "token=example-secret")
        with self.assertRaises(PatchRefused):
            make_patch(self.source, json.dumps({"replacement": "password=example-secret\n"}))
        with self.assertRaises(PatchRefused):
            make_patch(self.source, json.dumps({"replacement": "[REDACTED]\n"}))

    def test_private_output_only(self):
        with self.assertRaises(PatchRefused):
            private_output(self.repo, self.repo)
        self.output.chmod(0o755)
        with self.assertRaises(PatchRefused):
            private_output(self.repo, self.output)

    def request_body(self):
        return {"model": "local:7b", "messages": [{"role": "user", "content": "fixture"}], "stream": False}

    def test_transport_makes_real_loopback_http_post_no_proxy(self):
        with fake_ollama() as (base, requests), patch.dict(os.environ, {"HTTP_PROXY": "http://example.invalid:9999"}):
            t = OllamaTransport(base, "local:7b")
            status, data = t("POST", base + "/api/chat", {}, self.request_body())
        self.assertEqual(status, 200)
        self.assertEqual(requests[0][0], "/api/chat")
        self.assertEqual(requests[0][1]["format"], "json")
        self.assertEqual(json.loads(data["message"]["content"])["replacement"], NEW)

    def test_no_remote_or_cloud_model(self):
        for base, model in (("https://127.0.0.1:11434", "m"), ("http://localhost:11434", "m"),
                            ("http://127.0.0.1.evil:11434", "m"), ("http://u@127.0.0.1:11434", "m"),
                            ("http://127.0.0.1:11434/api", "m"), ("http://127.0.0.1:11434", "m:cloud")):
            with self.subTest(base=base, model=model), self.assertRaises(PatchRefused):
                OllamaTransport(base, model)

    def test_no_redirect_or_truncated_response(self):
        for status, response in ((302, {}), (200, {"done": True, "done_reason": "length", "message": {"content":"{}"}}),
                                 (200, {"done": True, "done_reason": "stop", "message": {"content":"{}", "tool_calls":[{}]}})):
            with self.subTest(status=status), fake_ollama(status=status, response=response) as (base, requests):
                with self.assertRaises(PatchRefused):
                    OllamaTransport(base, "local:7b")("POST", base + "/api/chat", {}, self.request_body())
                self.assertEqual(len(requests), 1)

    def test_unexpected_headers_model_or_method_never_send(self):
        with fake_ollama() as (base, requests):
            t = OllamaTransport(base, "local:7b")
            for method, headers, body in (("GET", {}, self.request_body()), ("POST", {"Authorization": "x"}, self.request_body()),
                                          ("POST", {}, {**self.request_body(), "model":"another:cloud"})):
                with self.assertRaises(PatchRefused):
                    t(method, base + "/api/chat", headers, body)
            self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()
