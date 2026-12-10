#include "wifi_mgr.h"
#include "config.h"

#include <ESPmDNS.h>
#include <Preferences.h>
#include <WiFi.h>
#include <vector>

void WifiManager::begin() {
    _apSsid = AP_SSID_PREFIX;
    WiFi.persistent(false);
    WiFi.setAutoReconnect(true);

    loadCredentials();

    if (_savedSsid.length() > 0) {
        if (tryStaBlocking(_savedSsid, _savedPass)) {
            _mode = WifiModeState::STA;
            _connectState = "connected";
            _mdnsRunning = MDNS.begin(MDNS_HOSTNAME);
            return;
        }
        _lastError = String("Could not connect to '") + _savedSsid + "' — started hotspot.";
    }

    startAP();
}

bool WifiManager::tryStaBlocking(const String &ssid, const String &pass) {
    WiFi.mode(WIFI_STA);
    for (int attempt = 1; attempt <= WIFI_STA_MAX_ATTEMPTS; ++attempt) {
        WiFi.disconnect(false);
        WiFi.begin(ssid.c_str(), pass.c_str());
        uint32_t start = millis();
        while (millis() - start < WIFI_STA_ATTEMPT_MS) {
            if (WiFi.status() == WL_CONNECTED) {
                return true;
            }
            delay(100);
        }
    }
    WiFi.disconnect(true);
    return false;
}

void WifiManager::startAP() {
    IPAddress apIp(AP_IP_ADDR);
    IPAddress mask(255, 255, 255, 0);

    WiFi.mode(WIFI_AP);
    WiFi.softAPConfig(apIp, apIp, mask);
    if (strlen(AP_PASSWORD) >= 8) {
        WiFi.softAP(_apSsid.c_str(), AP_PASSWORD);
    } else {
        WiFi.softAP(_apSsid.c_str());
    }

    _dns.setErrorReplyCode(DNSReplyCode::NoError);
    _dns.start(53, "*", apIp);
    _dnsRunning = true;
    _mode = WifiModeState::AP;
}

void WifiManager::stopAP() {
    if (_dnsRunning) {
        _dns.stop();
        _dnsRunning = false;
    }
    WiFi.softAPdisconnect(true);
}

void WifiManager::startConnect(const String &ssid, const String &pass) {
    _pendingSsid = ssid;
    _pendingPass = pass;
    _lastError = "";
    _connectState = "connecting";
    _apShutdownAtMs = 0;

    if (_mode == WifiModeState::AP || _mode == WifiModeState::AP_STA) {
        WiFi.mode(WIFI_AP_STA);
        _mode = WifiModeState::AP_STA;
    } else {
        WiFi.mode(WIFI_STA);
        _mode = WifiModeState::STA;
    }

    WiFi.begin(_pendingSsid.c_str(), _pendingPass.c_str());
    _connectDeadlineMs = millis() + (WIFI_STA_MAX_ATTEMPTS * WIFI_STA_ATTEMPT_MS);
}

void WifiManager::forget() {
    clearCredentials();
    _savedSsid = "";
    _savedPass = "";
    _pendingSsid = "";
    _pendingPass = "";
    _connectState = "idle";
    _lastError = "";
    _apShutdownAtMs = 0;

    if (_mdnsRunning) {
        MDNS.end();
        _mdnsRunning = false;
    }
    WiFi.disconnect(true);
    startAP();
}

void WifiManager::loop() {
    if (_dnsRunning) {
        _dns.processNextRequest();
    }

    if (_connectState == "connecting") {
        if (WiFi.status() == WL_CONNECTED) {
            saveCredentials(_pendingSsid, _pendingPass);
            _savedSsid = _pendingSsid;
            _savedPass = _pendingPass;
            _connectState = "connected";
            _lastError = "";
            if (!_mdnsRunning) {
                _mdnsRunning = MDNS.begin(MDNS_HOSTNAME);
            }
            if (_mode == WifiModeState::AP_STA) {
                _apShutdownAtMs = millis() + WIFI_AP_SHUTDOWN_DELAY_MS;
            }
        } else if (static_cast<int32_t>(millis() - _connectDeadlineMs) >= 0) {
            WiFi.disconnect(false);
            _connectState = "failed";
            _lastError = String("Could not connect to '") + _pendingSsid + "' (check SSID/password or range).";
            if (_mode == WifiModeState::AP_STA) {
                WiFi.mode(WIFI_AP);
                _mode = WifiModeState::AP;
            } else if (_mode == WifiModeState::STA) {
                startAP();
            }
        }
    }

    if (_apShutdownAtMs > 0 && static_cast<int32_t>(millis() - _apShutdownAtMs) >= 0) {
        _apShutdownAtMs = 0;
        stopAP();
        WiFi.mode(WIFI_STA);
        _mode = WifiModeState::STA;
    }
}

String WifiManager::currentIp() const {
    if (_mode == WifiModeState::STA || (_mode == WifiModeState::AP_STA && WiFi.status() == WL_CONNECTED)) {
        return WiFi.localIP().toString();
    }
    return WiFi.softAPIP().toString();
}

void WifiManager::writeStatus(JsonObject doc) const {
    const char *modeStr = "ap";
    if (_mode == WifiModeState::STA) modeStr = "sta";
    else if (_mode == WifiModeState::AP_STA) modeStr = "ap_sta";

    doc["mode"] = modeStr;
    doc["ap_ssid"] = _apSsid;
    doc["ssid"] = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : _apSsid;
    doc["saved_ssid"] = _savedSsid;
    doc["pending_ssid"] = _pendingSsid;
    doc["ip"] = currentIp();
    doc["mdns"] = String(MDNS_HOSTNAME) + ".local";
    doc["connect_state"] = _connectState;
    if (WiFi.status() == WL_CONNECTED) {
        doc["rssi"] = WiFi.RSSI();
    }
    if (_lastError.length()) {
        doc["last_error"] = _lastError;
    } else {
        doc["last_error"] = nullptr;
    }
}

void WifiManager::writeScan(JsonDocument &doc) {
    int n = WiFi.scanComplete();
    if (n == WIFI_SCAN_FAILED) {
        // ESP32 requires the STA interface to be enabled in order to scan
        if (_mode == WifiModeState::AP) {
            WiFi.mode(WIFI_AP_STA);
        }
        int started = WiFi.scanNetworks(true);
        doc["scanning"] = (started == WIFI_SCAN_RUNNING || started >= 0);
        if (started == WIFI_SCAN_FAILED) {
            doc["networks"].to<JsonArray>();
        }
        return;
    }
    if (n == WIFI_SCAN_RUNNING) {
        doc["scanning"] = true;
        return;
    }

    doc["scanning"] = false;
    JsonArray arr = doc["networks"].to<JsonArray>();
    struct Net { String ssid; int32_t rssi; bool open; };
    std::vector<Net> nets;

    for (int i = 0; i < n; ++i) {
        String s = WiFi.SSID(i);
        if (s.length() == 0) continue;
        int32_t rssi = WiFi.RSSI(i);
        bool open = (WiFi.encryptionType(i) == WIFI_AUTH_OPEN);
        bool found = false;
        for (auto &existing : nets) {
            if (existing.ssid == s) {
                if (rssi > existing.rssi) existing.rssi = rssi;
                found = true;
                break;
            }
        }
        if (!found) nets.push_back(Net{s, rssi, open});
    }
    WiFi.scanDelete();

    if (_mode == WifiModeState::AP && _connectState != "connecting") {
        WiFi.mode(WIFI_AP);
    }

    for (const auto &net : nets) {
        JsonObject o = arr.add<JsonObject>();
        o["ssid"] = net.ssid;
        o["rssi"] = net.rssi;
        o["open"] = net.open;
    }
}

void WifiManager::loadCredentials() {
    Preferences prefs;
    if (!prefs.begin("wifi", true)) return;
    _savedSsid = prefs.getString("ssid", "");
    _savedPass = prefs.getString("pass", "");
    prefs.end();
}

void WifiManager::saveCredentials(const String &ssid, const String &pass) {
    Preferences prefs;
    if (!prefs.begin("wifi", false)) return;
    prefs.putString("ssid", ssid);
    prefs.putString("pass", pass);
    prefs.end();
}

void WifiManager::clearCredentials() {
    Preferences prefs;
    if (!prefs.begin("wifi", false)) return;
    prefs.clear();
    prefs.end();
}
