import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

SCRIPT = Path(sys.executable).parent / "cua-mcp"


def send(p, msg):
    p.stdin.write((json.dumps(msg) + "\n").encode())
    p.stdin.flush()


def reader(p):
    q = queue.Queue()

    def pump():
        for line in p.stdout:
            q.put(line.decode())
        q.put(None)

    threading.Thread(target=pump, daemon=True).start()
    return q


def read_responses(q, count, timeout):
    lines = []
    while len(lines) < count:
        line = q.get(timeout=timeout)
        assert line is not None, "server closed stdout early"
        lines.append(line)
    return lines


def test_stdio_smoke(tmp_path):
    trace = tmp_path / "trace"
    env = {**os.environ, "CUA_BACKEND": "fake", "CUA_FAKE_TRACE": str(trace),
           "CUA_LOG_DIR": str(tmp_path), "CUA_SETTLE_MS": "0",
           "TMPDIR": str(tmp_path)}  # own instance lock: a real server may be running
    p = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env)
    q = reader(p)
    try:
        send(p, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "0"}}})
        send(p, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        send(p, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "key_down", "arguments": {"combo": "shift"}}})
        send(p, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        lines = read_responses(q, count=3, timeout=15)
        msgs = [json.loads(line) for line in lines]  # stdout carries only JSON-RPC
        assert all(m["jsonrpc"] == "2.0" for m in msgs)
        by_id = {m["id"]: m for m in msgs}
        assert not by_id[2]["result"].get("isError")
        assert len(by_id[3]["result"]["tools"]) == 29
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
    assert "key shift False" in trace.read_text()


def _initialize(p, q):
    send(p, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "smoke", "version": "0"}}})
    read_responses(q, count=1, timeout=15)
    send(p, {"jsonrpc": "2.0", "method": "notifications/initialized"})


def test_second_instance_is_observer(tmp_path):
    env = {**os.environ, "CUA_BACKEND": "fake", "CUA_LOG_DIR": str(tmp_path),
           "TMPDIR": str(tmp_path)}
    procs = []
    try:
        first = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env)
        procs.append(first)
        _initialize(first, reader(first))  # first now holds the lock
        second = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        procs.append(second)
        q = reader(second)
        _initialize(second, q)
        send(second, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": "key", "arguments": {"combo": "a"}}})
        res = json.loads(read_responses(q, count=1, timeout=15)[0])["result"]
        assert res["isError"] and "Another Claude Code session" in res["content"][0]["text"]
    finally:
        for p in procs:
            p.stdin.close()
            p.wait(timeout=5)
