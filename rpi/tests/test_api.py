
from fastapi.testclient import TestClient

from magloop.app import create_app
from magloop.config import Config


def make_client(tmp_path, token=""):
    cfg = Config()
    cfg.gpio.backend = "mock"
    cfg.mock.realtime = False
    cfg.settings_file = str(tmp_path / "settings.json")
    cfg.auth.token = token
    return TestClient(create_app(cfg))


def test_rest_endpoints(tmp_path):
    with make_client(tmp_path) as cl:
        assert cl.get("/api/health").json()["backend"] == "mock"
        assert cl.get("/").status_code == 200
        assert cl.get("/static/app.js").status_code == 200
        assert cl.post("/api/jog", json={"steps": 64}).json()["target"] == 64
        ctl = cl.app.state.ctl
        ctl.wait_idle(5)
        assert cl.get("/api/status").json()["position"] == 64
        cl.post("/api/goto", json={"position": 2048})
        ctl.wait_idle(5)
        s = cl.get("/api/status").json()
        assert s["position"] == 2048 and s["angle"] == 180.0 and s["coils_on"] is False
        assert s["zeroed"] is False and s["limits_active"] is False
        assert cl.post("/api/stop").status_code == 200
        r = cl.post("/api/presets", json={"name": "40m FT8"})
        assert r.status_code == 201
        pid = r.json()["id"]
        assert cl.patch(f"/api/presets/{pid}", json={"name": "40m"}).json()["name"] == "40m"
        cl.post("/api/jog", json={"steps": -48})
        ctl.wait_idle(5)
        z = cl.post("/api/zero", json={"position": 0}).json()
        assert z["zeroed"] is True and z["position"] == 0
        assert cl.get("/api/presets").json()[0]["position"] == 48  # follows the new zero
        cl.post(f"/api/presets/{pid}/goto")
        ctl.wait_idle(5)
        assert cl.get("/api/status").json()["position"] == 48
        assert cl.delete(f"/api/presets/{pid}").status_code == 204
        assert cl.post(f"/api/presets/{pid}/goto").status_code == 404
        assert cl.patch("/api/settings", json={"backlash": 8}).json()["backlash"] == 8
        assert cl.patch("/api/settings", json={"min_steps": 5, "max_steps": 1}).status_code == 422
        assert cl.get("/api/settings").json()["steps_per_rev"] == 4096
        assert cl.delete("/api/settings").json()["backlash"] == 0


def test_websocket_commands(tmp_path):
    with make_client(tmp_path) as cl:
        with cl.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first["type"] == "state" and first["position"] == 0
            ws.send_json({"cmd": "jog", "steps": 32})
            msg = ws.receive_json()
            while not (msg["type"] == "state" and msg["position"] == 32 and msg["state"] == "idle"):
                msg = ws.receive_json()
            ws.send_json({"cmd": "nope"})
            while msg.get("type") != "error":
                msg = ws.receive_json()
            assert "unknown command" in msg["message"]
            ws.send_json({"cmd": "ping", "t": 1})
            while msg.get("type") != "pong":
                msg = ws.receive_json()


def test_auth_token(tmp_path):
    with make_client(tmp_path, token="s3cret") as cl:
        assert cl.get("/api/health").json()["auth_required"] is True
        assert cl.get("/api/status").status_code == 401
        assert cl.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert cl.get("/api/status", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        assert cl.get("/api/status?token=s3cret").status_code == 200
        assert cl.get("/").status_code == 200  # the page itself is public; it asks for the token
        with cl.websocket_connect("/ws?token=s3cret") as ws:
            assert ws.receive_json()["type"] == "state"


def test_config_loading(tmp_path, monkeypatch):
    from magloop.config import load_config
    p = tmp_path / "config.yaml"
    p.write_text("gpio:\n  pins: [5, 6, 13, 19]\nmotor:\n  max_speed: 300\nsettings_file: st/settings.json\n")
    monkeypatch.delenv("MAGLOOP_BACKEND", raising=False)
    cfg = load_config(p)
    assert cfg.gpio.pins == [5, 6, 13, 19]
    assert cfg.motor.max_speed == 300.0
    assert cfg.settings_file == str(tmp_path / "st" / "settings.json")
    p.write_text("state_file: old/state.json\n")  # pre-1.1 key still accepted
    assert load_config(p).settings_file == str(tmp_path / "old" / "state.json")
    p.write_text("gpio:\n  pins: [5, 5, 13, 19]\n")
    import pytest
    with pytest.raises(ValueError):
        load_config(p)


def test_restart_clears_position_and_presets(tmp_path):
    with make_client(tmp_path) as cl:
        cl.post("/api/goto", json={"position": 700})
        cl.app.state.ctl.wait_idle(5)
        cl.post("/api/zero", json={"position": 0})
        cl.post("/api/presets", json={"name": "40m"})
        cl.patch("/api/settings", json={"backlash": 7})
        assert cl.get("/api/status").json()["zeroed"] is True
    with make_client(tmp_path) as cl:  # new process on the same settings file
        s = cl.get("/api/status").json()
        assert s["position"] == 0 and s["zeroed"] is False and s["presets"] == []
        assert s["settings"]["backlash"] == 7
