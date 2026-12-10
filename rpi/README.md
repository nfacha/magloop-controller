# MagLoop Controller

Remote tuning for the **Alpha Antenna EmComm MagLoop**. A Raspberry Pi drives a **28BYJ-48** stepper
through a **2PH64011A (ULN2003)** board. The motor turns the tuning knob 1:1 through the printed
coupler. You tune from a phone or laptop browser.

![UI](docs/ui.png)

<img src="docs/ui-mobile.png" width="260" alt="Mobile UI, not zeroed"> <img src="docs/ui-zeroed.png" width="520" alt="Zeroed, with band presets">

*Left/top: right after power-on (not zeroed). Right: after Set zero, with band presets.*

- **Web UI** (one page, works offline, no CDN): live rotary dial, fine and coarse jog, press-and-hold
  jog, step sizes (1 / 10 / 100 / 1 turn), go to a step, big **STOP**, set zero, band presets,
  settings, and keyboard shortcuts.
- **Motion:** half-step drive (4096 steps per knob turn, about 0.09° per step), smooth
  acceleration and deceleration, one command queue, and STOP aborts instantly.
  **Coils are switched off after every move**, so the motor stays cool and puts no stepper noise
  into your receiver while idle.
- **Position is per boot.** The knob can be turned by hand while the Pi is off (you lift the
  tuner off), so every service start begins at step 0, **not zeroed**, with no presets. The UI
  shows a "Not zeroed" banner until you press **Set zero**. Position and presets live only in
  memory. Only motion settings are saved to disk.
- Soft limits (active only after Set zero), backlash compensation, direction invert, and named
  presets for this session.
- **Interfaces:** REST API and a WebSocket for live state. Optional token auth. Runs as a systemd
  service. On a laptop it runs a **simulated motor**, so you can try the UI without a Pi.

---

## Parts

| Part | Notes |
|---|---|
| Raspberry Pi 3B/3B+, 4, 5 or Zero 2 W | Raspberry Pi OS **Bookworm** (64-bit recommended, Lite is fine) |
| Good power supply | Official PSU: 5 V 3 A (Pi 3/4/Zero 2 W) or 5 V 5 A USB-C (Pi 5) |
| 28BYJ-48 stepper, **5 V** version | Unipolar, 1:64 gearbox |
| 2PH64011A driver board | The ULN2003 board that ships with the motor |
| 6 female-to-female jumper wires | Or a shielded/twisted cable for longer runs (see RF notes) |
| 2–4 clip-on ferrites | For the control cable |
| Printed clamp, coupler and 9 mm spacers, plus M4×20 screws and nuts | From the `alpha-magloop-tuner` print project |

## Wiring

Power comes from the Pi. GPIO numbers are **BCM**. Physical pin numbers are on the 40-pin header.

| 2PH64011A pin | Raspberry Pi | Physical pin |
|---|---|---|
| IN1 | GPIO17 | 11 |
| IN2 | GPIO18 | 12 |
| IN3 | GPIO27 | 13 |
| IN4 | GPIO22 | 15 |
| `+` (5–12 V) | **5 V** | 2 (or 4) |
| `−` | GND | 6 |
| Motor socket | white 5-pin plug from the 28BYJ-48 | — |
| ON/OFF jumper | **leave fitted** (removing it cuts motor power) | — |

```
      Raspberry Pi 40-pin header (pin 1 = 3V3, square solder pad; odd pins on the inner row)
             3V3  (1) (2)  5V   ───────────────┐
                  (3) (4)  5V                  │
                  (5) (6)  GND  ─────────────┐ │
                  (7) (8)                    │ │
                  (9) (10)                   │ │
  IN1 ── GPIO17 (11) (12) GPIO18 ── IN2      │ │      ┌──────────────────────┐
  IN3 ── GPIO27 (13) (14)                    │ │      │ 2PH64011A / ULN2003  │
  IN4 ── GPIO22 (15) (16)                    │ └──────┤ +          [motor]═══╪══ 28BYJ-48
                  ...                        └────────┤ −         LEDs A-D   │
                                                      │ IN1 IN2 IN3 IN4  [J] │
                                                      └──────────────────────┘
```

```mermaid
flowchart LR
  subgraph Pi[Raspberry Pi]
    P11[GPIO17 · pin 11]
    P12[GPIO18 · pin 12]
    P13[GPIO27 · pin 13]
    P15[GPIO22 · pin 15]
    P2[5V · pin 2]
    P6[GND · pin 6]
  end
  subgraph Drv[2PH64011A ULN2003]
    IN1; IN2; IN3; IN4; PLUS["+"]; MINUS["−"]; SOCK[motor socket]
  end
  P11 --> IN1
  P12 --> IN2
  P13 --> IN3
  P15 --> IN4
  P2 --> PLUS
  P6 --> MINUS
  SOCK --> M[28BYJ-48] -->|coupler 1:1| K[MagLoop tuning knob]
```

To use other GPIOs, change `gpio.pins` (IN1..IN4, in that order) in the config.

### Power notes
- One 28BYJ-48 draws about **240 mA** while it moves. The Pi's 5 V pin handles that **if the Pi
  has a good PSU** (official, or a quality 5 V 3 A one). Cheap phone chargers and thin cables cause
  brown-outs.
- **Never connect `+` to 3.3 V.** The motor needs 5 V, and the 3.3 V rail can't supply the current.
- Between moves the coils are off, so the idle draw is zero.
- If the Pi ever reboots or hangs when the motor starts, power the board from a **separate 5 V
  supply**. Connect the supply's 5 V to `+` and its ground to `−`, **and keep `−` connected to a Pi
  GND** (a common ground is required).

### RF notes
A magloop builds very strong near fields and high voltage across its capacitor.
- Keep the Pi and driver **1–2 m away from the loop** if you can, in a small (ideally metal) box.
  Run the control cable to the motor.
- Use **twisted or shielded** cable for IN1–IN4, 5 V and GND. A CAT5/6 pair cable works well.
  Clip **ferrites** on both ends.
- Transmit at low power while you test. If the UI drops or the Pi glitches on TX, add more
  ferrites and move things further apart.
- The software switches the coils off after every move, so the stepper is silent on receive. Don't
  move it while you transmit at high power.

---

## Install on the Pi

1. Flash **Raspberry Pi OS Bookworm** (Lite or Desktop, 64-bit recommended). Enable SSH, connect it
   to your network, then log in.
2. Copy this folder to the Pi, for example `scp -r magloop-controller pi@raspberrypi.local:` or by
   unzipping `magloop-controller.zip`.
3. Run:
   ```bash
   cd magloop-controller
   sudo ./install.sh
   ```
   The installer:
   - installs `python3-gpiozero` and `python3-lgpio`, which work on the Pi 3/4/5 and Zero 2 W;
   - copies the app to `/opt/magloop`;
   - creates a venv with FastAPI, uvicorn and PyYAML;
   - writes `/etc/magloop/config.yaml` if it doesn't exist;
   - adds your user to the `gpio` group;
   - enables and starts `magloop.service`.
4. Open `http://<pi-name>.local:8080/` on your phone or laptop.

Useful commands:
```bash
journalctl -u magloop -f            # logs
sudo systemctl restart magloop      # after editing /etc/magloop/config.yaml
sudo systemctl stop magloop
```
To update, copy the new folder and run `sudo ./install.sh` again. Your config and saved settings
are kept. Position and presets always start fresh after a restart.

**Uninstall:** run `sudo ./uninstall.sh`. That keeps `/etc/magloop` (config) and `/var/lib/magloop`
(saved motion settings).
`sudo ./uninstall.sh --purge` removes everything.

### Try it on a laptop (simulated motor)
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m magloop --mock --port 8080        # open http://localhost:8080
pytest                                      # unit + API tests
```
When the app runs in simulation, the header shows a yellow **SIM** badge. The backend is chosen
automatically: real GPIO on a Pi, the simulator anywhere else. You can force it with
`MAGLOOP_BACKEND=mock|gpio` or `gpio.backend` in the config.

---

## First run and calibration

### One-time setup
1. **Coupler off.** Leave the motor free, not on the knob. Open the UI and tap **Fine ›** a few
   times, then hold **Coarse »**. The board's 4 LEDs should step in sequence and the shaft should
   turn smoothly.
   - If the LEDs blink but the shaft only buzzes, check the motor plug or lower **Max speed** to 300.
   - If no LEDs light, check the jumper, 5 V/GND and the IN wiring.
2. **Direction.** "+" / **›** / **»** should turn the knob **clockwise as you face the knob**. If
   it turns the other way, open **Settings → Invert direction** and save. This setting is kept
   across reboots.
3. **Fit the coupler** and the motor (9 mm spacers), as in the print project's README.
4. **Backlash (optional).** Jog one way until the knob starts to move, then jog the other way
   in 1-step increments and count the steps until the knob moves again. Enter that count in
   **Backlash**. For the loose 7-lobe G3 cup, a good starting guess is about 100 to 120 steps;
   `0` means no compensation. Backlash is kept across reboots.
   - **Approach direction:** Presets and **Go to** always finish moving in the **Approach
     direction** (default `+ (CW)`), so the same preset always lands on the same knob position.
     If a **Go to** or preset move would arrive moving the opposite way, the controller goes past
     the target by the **Backlash** amount and comes back in the approach direction (unless a soft
     limit blocks the overshoot, in which case it stops short of the limit and reports that it
     could not finish in the approach direction). Jog buttons and press-and-hold always move
     directly.
5. **Soft limits (optional).** These only make sense if you **zero at the same physical point
   every time**, for example just off the low end stop of the capacitor. If so:
   - Zero there and jog to the high end. Stop short of the end stop, because the 28BYJ-48 will
     strain the printed coupler if it pushes against it.
   - In **Settings**, set Max a little below that count and Min a little above 0. **Here** fills in
     the current position.
   - Turn on **Soft limits enabled** and save.

   Min/Max and the on/off switch are saved, but the limits stay **inactive until you press Set
   zero in each session**. The UI shows "inactive until zeroed". If you zero at a different spot
   each time, leave soft limits off.

### Every power-on (or service restart)
The controller can't know where the knob is, so it starts at **step 0, Not zeroed**, with an
empty preset list. An amber banner says so.
1. Fit the tuner. Jog to your reference point, either the end-stop reference from step 5 or simply
   wherever you hand-tuned it, and press **Set zero here**. The banner disappears and soft limits
   (if enabled) become active.
   - After power-on (or changing **Invert direction**), the controller treats the cup engagement
     as unknown and takes up the full **Backlash** slack on the first commanded move. Jogging to
     your reference mark and pressing **Set zero** records the direction of the move that brought
     the knob there.
2. **Presets for this session.** For each band, tune for the noise peak or lowest SWR at low power.
   Type a name, for example `40m FT8`, and press **Save here**. Use **✎** to rename a preset, **⤓**
   to move it to the current position, and **✕** to delete it. Presets are **cleared on reboot**
   and on every service restart.

You can jog, go to a step and save presets before zeroing. Step numbers then count from wherever
the knob was at start-up. If you press Set zero afterwards, existing presets are shifted so they
still point at the same knob positions.

> There is no position sensor. Within a session the step count is reliable as long as the motor
> doesn't skip (keep speed and acceleration moderate) and nobody turns the knob by hand. To
> re-sync, jog to your reference and press **Set zero** again.

## Using the UI

| Control | Action |
|---|---|
| **‹ ›** Fine | Tap: move by the step size. Hold: creep at *Fine hold speed* |
| **« »** Coarse | Tap: move by 10 × the step size. Hold: run at *Max speed* |
| Chips 1 / 10 / 100 / 1 turn | Step size |
| Mouse wheel over the dial | Fine jog |
| Go to step | Absolute move |
| **STOP** | Aborts immediately and clears the queue |
| Set zero / **Set zero here** (banner) | Makes the current position step 0 and marks the session zeroed. Asks first and only works while stopped. Activates soft limits. Presets keep their knob positions |

Rapid taps add up: each tap moves relative to the pending target. A held jog has a dead-man
switch. If the browser stops sending keep-alives (released button, closed tab, lost Wi-Fi), the
motor decelerates and stops within `jog.hold_timeout` (0.6 s).

Keyboard: **← →** fine (hold to run), **Shift + ← →** coarse, **Space / Esc** stop,
**1–4** step size, **G** focuses the go-to box.

Dial: the teal pointer and arc show the knob angle within the current turn. The centre shows the
absolute step count, turns and angle. It reads "steps · not zeroed" in amber until you zero. The
amber triangle marks the target. The header shows a **Not zeroed** badge on wider screens.

---

## Configuration

The installed service uses `/etc/magloop/config.yaml`. For development it's `./config.yaml`, or
whatever `$MAGLOOP_CONFIG` points to. See [`config.example.yaml`](config.example.yaml) for every
option and its default:

```yaml
server:  { host: 0.0.0.0, port: 8080 }
auth:    { token: "" }                 # set a token to require auth
gpio:    { backend: auto, pins: [17, 18, 27, 22] }
motor:   { steps_per_rev: 4096, max_speed: 500, start_speed: 150, accel: 1500, backlash: 0, approach_dir: 1, invert: false }
limits:  { enabled: false, min: 0, max: 40960 }
jog:     { hold_timeout: 0.6, fine_speed: 80 }
```

Motion settings in the config are **defaults**. Anything you change in the UI's Settings panel is
saved in the settings file and takes precedence. **Reset to config** drops those overrides.

Environment overrides: `MAGLOOP_CONFIG`, `MAGLOOP_BACKEND`, `MAGLOOP_SETTINGS_FILE`, `MAGLOOP_TOKEN`.

**What is kept and what is per boot**

| Kept across reboots | Per boot (memory only, reset on every service start) |
|---|---|
| Config file: pins, port, auth token, backend, default motion values | Position (starts at 0) |
| Settings file `/var/lib/magloop/settings.json` (written atomically): speed, start speed, accel, fine speed, backlash, approach direction, invert, soft-limit on/off + Min/Max | "Zeroed" flag (starts false; soft limits inactive until set) |
| | Presets (start empty) |
| | Coil phase and last direction (backlash memory) |

Soft-limit values are kept because they are only useful if you zero at the same physical
reference each time. Because they are always inactive until **Set zero** in the current session,
a wrong position from before a reboot can never clamp a move. A settings file from an older
version that contains `position`/`presets` is ignored except for its `settings`. The older
`state_file:` config key is still accepted as an alias for `settings_file:`.

---

## API

Interactive docs are at `http://<pi>:8080/api/docs`. Positions are in half-steps (4096 per knob
turn), and positive means clockwise. With auth on, send `Authorization: Bearer <token>`, or add
`?token=<token>`.

| Method | Path | Body | Description |
|---|---|---|---|
| GET | `/api/health` | – | `{ok, version, backend, auth_required}` (no auth) |
| GET | `/api/status` | – | Full state (see below) |
| POST | `/api/jog` | `{"steps": 100}` | Relative move from the pending target → `{target, clamped}` |
| POST | `/api/goto` | `{"position": 5320}` | Absolute move → `{target, clamped}` |
| POST | `/api/stop` | – | Abort now and flush the queue |
| POST | `/api/hold` | `{"direction": 1, "speed": 80}` | Start or refresh a held jog. Repeat at least every 0.6 s |
| POST | `/api/release` | – | End a held jog (short deceleration) |
| POST | `/api/zero` | `{"position": 0}` | Set the current position and mark the session zeroed, which activates soft limits. Presets shift to keep their knob positions (409 while moving) |
| GET | `/api/presets` | – | List this session's presets (empty after every restart) |
| POST | `/api/presets` | `{"name": "40m FT8", "position": 5320?}` | Create (position defaults to current) → 201 |
| PATCH | `/api/presets/{id}` | `{"name"?, "position"?, "to_current"?}` | Rename or move |
| DELETE | `/api/presets/{id}` | – | Delete → 204 |
| POST | `/api/presets/{id}/goto` | – | Move to the preset |
| GET | `/api/settings` | – | Motion settings plus `steps_per_rev` |
| PATCH | `/api/settings` | any of `max_speed, start_speed, accel, fine_speed, backlash, approach_dir, invert, limits_enabled, min_steps, max_steps` | Validate and save (422 on bad values) |
| DELETE | `/api/settings` | – | Reset to the config defaults |

Status example:
```json
{"position": 5320, "zeroed": true, "limits_active": false, "target": 5320, "state": "idle", "busy": false, "holding": 0, "direction": 0,
 "speed": 0, "angle": 107.58, "target_angle": 107.58, "turns": 1.2988, "steps_per_rev": 4096,
 "coils_on": false, "backend": "gpio", "queue": 0, "last_error": null, "last_event": null,
 "settings": {"max_speed": 500, "...": "..."}, "presets": [{"id": "a1b2c3d4", "name": "40m FT8", "position": 5320}]}
```

**WebSocket** `ws://<pi>:8080/ws` (with auth on, add `?token=…`). The server pushes
`{"type":"state", ...status}` on connect, during moves (about 20 Hz) and after every change. The
client sends JSON commands:

```json
{"cmd":"jog","steps":10}      {"cmd":"goto","position":5320}   {"cmd":"stop"}
{"cmd":"hold","direction":-1,"speed":80}   {"cmd":"release"}   {"cmd":"zero","position":0}
{"cmd":"preset_go","id":"a1b2c3d4"}        {"cmd":"ping"}  → {"type":"pong"}
```
Errors come back as `{"type":"error","message":"..."}`. If the socket closes during a hold, the
server releases the hold.

Examples:
```bash
curl -X POST http://pi.local:8080/api/jog  -H 'Content-Type: application/json' -d '{"steps":-50}'
curl -X POST http://pi.local:8080/api/stop
python scripts/smoke_test.py http://pi.local:8080     # end-to-end check (moves ±200 steps!)
# add --fresh right after a restart to also check the not-zeroed start and the zero/limits logic
# (it presses Set zero at the current spot)
```

---

## Remote access

By default the app is meant for your **LAN**. **Don't port-forward it on your router.** Use one of
these instead:

- **Tailscale (easiest):** install it on the Pi (`curl -fsSL https://tailscale.com/install.sh | sh
  && sudo tailscale up`) and on your phone. Then open `http://<pi-tailscale-name>:8080/`. Traffic is
  encrypted and only your devices can reach it.
- **Cloudflare Tunnel + Cloudflare Access:** `cloudflared tunnel` to `http://localhost:8080`, with
  an Access policy (email login) in front. WebSockets work through the tunnel. You can then set
  `server.host: 127.0.0.1` so the app only listens locally.

For a second layer, set `auth.token` in the config. The UI asks for it once and stores it in the
browser. The token travels in plain text over plain HTTP, which is fine inside Tailscale or a
Cloudflare tunnel (both encrypt).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| **SIM** badge shows on the Pi | GPIO failed to start. Run `journalctl -u magloop`. Check that `python3-lgpio`/`python3-gpiozero` are installed. Set `gpio.backend: gpio` to make the failure fatal instead of falling back |
| `Permission denied` on /dev/gpiochip | The user isn't in `gpio` yet. Re-run the installer or `sudo usermod -aG gpio $USER`, then reboot |
| LEDs step but the motor only buzzes or vibrates | Too fast or wrong order. Lower Max speed (300) or Acceleration. Check IN1–IN4 order and the motor plug |
| Nothing at all, LEDs dark | Jumper missing, no 5 V on `+`, no GND, or wrong GPIO pins in the config |
| Turns the wrong way | Settings → Invert direction |
| Pi reboots or freezes when the motor starts | Weak PSU. Use an official PSU, or power the board from a separate 5 V supply with a common GND |
| Position drifts over time | Skipped steps. Lower speed and acceleration, check that the coupler isn't binding, then re-zero at your reference |
| Knob lags after reversing | Set Backlash (calibration step 6) |
| Receiver noise while tuning | Expected while it moves. Coils are off when idle. Add ferrites and keep the cable away from the feed |
| UI says Offline | The service is down (`systemctl status magloop`) or the proxy blocks WebSockets. The UI falls back to REST for jog and stop |
| Forgot the token | Edit `/etc/magloop/config.yaml`, then `sudo systemctl restart magloop` |
| Moves are clamped | Soft limits are on and you've zeroed. Adjust Min/Max or turn them off in Settings |
| Soft limits not stopping the motor | They're inactive until **Set zero** in the current session (the UI says "inactive until zeroed") |
| Presets gone, banner says Not zeroed | Expected after a reboot or service restart. Position and presets are per boot |

## Project layout
```
magloop/            Python package
  __main__.py       entry point: python -m magloop [--mock] [--port] [--config]
  app.py            FastAPI app: REST, WebSocket, static files, auth
  controller.py     motion engine: queue, ramp, half-step sequence, limits, backlash, presets
  backends.py       gpiozero backend + simulator, auto-detection
  store.py          atomic JSON settings file (motion settings only)
  config.py         YAML config + defaults + env overrides
  static/           index.html, app.css, app.js, favicon.svg (no build step)
systemd/magloop.service
install.sh / uninstall.sh
config.example.yaml
tests/              pytest (simulated motor + gpiozero MockFactory)
scripts/            smoke_test.py (HTTP + WS end-to-end), screenshot.py (Playwright)
docs/               UI screenshots (ui.png / ui-mobile.png not zeroed, ui-zeroed.png)
```

## Limitations
- There is no position feedback. Lost steps (from stalls or turning by hand) aren't detected, so
  re-zero at a reference mark. A limit switch or an AS5600 magnetic encoder could be added later.
- Steps are timed in Python on a non-real-time OS. Timing is smooth up to about 800 steps/s; above
  that the 28BYJ-48 tends to stall anyway.
- `steps_per_rev` 4096 is the nominal figure. The real gearbox is about 63.68:1 (about 4076 steps),
  which only affects the angle and turn display. Set 4076 if you want the dial angle exact over
  many turns.
- Position, zero and presets are deliberately per boot. A service restart (crash, update,
  `systemctl restart`) also clears them, not just a reboot. Re-zero after any restart.
- Soft limits only protect you if you zero at the same physical reference each session.
