#!/usr/bin/env python3
"""Self-check: fake orchestrator + workers on localhost, one worker dead.

Run: python3 test_router.py   (no models needed)
"""
import json
import socket
import threading
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import router


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"data": [{"id": "fake"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][0]["content"]
        if prompt.startswith("Split"):
            text = '<think>maybe [x]?</think>Sure: ["sub A", "sub B", "sub C"]'
        elif prompt.startswith("Combine"):
            text = "MERGED " + str(prompt.count("## Subtask"))
        else:
            text = f"done({prompt})"
        self.reply({"choices": [{"message": {"content": text}}]})


def start_fake():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def dead_url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}/v1"


def test_full_loop_with_failover():
    endpoints = {
        "orchestrator": {"name": "orch", "url": start_fake(), "model": "m"},
        "workers": [
            {"name": "alive", "url": start_fake(), "model": "m"},
            {"name": "dead", "url": dead_url(), "model": "m"},
        ],
    }
    final, subtasks, results = router.run("big task", endpoints)
    assert subtasks == ["sub A", "sub B", "sub C"], subtasks
    assert [worker for worker, _ in results] == ["alive", "alive", "alive"], results
    assert [output for _, output in results] == ["done(sub A)", "done(sub B)", "done(sub C)"]
    assert final == "MERGED 3", final
    assert router.ping(endpoints) is False


def test_plan_falls_back_on_garbage():
    with mock.patch.object(router, "chat", return_value="no json here"):
        assert router.plan("whole task", {"name": "orch"}) == ["whole task"]


def test_api_key_never_sent_over_http():
    endpoint = {"name": "x", "url": "http://example.com/v1", "model": "m", "api_key_env": "FAKE_KEY"}
    with mock.patch.dict("os.environ", {"FAKE_KEY": "secret"}):
        try:
            router.chat(endpoint, "hi")
        except ValueError:
            return
    raise AssertionError("key would have been sent over http")


def test_file_urls_rejected():
    try:
        router.OPENER.open("file:///etc/passwd")
    except Exception:
        return
    raise AssertionError("file:// should not open")


if __name__ == "__main__":
    test_full_loop_with_failover()
    test_plan_falls_back_on_garbage()
    test_api_key_never_sent_over_http()
    test_file_urls_rejected()
    print("all checks passed")
