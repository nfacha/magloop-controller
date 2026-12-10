#pragma once

#include "stepper.h"
#include "wifi_mgr.h"

#include <ESPAsyncWebServer.h>

class MagloopWebServer {
public:
    MagloopWebServer(StepperController &ctl, WifiManager &wifi);

    void begin();
    void loop();

private:
    bool checkAuth(AsyncWebServerRequest *request) const;
    void sendJson(AsyncWebServerRequest *request, int code, const JsonDocument &doc);
    void sendError(AsyncWebServerRequest *request, int code, const String &detail);
    void sendGzAsset(AsyncWebServerRequest *request, const char *mime, const uint8_t *data, size_t len, const char *cache);

    void handleWsEvent(AsyncWebSocket *server, AsyncWebSocketClient *client,
                       AwsEventType type, void *arg, uint8_t *data, size_t len);
    void handleWsMessage(AsyncWebSocketClient *client, const uint8_t *data, size_t len);

    StepperController &_ctl;
    WifiManager &_wifi;
    AsyncWebServer _server{80};
    AsyncWebSocket _ws{"/ws"};
    uint32_t _holdClientId = 0;
};
