# MagLoop Controller — ESP32-D Variant

Standalone microcontroller firmware for the **Alpha Antenna EmComm MagLoop**, using the exact same **28BYJ-48** stepper, **2PH64011A (ULN2003)** driver board, and **Web UI** as the Raspberry Pi version — with no OS, no SD card, and built-in **Hotspot (SoftAP) ↔ Home Wi-Fi (STA) provisioning** with automatic fallback.

---

## How Wi-Fi & Fallback Works

- **First boot (or field/portable use):** The ESP32 creates its own Wi-Fi hotspot:
  - **SSID:** `MagLoop-Tuner`
  - **Password:** `magloop123`
  - **URL:** `http://192.168.4.1/` (a captive-portal DNS redirect opens this automatically on most phones).
- **Connecting to your home/shack Wi-Fi:** Open **Settings → Wi-Fi** in the web UI, click **Scan**, pick your network, enter the password, and click **Connect & save**.
  - The ESP32 tests the new network in dual **`AP+STA`** mode *while keeping the hotspot alive*.
  - If it connects, it saves the credentials to NVS, shows you the new LAN IP and `http://magloop.local/`, and shuts down the hotspot 3.5 seconds later — **without rebooting**, so your current zero and presets are preserved.
  - If it fails (wrong password or out of range), it stays in hotspot mode and shows the error in the UI.
- **Automatic fallback on boot:** Whenever the ESP32 boots with saved Wi-Fi credentials, it tries up to **3 attempts (12 seconds total)**. If your router is off or you took the loop out to the field, it automatically falls back to the `MagLoop-Tuner` hotspot so you are never locked out.

> **Remote access without Tailscale on the ESP32:** When the ESP32 is on your home Wi-Fi, you can reach it remotely by running a **Tailscale Subnet Router** (`--advertise-routes=192.168.x.0/24`) or **WireGuard** on your router, NAS, or an always-on host on the same LAN. **Do not port-forward the ESP32 directly to the internet.**

---

## Parts

| Part | Notes |
|---|---|
| **ESP-32D** 38-pin USB-C DevKit | `ESP-32D` module (`CP2102` USB-UART). Pins printed `5V`, `GND`, `23`, `22`, `21`, `19` |
| Quality **5 V 2 A+** USB power supply (or 5 V UBEC/battery pack) | Powers both the ESP32 and the 5 V stepper |
| **470 µF – 1000 µF** electrolytic capacitor (≥ 10 V) | Across `5V` and `GND` near the driver to prevent Wi-Fi + motor brown-out resets |
| 28BYJ-48 stepper, **5 V** version | Unipolar, 1:64 gearbox |
| 2PH64011A (ULN2003) driver board | Same board that ships with the motor |
| 6 female-to-female jumper wires (or CAT5/6 shielded cable) | Keep runs 1–2 m away from the loop |
| 2–4 clip-on ferrites | For the control/power cable |
| Printed clamp, coupler, 9 mm spacers, M4×20 screws/nuts | From the `alpha-magloop-tuner` print project |

---

## Full Wiring

The ULN2003 driver inputs (`IN1`–`IN4`) work directly with the ESP32's **3.3 V** GPIO logic. The motor coils still require **5 V** on `+` (never connect `+` to the ESP32's `3V3` pin).

### Pin Mapping (38-pin ESP-32D USB-C Board)

Looking at the top of the board with the **antenna at the top** and **USB-C at the bottom**:
- **Left row** (top → bottom): `3V3, EN, VP, VN, 34, 35, 32, 33, 25, 26, 27, 14, 12, GND, 13, D2, D3, CMD, 5V`
- **Right row** (top → bottom): `GND, 23, 22, TX, RX, 21, GND, 19, 18, 5, 17, 16, 4, 0, 2, 15, D1, D0, CLK`

| 2PH64011A (ULN2003) | Printed on ESP-32D | Where on board | Notes |
|---|---|---|---|
| `IN1` | **`23`** | Upper-right row (below top `GND`) | Default in `src/config.h` (`PIN_IN1`) |
| `IN2` | **`22`** | Upper-right row (below `23`) | Default in `src/config.h` (`PIN_IN2`) |
| `IN3` | **`21`** | Upper-right row (below `RX`, above `GND`) | Default in `src/config.h` (`PIN_IN3`) |
| `IN4` | **`19`** | Upper-right row (just below `GND`) | Default in `src/config.h` (`PIN_IN4`) |
| `+` (5–12 V) | **`5V`** | Bottom-left (next to USB-C) | **5 V** rail (NOT `3V3`). Add 470–1000 µF cap `+` here |
| `−` | **`GND`** | Upper-right row (between `21` and `19`, or top-right) | Common ground. Add 470–1000 µF cap `−` here |
| Motor socket | White 5-pin plug from 28BYJ-48 | — | Keyed plug |
| `ON/OFF` jumper | **Leave fitted** | — | Removing it cuts motor power |

> **Why `23, 22, 21, 19`?** All four sit on the **upper half** of the right row (above the middle locking bar), next to `GND`, and they avoid boot/strapping pins (`0`, `2`, `5`, `12`, `15`), UART (`TX`, `RX`), and input-only pins (`VP`, `VN`, `34`, `35`), so the board always boots and flashes cleanly even with the ULN2003 connected. You can change them in [`src/config.h`](src/config.h).

### Wiring Diagram (Single 5 V USB Supply)

```
   USB-C 5V PSU ──► [ ESP-32D (38-pin) ]
                      │  23  (upper-right) ───────────────────────► IN1
                      │  22  (upper-right) ───────────────────────► IN2
                      │  21  (upper-right) ───────────────────────► IN3
                      │  19  (upper-right) ───────────────────────► IN4  [ON/OFF jumper fitted]
                      │  5V  (bottom-left) ──┬────────────────────► [+]  2PH64011A
                      │                      │  ┌───┐                    (ULN2003)
                      │                      └──┤ + │ 470–1000 µF        [motor] ═══► 28BYJ-48
                      │                      ┌──┤ - │ cap           LEDs A-D
                      │  GND (upper-right) ──┴──┴─────────────────► [−]
```

```mermaid
flowchart LR
  subgraph ESP[ESP-32D 38-pin]
    G23["23"]
    G22["22"]
    G21["21"]
    G19["19"]
    V5["5V"]
    GND["GND"]
  end
  subgraph Cap[Decoupling]
    C["470-1000 uF >=10V"]
  end
  subgraph Drv[2PH64011A ULN2003]
    IN1; IN2; IN3; IN4; PLUS["+"]; MINUS["-"]; SOCK[motor socket]
  end
  G23 --> IN1
  G22 --> IN2
  G21 --> IN3
  G19 --> IN4
  V5 --> C --> PLUS
  GND --> C --> MINUS
  SOCK --> M[28BYJ-48] -->|coupler 1:1| K[MagLoop tuning knob]
```

### Optional: Separate 5 V Motor Supply (Recommended for Field Batteries / Long Cables)
If you ever see `Brownout detector was triggered` on the serial monitor or the Wi-Fi drops when the motor starts:
1. Connect your external **5 V** supply `+` directly to ULN2003 `+` (and **not** to ESP-32D `5V`).
2. Connect the external supply `−` to ULN2003 `−` **and** to an ESP32 `GND` pin (common ground is required).
3. Keep the 470–1000 µF capacitor across `+` and `−` at the ULN2003 board.

### RF Notes
- Keep the ESP32 + ULN2003 **1–2 m away from the loop** inside a small (ideally metal) enclosure.
- Use twisted/shielded cable (e.g. CAT5/6) for `IN1`–`IN4`, `5V`, and `GND`, with **clip-on ferrites** on both ends.
- Coils are switched off automatically after every move so the stepper is silent on receive. Don't tune while transmitting at high power.

---

## Flashing the Firmware

### Option A: PlatformIO (Recommended)

1. Install **PlatformIO Core** (requires Python 3.9+):
   ```bash
   pip install platformio
   ```
   *(Or install the **PlatformIO IDE** extension in VS Code and open the `esp32/` folder.)*

2. Connect your ESP-32D over USB-C (make sure you use a **data** USB-C cable, not a charge-only cable; this board uses a **Silicon Labs CP2102** USB-to-UART chip, so install the CP210x driver if your OS doesn't recognize the COM port).

3. Optional: review [`src/config.h`](src/config.h) if you want to change the default hotspot password (`magloop123`), GPIO pins, or set an `AUTH_TOKEN`.

4. Build and flash from the `esp32/` directory:
   ```bash
   cd esp32
   pio run -t upload
   ```
   > PlatformIO automatically runs [`scripts/embed_web.py`](scripts/embed_web.py) before compiling, which gzips `../rpi/magloop/static/` into `src/web_assets.h`.

5. Open the serial monitor (`115200` baud) to verify boot and see the IP:
   ```bash
   pio device monitor
   ```
   > **If upload stalls at `Connecting........_____.....`:** Hold the **`Boot`** button (next to the USB-C port) until `Writing at 0x...` starts, then release it.

### Option B: Arduino IDE

1. **Install ESP32 Board Support:**
   - Open **Arduino IDE** → **Settings / Preferences**.
   - Under *Additional boards manager URLs*, add:
     ```
     https://espressif.github.io/arduino-esp32/package_esp32_index.json
     ```
   - Open **Tools → Board → Boards Manager…**, search for **`esp32`**, and install **esp32 by Espressif Systems** (v3.x recommended).

2. **Install Required Libraries:**
   - Open **Tools → Manage Libraries…** (Library Manager) and install:
     - **`AsyncTCP`** by **ESP32Async**
     - **`ESPAsyncWebServer`** by **ESP32Async**
     - **`ArduinoJson`** by **Benoit Blanchon** (v7.x)

3. **Open the Sketch:**
   - Open [`esp32.ino`](esp32.ino) in Arduino IDE (`esp32/esp32.ino`).
   - *(Optional)* Edit [`src/config.h`](src/config.h) (open it from the tabs or a text editor) if you want to change the default hotspot password (`magloop123`), pins, or `AUTH_TOKEN`.
   - *(Note: `src/web_assets.h` is already pre-generated. Only re-run `python esp32/scripts/embed_web.py` if you edit files in `rpi/magloop/static/`.)*

4. **Select Board & Port:**
   - **Tools → Board → esp32 → ESP32 Dev Module**
   - Connect your ESP-32D over USB-C using a **data** USB-C cable (this board uses a **Silicon Labs CP2102** chip; install the CP210x driver if no COM port appears).
   - **Tools → Port** → select your ESP-32D port (e.g. `COM3` on Windows, `/dev/ttyUSB0` on Linux, `/dev/cu.usbserial-*` on macOS).

5. **Upload & Verify:**
   - Click **Upload** (`→`).
   - **If upload stalls at `Connecting........_____.....`:** Hold the **`Boot`** button (next to the USB-C port) until `Writing at 0x...` starts, then release it.
   - Open **Tools → Serial Monitor** at **`115200`** baud and press **`EN`** if needed — you should see `Ready. IP: 192.168.4.1`.

### Option C: Flashing a Pre-Built Binary with `esptool`

If you built `.pio/build/esp32dev/firmware.bin` on another machine and want to flash with `esptool`:
```bash
pip install esptool
esptool.py --chip esp32 --port COM3 --baud 921600 write_flash -z \
  0x1000  .pio/build/esp32dev/bootloader.bin \
  0x8000  .pio/build/esp32dev/partitions.bin \
  0x10000 .pio/build/esp32dev/firmware.bin
```
*(Replace `COM3` with `/dev/ttyUSB0` on Linux or `/dev/cu.usbserial-*` on macOS.)*

---

## First-Run Checklist

1. Power on the ESP32-D.
2. On your phone or laptop, connect to the **`MagLoop-Tuner`** Wi-Fi network (password: `magloop123`).
3. Open **`http://192.168.4.1/`** in a browser.
4. *(Optional)* Open **Settings → Wi-Fi** to scan and connect to your home/shack Wi-Fi.
5. Tap **Fine ›** and hold **Coarse »** with the coupler off to verify smooth rotation and LED sequencing, then follow the calibration steps in [`../rpi/README.md`](../rpi/README.md#first-run-and-calibration).

---

## Project Layout (`esp32/`)

```
esp32/
  esp32.ino             Arduino IDE sketch entry point
  platformio.ini        PlatformIO build config (esp32dev, Arduino, AsyncWebServer, ArduinoJson)
  scripts/
    embed_web.py        Pre-build script: gzips ../rpi/magloop/static/ -> src/web_assets.h
  src/
    config.h            Pins, AP/mDNS defaults, timeouts, default motion settings
    stepper.h/.cpp      FreeRTOS-task stepper engine, ramp, backlash, soft limits, NVS settings
    wifi_mgr.h/.cpp     Boot STA->AP fallback, live AP_STA testing, async scan, captive DNS, mDNS
    web_server.h/.cpp   AsyncWebServer REST API, /ws WebSocket, gzipped static UI
    main.cpp            PlatformIO entry point (#ifdef PLATFORMIO)
    web_assets.h        Auto-generated gzipped UI assets
  README.md             This file
```
