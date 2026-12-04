import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

SCRIPT = Path(sys.executable).parent / ("cua-mcp.exe" if sys.platform == "win32" else "cua-mcp")


def tmp_env(path):
    """Where tempfile looks: TMPDIR on macOS, TEMP and TMP on Windows."""
    return {"TMPDIR": str(path), "TEMP": str(path), "TMP": str(path)}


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
           **tmp_env(tmp_path)}  # own instance lock: a real server may be running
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
        assert len(by_id[3]["result"]["tools"]) == 28
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
    lines = trace.read_text().splitlines()
    assert "key shift False" in lines
    assert [x for x in lines if x.startswith("keep_awake")] == ["keep_awake True",
                                                                 "keep_awake False"]


def _initialize(p, q):
    send(p, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "smoke", "version": "0"}}})
    read_responses(q, count=1, timeout=15)
    send(p, {"jsonrpc": "2.0", "method": "notifications/initialized"})


def test_second_instance_is_observer(tmp_path):
    env = {**os.environ, "CUA_BACKEND": "fake", "CUA_LOG_DIR": str(tmp_path),
           **tmp_env(tmp_path)}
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


def _start_fake_server(tmp_path, **extra_env):
    trace = tmp_path / "trace"
    env = {**os.environ, "CUA_BACKEND": "fake", "CUA_FAKE_TRACE": str(trace),
           "CUA_LOG_DIR": str(tmp_path), "CUA_SETTLE_MS": "0", **tmp_env(tmp_path),
           **extra_env}
    p = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env)
    q = reader(p)
    _initialize(p, q)
    return p, q, trace


def _call(p, request_id, name, arguments):
    send(p, {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
             "params": {"name": name, "arguments": arguments}})


HOLD_W_THEN_ENTER = [{"action": "key_down", "combo": "w"}, {"action": "wait", "ms": 3000},
                     {"action": "key", "combo": "enter"}]


def test_closing_stdin_mid_call_releases_input_and_exits_at_once(tmp_path):
    p, q, trace = _start_fake_server(tmp_path)
    try:
        _call(p, 2, "run_sequence", {"steps": HOLD_W_THEN_ENTER, "screenshot": False})
        time.sleep(0.5)
        start = time.monotonic()
        p.stdin.close()
        assert p.wait(timeout=5) == 0
        assert time.monotonic() - start < 1.5
    finally:
        if p.poll() is None:
            p.kill()
    lines = trace.read_text().splitlines()
    assert "key w False" in lines and "key enter True" not in lines


def test_a_cancelled_call_stops_at_once_and_the_next_call_works(tmp_path):
    p, q, trace = _start_fake_server(tmp_path)
    try:
        _call(p, 2, "run_sequence", {"steps": HOLD_W_THEN_ENTER, "screenshot": False})
        time.sleep(0.5)
        send(p, {"jsonrpc": "2.0", "method": "notifications/cancelled",
                 "params": {"requestId": 2, "reason": "user interrupted"}})
        time.sleep(0.5)
        assert "key w False" in trace.read_text().splitlines()
        time.sleep(3.0)  # past the sequence's own wait
        assert "key enter True" not in trace.read_text().splitlines()
        _call(p, 3, "key", {"combo": "a", "screenshot": False})
        replies = {}
        while 3 not in replies:  # the cancelled call may or may not get a reply first
            reply = json.loads(read_responses(q, count=1, timeout=5)[0])
            replies[reply.get("id")] = reply
        assert not replies[3]["result"].get("isError"), replies[3]
        p.stdin.close()
        p.wait(timeout=5)
    finally:
        if p.poll() is None:
            p.kill()


def _hand_back(tmp_path, stdin: bytes, **extra_env):
    env = {**os.environ, "CUA_BACKEND": "fake", **tmp_env(tmp_path),
           "CUA_LOG_DIR": str(tmp_path), **extra_env}
    return subprocess.run([str(SCRIPT), "hand-back"], input=stdin, capture_output=True,
                          env=env, timeout=15)


def test_hand_back_command_is_silent_and_succeeds_on_any_input(tmp_path):
    for junk in (b"not json", b"", b"[1, 2]", b'{"session_id": "s1"}'):
        p = _hand_back(tmp_path, junk)
        assert (p.returncode, p.stdout) == (0, b""), p.stderr
    marker_dir = tmp_path / "cua-handback"
    marker_dir.mkdir()
    (marker_dir / "s1.json").write_text(json.dumps({"host_pid": 1000, "restore_pid": None}))
    trace = tmp_path / "trace"
    stop = json.dumps({"session_id": "s1", "hook_event_name": "Stop"}).encode()
    p = _hand_back(tmp_path, stop, CUA_FAKE_TRACE=str(trace))
    assert (p.returncode, p.stdout) == (0, b""), p.stderr
    assert "activate_app 1000" in trace.read_text().splitlines()
    assert (marker_dir / "s1.json").exists()  # an agent still at work gets its app back
    prompt = json.dumps({"session_id": "s1", "hook_event_name": "UserPromptSubmit"}).encode()
    p = _hand_back(tmp_path, prompt)
    assert (p.returncode, p.stdout) == (0, b""), p.stderr
    assert not (marker_dir / "s1.json").exists()


def test_a_server_started_by_claude_code_marks_its_session(tmp_path):
    p, q, _ = _start_fake_server(tmp_path, CLAUDE_CODE_SESSION_ID="s1")
    try:
        _call(p, 2, "key", {"combo": "a", "screenshot": False})
        reply = json.loads(read_responses(q, count=1, timeout=15)[0])
        assert not reply["result"].get("isError"), reply
        assert (tmp_path / "cua-handback" / "s1.json").exists()
    finally:
        p.stdin.close()
        p.wait(timeout=5)
