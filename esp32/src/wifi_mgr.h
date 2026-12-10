#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DNSServer.h>

enum class WifiModeState {
    AP,
    STA,
    AP_STA,
};

class WifiManager {
public:
    void begin();
    void loop();

    void startConnect(const String &ssid, const String &pass);
    void forget();

    void writeStatus(JsonObject doc) const;
    void writeScan(JsonDocument &doc);

    bool isApActive() const { return _mode == WifiModeState::AP || _mode == WifiModeState::AP_STA; }
    String currentIp() const;

private:
    void startAP();
    void stopAP();
    void loadCredentials();
    void saveCredentials(const String &ssid, const String &pass);
    void clearCredentials();
    bool tryStaBlocking(const String &ssid, const String &pass);

    WifiModeState _mode = WifiModeState::AP;
    DNSServer _dns;
    bool _dnsRunning = false;
    bool _mdnsRunning = false;

    String _apSsid;
    String _savedSsid;
    String _savedPass;

    String _connectState = "idle"; // idle | connecting | connected | failed
    String _pendingSsid;
    String _pendingPass;
    String _lastError;

    uint32_t _connectDeadlineMs = 0;
    uint32_t _apShutdownAtMs = 0;
};
