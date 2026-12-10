#pragma once

// Firmware version (shown in /api/health)
#define MAGLOOP_VERSION "0.1.0-esp32"

// ---------------------------------------------------------------------------
// Stepper GPIO pins (ESP32-D -> 2PH64011A / ULN2003 IN1..IN4)
// Avoid strapping pins (0, 2, 12, 15) and input-only pins (34..39).
// ---------------------------------------------------------------------------
#define PIN_IN1 23
#define PIN_IN2 22
#define PIN_IN3 21
#define PIN_IN4 19

// ---------------------------------------------------------------------------
// Wi-Fi & Captive Portal Defaults
// ---------------------------------------------------------------------------
#define AP_SSID_PREFIX    "MagLoop-Tuner"   // Suffix with last 4 hex of MAC if desired, or fixed
#define AP_PASSWORD       "magloop123"      // Min 8 chars for WPA2; "" for open AP
#define AP_IP_ADDR        192, 168, 4, 1
#define MDNS_HOSTNAME     "magloop"         // http://magloop.local/ when in STA mode

// Number of STA connection attempts on boot (and timeout per attempt in ms)
#define WIFI_STA_MAX_ATTEMPTS   3
#define WIFI_STA_ATTEMPT_MS     4000
// Time to keep SoftAP alive after a successful live STA switch so the UI receives the new IP
#define WIFI_AP_SHUTDOWN_DELAY_MS 3500

// ---------------------------------------------------------------------------
// Optional HTTP / WebSocket Auth Token (empty = no auth, trusted LAN / AP)
// ---------------------------------------------------------------------------
#define AUTH_TOKEN ""

// ---------------------------------------------------------------------------
// Default Motion Settings (matching rpi/config.example.yaml)
// ---------------------------------------------------------------------------
#define DEFAULT_STEPS_PER_REV   4096
#define DEFAULT_MAX_SPEED       500.0f
#define DEFAULT_START_SPEED     150.0f
#define DEFAULT_ACCEL           1500.0f
#define DEFAULT_FINE_SPEED      80.0f
#define DEFAULT_BACKLASH        0
#define DEFAULT_APPROACH_DIR    1
#define DEFAULT_INVERT          false
#define DEFAULT_LIMITS_ENABLED  false
#define DEFAULT_MIN_STEPS       0
#define DEFAULT_MAX_STEPS       40960
#define DEFAULT_HOLD_TIMEOUT_MS 600
