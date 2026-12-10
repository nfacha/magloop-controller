#!/usr/bin/env python3
"""Smoke-test a running MagLoop controller over HTTP + WebSocket.

    python scripts/smoke_test.py [http://127.0.0.1:8080] [--token TOKEN] [--fresh]

--fresh: the service was just (re)started. Also checks that it came up not zeroed with
no presets, then presses Set zero and checks that soft limits only apply afterwards.
(Do not use --fresh on a tuner you have already zeroed: it re-zeroes at the current spot.)

Moves the motor a little (+200 then back), so only run it with the coupler off
or when that is safe. Needs: httpx, websockets (pip install -r requirements-dev.txt).
"""
import argparse
import asyncio
import json
import sys
import time

import httpx
import websockets


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="http://127.0.0.1:8080")
    ap.add_argument("--token", default="")
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    h = {"Authorization": f"Bearer {a.token}"} if a.token else {}
    c = httpx.Client(base_url=a.base, headers=h, timeout=10)
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"{'PASS' if cond else 'FAIL'}  {name} {extra}")

    def wait_idle(timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            s = c.get("/api/status").json()
            if not s["busy"]:
                return s
            time.sleep(0.05)
        return c.get("/api/status").json()

    hl = c.get("/api/health").json()
    check("GET /api/health", hl.get("ok"), json.dumps(hl))
    check("GET / (UI)", c.get("/").status_code == 200 and "MagLoop" in c.get("/").text)
    for f in ("app.js", "app.css", "favicon.svg"):
        check(f"GET /static/{f}", c.get(f"/static/{f}").status_code == 200)
    s0 = c.get("/api/status").json()
    start = s0["position"]
    check("GET /api/status", "position" in s0 and "zeroed" in s0,
          f"position={start} zeroed={s0['zeroed']} backend={s0['backend']}")
    if a.fresh:
        check("fresh start: position 0, not zeroed, no presets, limits inactive",
              s0["position"] == 0 and not s0["zeroed"] and s0["presets"] == [] and not s0["limits_active"])

    t = time.time()
    c.post("/api/jog", json={"steps": 200})
    s = wait_idle()
    check("POST /api/jog +200", s["position"] == start + 200 and not s["coils_on"],
          f"-> {s['position']} in {time.time() - t:.2f}s, coils_on={s['coils_on']}")
    c.post("/api/goto", json={"position": start + 4096})
    time.sleep(0.3)
    mid = c.get("/api/status").json()
    c.post("/api/stop")
    s = wait_idle(2)
    check("POST /api/stop aborts", not s["busy"] and s["position"] < start + 4096,
          f"moving={mid['state']} stopped at {s['position']}")
    c.post("/api/goto", json={"position": start})
    s = wait_idle()
    check("POST /api/goto back to start", s["position"] == start)

    r = c.post("/api/presets", json={"name": "smoke-test"})
    pid = r.json().get("id")
    check("POST /api/presets", r.status_code == 201)
    check("PATCH /api/presets/{id}", c.patch(f"/api/presets/{pid}", json={"name": "smoke-2"}).json()["name"] == "smoke-2")
    check("GET /api/presets", any(p["id"] == pid for p in c.get("/api/presets").json()))
    check("POST /api/presets/{id}/goto", c.post(f"/api/presets/{pid}/goto").status_code == 200)
    check("DELETE /api/presets/{id}", c.delete(f"/api/presets/{pid}").status_code == 204)
    if a.fresh:
        saved = c.get("/api/settings").json()
        c.patch("/api/settings", json={"limits_enabled": True, "min_steps": -100, "max_steps": 100})
        r = c.post("/api/goto", json={"position": 300}).json()
        check("limits ignored before zero", r == {"target": 300, "clamped": False}, json.dumps(r))
        wait_idle()
        c.post("/api/goto", json={"position": 0})
        wait_idle()
        z = c.post("/api/zero", json={"position": 0}).json()
        check("POST /api/zero -> zeroed", z["zeroed"] and z["limits_active"])
        r = c.post("/api/goto", json={"position": 300}).json()
        check("limits active after zero", r == {"target": 100, "clamped": True}, json.dumps(r))
        wait_idle()
        c.post("/api/goto", json={"position": 0})
        wait_idle()
        c.patch("/api/settings", json={k: saved[k] for k in ("limits_enabled", "min_steps", "max_steps")})
    st = c.get("/api/settings").json()
    check("GET /api/settings", "max_speed" in st, json.dumps(st))
    check("PATCH /api/settings invalid -> 422",
          c.patch("/api/settings", json={"min_steps": 10, "max_steps": 0}).status_code == 422)

    async def ws_test():
        url = a.base.replace("http", "ws", 1) + "/ws" + (f"?token={a.token}" if a.token else "")
        async with websockets.connect(url) as ws:
            first = json.loads(await ws.recv())
            check("WS initial state", first["type"] == "state", f"position={first['position']}")
            p0 = first["position"]
            await ws.send(json.dumps({"cmd": "jog", "steps": 50}))
            frames, moving_seen = 0, False
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 10))
                frames += 1
                moving_seen |= m.get("state") == "moving"
                if m.get("state") == "idle" and m.get("position") == p0 + 50:
                    break
            check("WS jog + live updates", moving_seen, f"{frames} state frames")
            # press-and-hold: keep-alives for 0.5 s, then stop sending (dead-man)
            for _ in range(5):
                await ws.send(json.dumps({"cmd": "hold", "direction": -1, "speed": 300}))
                await asyncio.sleep(0.1)
            t0 = time.time()
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if m.get("type") == "state" and m["state"] == "idle" and not m["busy"]:
                    break
            check("WS hold + dead-man stop", m["position"] < p0 + 50, f"pos={m['position']}, stopped {time.time() - t0:.2f}s after last keep-alive")
            await ws.send(json.dumps({"cmd": "goto", "position": p0}))
            await ws.send(json.dumps({"cmd": "ping", "t": 1}))
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if m.get("type") == "state" and m["position"] == p0 and not m["busy"]:
                    break
            check("WS goto back", True)

    asyncio.run(ws_test())
    print("\nALL PASSED" if ok else "\nSOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
