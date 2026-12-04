"""TEMPORARY: probe absolute move precision inside the test window; always fails with the data."""

import time
from collections import Counter

import pytest

from cua.win import input as win_input

from .helpers import require_front

pytestmark = pytest.mark.live

FORMULAS = {
    "brief": lambda p, s, w: win_input.normalize_absolute(p, 0, win_input.Rect(s, 0, w, 2))[0],
    "ceil": lambda p, s, w: ((p - s) * 65536 + w - 1) // w,
    "floor+1": lambda p, s, w: (p - s) * 65536 // w + 1,
}


def sweep(axis, fixed, points, desk, formula):
    immediate, misses = 0, Counter()
    for p in points:
        x, y = (p, fixed) if axis == "x" else (fixed, p)
        start, size = (desk.x, desk.width) if axis == "x" else (desk.y, desk.height)
        n = formula(p, int(start), int(size))
        other = win_input.normalize_absolute(x, y, desk)[1 if axis == "x" else 0]
        nx, ny = (n, other) if axis == "x" else (other, n)
        win_input._send([win_input._mouse(0x0001 | 0x8000 | 0x4000, nx, ny)])
        if win_input._cursor_pos() == (x, y):
            immediate += 1
        t = time.monotonic()
        while win_input._cursor_pos() != (x, y) and time.monotonic() - t < 0.05:
            pass
        final = win_input._cursor_pos()
        if final != (x, y):
            misses[(final[0] - x) if axis == "x" else (final[1] - y)] += 1
    return immediate, dict(misses)


def test_tmp_probe(backend, target):
    require_front(backend, target)
    c = target.rects["client"]
    desk = win_input._virtual_desk()
    xs = range(int(c.x) + 2, int(c.x + c.width) - 2)
    ys = range(int(c.y) + 2, int(c.y + c.height) - 2)
    out = [f"desk={desk}"]
    for name, f in FORMULAS.items():
        ix, mx = sweep("x", int(c.y + c.height // 2), xs, desk, f)
        iy, my = sweep("y", int(c.x + c.width // 2), ys, desk, f)
        out.append(f"{name}: x imm {ix}/{len(xs)} miss {mx}; y imm {iy}/{len(ys)} miss {my}")
    a, b = (int(c.x) + 10, int(c.y) + 10), (int(c.x) + 500, int(c.y) + 300)
    t0 = time.perf_counter()
    for k in range(50):
        backend.mouse_move(*(a if k % 2 else b))
    out.append(f"mouse_move avg {(time.perf_counter() - t0) / 50 * 1000:.2f} ms")
    pytest.fail(" | ".join(out))
