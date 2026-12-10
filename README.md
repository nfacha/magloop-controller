# MagLoop Controller

Remote tuning controller for the **Alpha Antenna EmComm MagLoop**. A **28BYJ-48** (5 V) stepper motor driven through a **2PH64011A (ULN2003)** board turns the tuning knob 1:1 via a 3D-printed coupler, controlled from any phone or laptop browser over a single-page, offline-capable Web UI.

This repository contains two hardware implementations sharing the **same Web UI, motion model, and API**, plus all **3D-printable STL models** for the tuner clamp, coupler, and controller enclosures.

![MagLoop Controller Web UI](rpi/docs/ui.png)

---

## Choose Your Controller

| | Raspberry Pi (`rpi/`) | ESP32-D (`esp32/`) |
|---|---|---|
| **Hardware** | Raspberry Pi 3B/3B+, 4, 5, or Zero 2 W | 38-pin ESP-32D USB-C DevKit (`CP2102`) |
| **OS / Runtime** | Raspberry Pi OS Bookworm · Python (FastAPI + `gpiozero`/`lgpio`) | Bare-metal Arduino / FreeRTOS firmware (no OS, no SD card) |
| **Wi-Fi / Network** | Existing Pi LAN / Wi-Fi | Built-in `MagLoop-Tuner` Hotspot ↔ Home Wi-Fi with auto-fallback & captive portal |
| **Settings Storage** | `/var/lib/magloop/settings.json` + `/etc/magloop/config.yaml` | ESP32 NVS (Non-Volatile Storage) |
| **Remote Access** | Tailscale or Cloudflare Tunnel directly on the Pi | Tailscale Subnet Router / WireGuard on your LAN |
| **Laptop Simulation** | Built-in `--mock` mode (`python -m magloop --mock`) | — |
| **Full Guide** | [**`rpi/README.md`**](rpi/README.md) | [**`esp32/README.md`**](esp32/README.md) |

---

## Shared Features

Both the Raspberry Pi service and the ESP32 firmware implement the same core behavior:

- **Offline Web UI** (served from [`rpi/magloop/static/`](rpi/magloop/static/) and embedded into [`esp32/src/web_assets.h`](esp32/src/web_assets.h)):
  - Live rotary dial showing knob angle, turns, and absolute step count.
  - Fine (**‹ ›**) and coarse (**« »**) tap or press-and-hold jog with dead-man timeout, selectable step sizes (`1`, `10`, `100`, `1 turn`), mouse-wheel jog, **Go to step**, and keyboard shortcuts.
  - Instant **STOP** button that aborts motion and clears the queue.
- **RF-Quiet Motion Engine:**
  - Half-step drive (`4096` steps per turn, ~0.09° per step) with smooth acceleration/deceleration ramps.
  - **Coils are switched off after every move**, keeping the motor cool and preventing stepper noise in your receiver while idle.
  - Configurable **backlash compensation** with a consistent approach direction for **Go to** and presets, plus optional **soft limits**.
- **Per-Boot Position & Presets:**
  - Because the knob can be turned by hand when powered off, every boot/restart starts at step `0`, **Not zeroed**, with an empty preset list and soft limits inactive until you press **Set zero**.
  - Only motion settings (speed, acceleration, backlash, direction invert, soft-limit bounds) are persisted across reboots.
- **REST API & WebSocket:**
  - JSON endpoints under `/api/*` and real-time state updates over `/ws`, with optional token authentication.

---

## 3D-Printed Parts (`models/`)

All printable STLs are in [`models/`](models/):

| Folder | Contents | Preview |
|---|---|---|
| [`models/`](models/) | Tuner clamp, coupler, and holddown parts (`clamp-v3-1x.stl`, `clamp-jaw-2x.stl`, `clamp-v3-collar-cap-1x.stl`, `clamp-v3-rod-block-1x.stl`, `g3-hub-v2-1x.stl`, `g3-cup-1x.stl`, `holddown-band-1x.stl`, `holddown-crossbar-1x.stl`) | — |
| [`models/rpi/`](models/rpi/) | Raspberry Pi enclosure (`pi-case-body.stl`, `pi-case-lid.stl`, `pi-case-cable-gate.stl`) | ![Raspberry Pi case render](models/render/rpi-render.png) |
| [`models/esp32/`](models/esp32/) | ESP32-D enclosure (`esp32-case-body.stl`, `esp32-case-lid.stl`, `esp32-case-cable-gate.stl`, `esp32-case-keeper.stl`, `esp32-case-short-board-spacer.stl`) | ![ESP32 case render](models/render/esp-render.png) |

---

## Repository Layout

```text
magloop-controller/
├── rpi/                  Raspberry Pi Python service, systemd unit, tests, and Web UI source
│   ├── magloop/          FastAPI app, motion controller, GPIO/mock backends, static/ Web UI
│   ├── scripts/          End-to-end smoke test and screenshot script
│   ├── tests/            pytest unit & API tests
│   ├── docs/             Web UI screenshots
│   ├── install.sh        Pi installer (sets up venv, config, and magloop.service)
│   └── README.md         Pi wiring, install, calibration, API reference, troubleshooting
├── esp32/                ESP32-D standalone firmware (PlatformIO & Arduino IDE)
│   ├── src/              Stepper engine, Wi-Fi/AP+STA manager, AsyncWebServer, config.h
│   ├── scripts/          embed_web.py (gzips ../rpi/magloop/static/ -> src/web_assets.h)
│   ├── esp32.ino         Arduino IDE sketch entry point
│   ├── platformio.ini    PlatformIO build configuration
│   └── README.md         ESP32 wiring, decoupling/RF notes, flashing, Wi-Fi setup
├── models/               3D-printable STL files for clamp, coupler, and enclosures
│   ├── rpi/              Raspberry Pi case STLs
│   ├── esp32/            ESP32-D case STLs
│   └── render/           Case renders (rpi-render.png, esp-render.png)
└── README.md             This overview
```

---

## Getting Started

- **Building with a Raspberry Pi (or trying the simulated UI on a laptop):** see [`rpi/README.md`](rpi/README.md) for parts, GPIO wiring, `install.sh`, `--mock` mode, calibration, API docs, and troubleshooting.
- **Building with an ESP32-D:** see [`esp32/README.md`](esp32/README.md) for pin mapping, 5 V decoupling/RF notes, flashing via PlatformIO / Arduino IDE / `esptool`, and Wi-Fi hotspot provisioning.
