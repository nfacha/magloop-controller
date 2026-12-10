#include "web_server.h"
#include "config.h"
#include "web_assets.h"

#include <ArduinoJson.h>

namespace {

void collectBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index, size_t total) {
    if (index == 0) {
        request->_tempObject = new String();
        static_cast<String *>(request->_tempObject)->reserve(total < 2048 ? total : 2048);
    }
    if (request->_tempObject && total <= 4096) {
        static_cast<String *>(request->_tempObject)->concat(reinterpret_cast<const char *>(data), len);
    }
}

bool takeJsonBody(AsyncWebServerRequest *request, JsonDocument &doc) {
    String *raw = static_cast<String *>(request->_tempObject);
    request->_tempObject = nullptr;
    if (!raw) return false;
    DeserializationError err = deserializeJson(doc, *raw);
    delete raw;
    return !err;
}

} // namespace

MagloopWebServer::MagloopWebServer(StepperController &ctl, WifiManager &wifi)
    : _ctl(ctl), _wifi(wifi) {}

bool MagloopWebServer::checkAuth(AsyncWebServerRequest *request) const {
    if (strlen(AUTH_TOKEN) == 0) return true;
    String provided;
    if (request->hasHeader("Authorization")) {
        String h = request->header("Authorization");
        if (h.startsWith("Bearer ") || h.startsWith("bearer ")) {
            provided = h.substring(7);
            provided.trim();
        }
    }
    if (provided.isEmpty() && request->hasHeader("X-Magloop-Token")) {
        provided = request->header("X-Magloop-Token");
    }
    if (provided.isEmpty() && request->hasParam("token")) {
        provided = request->getParam("token")->value();
    }
    return provided == AUTH_TOKEN;
}

void MagloopWebServer::sendJson(AsyncWebServerRequest *request, int code, const JsonDocument &doc) {
    String out;
    serializeJson(doc, out);
    request->send(code, "application/json", out);
}

void MagloopWebServer::sendError(AsyncWebServerRequest *request, int code, const String &detail) {
    JsonDocument doc;
    doc["detail"] = detail;
    sendJson(request, code, doc);
}

void MagloopWebServer::sendGzAsset(AsyncWebServerRequest *request, const char *mime,
                                   const uint8_t *data, size_t len, const char *cache) {
    AsyncWebServerResponse *resp = request->beginResponse(200, mime, data, len);
    resp->addHeader("Content-Encoding", "gzip");
    if (cache) resp->addHeader("Cache-Control", cache);
    request->send(resp);
}

void MagloopWebServer::begin() {
    _ws.onEvent([this](AsyncWebSocket *server, AsyncWebSocketClient *client,
                       AwsEventType type, void *arg, uint8_t *data, size_t len) {
        handleWsEvent(server, client, type, arg, data, len);
    });
    _server.addHandler(&_ws);

    // Static UI (gzipped in PROGMEM)
    _server.on("/", HTTP_GET, [this](AsyncWebServerRequest *r) {
        sendGzAsset(r, "text/html; charset=utf-8", WEB_INDEX_HTML_GZ, WEB_INDEX_HTML_GZ_LEN, "no-cache");
    });
    _server.on("/static/app.css", HTTP_GET, [this](AsyncWebServerRequest *r) {
        sendGzAsset(r, "text/css; charset=utf-8", WEB_APP_CSS_GZ, WEB_APP_CSS_GZ_LEN, "public, max-age=3600");
    });
    _server.on("/static/app.js", HTTP_GET, [this](AsyncWebServerRequest *r) {
        sendGzAsset(r, "application/javascript; charset=utf-8", WEB_APP_JS_GZ, WEB_APP_JS_GZ_LEN, "public, max-age=3600");
    });
    _server.on("/static/favicon.svg", HTTP_GET, [this](AsyncWebServerRequest *r) {
        sendGzAsset(r, "image/svg+xml", WEB_FAVICON_SVG_GZ, WEB_FAVICON_SVG_GZ_LEN, "public, max-age=3600");
    });

    // Health (unauthenticated)
    _server.on("/api/health", HTTP_GET, [this](AsyncWebServerRequest *r) {
        JsonDocument doc;
        doc["ok"] = true;
        doc["version"] = MAGLOOP_VERSION;
        doc["backend"] = "esp32";
        doc["auth_required"] = (strlen(AUTH_TOKEN) > 0);
        sendJson(r, 200, doc);
    });

    // Status
    _server.on("/api/status", HTTP_GET, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument doc;
        _ctl.writeSnapshot(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    // Motion commands
    _server.on("/api/jog", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || body["steps"].isNull()) return sendError(r, 422, "missing steps");
        int32_t tgt = 0;
        bool clamped = false;
        _ctl.jog(body["steps"].as<int32_t>(), tgt, clamped);
        JsonDocument doc;
        doc["target"] = tgt;
        doc["clamped"] = clamped;
        sendJson(r, 200, doc);
    }, nullptr, collectBody);

    _server.on("/api/goto", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || body["position"].isNull()) return sendError(r, 422, "missing position");
        int32_t tgt = 0;
        bool clamped = false;
        _ctl.gotoPos(body["position"].as<int32_t>(), tgt, clamped);
        JsonDocument doc;
        doc["target"] = tgt;
        doc["clamped"] = clamped;
        sendJson(r, 200, doc);
    }, nullptr, collectBody);

    _server.on("/api/stop", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        _ctl.stop();
        JsonDocument doc;
        _ctl.writeSnapshot(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    _server.on("/api/hold", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || body["direction"].isNull()) return sendError(r, 422, "missing direction");
        bool hasSpeed = !body["speed"].isNull();
        float speed = hasSpeed ? body["speed"].as<float>() : 0.0f;
        int32_t holding = 0;
        bool atLimit = false;
        _ctl.hold(body["direction"].as<int32_t>(), speed, hasSpeed, holding, atLimit);
        JsonDocument doc;
        doc["holding"] = holding;
        if (atLimit) doc["at_limit"] = true;
        sendJson(r, 200, doc);
    }, nullptr, collectBody);

    _server.on("/api/release", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        _ctl.releaseHold();
        JsonDocument doc;
        _ctl.writeSnapshot(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    _server.on("/api/zero", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        int32_t val = 0;
        if (takeJsonBody(r, body) && !body["position"].isNull()) {
            val = body["position"].as<int32_t>();
        }
        String err;
        if (!_ctl.setZero(val, err)) return sendError(r, 409, err);
        JsonDocument doc;
        _ctl.writeSnapshot(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    }, nullptr, collectBody);

    // Presets
    _server.on("/api/presets", HTTP_GET, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument doc;
        _ctl.writePresets(doc.to<JsonArray>());
        sendJson(r, 200, doc);
    });

    _server.on("/api/presets", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || body["name"].isNull()) return sendError(r, 422, "missing name");
        Preset out;
        String err;
        bool hasPos = !body["position"].isNull();
        int32_t pos = hasPos ? body["position"].as<int32_t>() : 0;
        if (!_ctl.addPreset(body["name"].as<String>(), hasPos, pos, out, err)) {
            return sendError(r, 422, err);
        }
        JsonDocument doc;
        doc["id"] = out.id;
        doc["name"] = out.name;
        doc["position"] = out.position;
        sendJson(r, 201, doc);
    }, nullptr, collectBody);

    // Settings
    _server.on("/api/settings", HTTP_GET, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument doc;
        _ctl.writeSettings(doc.to<JsonObject>());
        doc["steps_per_rev"] = DEFAULT_STEPS_PER_REV;
        sendJson(r, 200, doc);
    });

    _server.on("/api/settings", HTTP_PATCH, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || !body.is<JsonObject>()) return sendError(r, 422, "invalid JSON");
        MotionSettings out;
        String err;
        if (!_ctl.updateSettings(body.as<JsonObjectConst>(), out, err)) {
            return sendError(r, 422, err);
        }
        JsonDocument doc;
        _ctl.writeSettings(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    }, nullptr, collectBody);

    _server.on("/api/settings", HTTP_DELETE, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        _ctl.resetSettings();
        JsonDocument doc;
        _ctl.writeSettings(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    // Wi-Fi provisioning
    _server.on("/api/wifi", HTTP_GET, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument doc;
        _wifi.writeStatus(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    _server.on("/api/wifi/scan", HTTP_GET, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument doc;
        _wifi.writeScan(doc);
        sendJson(r, 200, doc);
    });

    _server.on("/api/wifi", HTTP_POST, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        JsonDocument body;
        if (!takeJsonBody(r, body) || body["ssid"].isNull()) return sendError(r, 422, "missing ssid");
        String ssid = body["ssid"].as<String>();
        ssid.trim();
        if (ssid.isEmpty() || ssid.length() > 32) return sendError(r, 422, "invalid ssid");
        String pass = body["password"] | "";
        _wifi.startConnect(ssid, pass);
        JsonDocument doc;
        _wifi.writeStatus(doc.to<JsonObject>());
        sendJson(r, 202, doc);
    }, nullptr, collectBody);

    _server.on("/api/wifi", HTTP_DELETE, [this](AsyncWebServerRequest *r) {
        if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
        _wifi.forget();
        JsonDocument doc;
        _wifi.writeStatus(doc.to<JsonObject>());
        sendJson(r, 200, doc);
    });

    // Collect request bodies for dynamic routes (PATCH /api/presets/<id>)
    _server.onRequestBody(collectBody);

    // Dynamic preset routes + captive portal fallback
    _server.onNotFound([this](AsyncWebServerRequest *r) {
        const String &url = r->url();
        if (url.startsWith("/api/presets/")) {
            String rest = url.substring(13); // after "/api/presets/"
            if (r->method() == HTTP_POST && rest.endsWith("/goto")) {
                if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
                String id = rest.substring(0, rest.length() - 5);
                int32_t tgt = 0;
                bool clamped = false;
                if (!_ctl.gotoPreset(id, tgt, clamped)) return sendError(r, 404, "preset not found");
                JsonDocument doc;
                doc["target"] = tgt;
                doc["clamped"] = clamped;
                return sendJson(r, 200, doc);
            }
            if (rest.indexOf('/') == -1 && rest.length() > 0) {
                if (!checkAuth(r)) return sendError(r, 401, "invalid or missing token");
                if (r->method() == HTTP_PATCH) {
                    JsonDocument body;
                    if (!takeJsonBody(r, body)) return sendError(r, 422, "invalid JSON");
                    bool hasName = !body["name"].isNull();
                    String name = hasName ? body["name"].as<String>() : "";
                    bool hasPos = !body["position"].isNull();
                    int32_t pos = hasPos ? body["position"].as<int32_t>() : 0;
                    bool toCur = body["to_current"] | false;

                    Preset out;
                    String err;
                    if (!_ctl.updatePreset(rest, hasName, name, hasPos, pos, toCur, out, err)) {
                        return sendError(r, err == "not_found" ? 404 : 422, err);
                    }
                    JsonDocument doc;
                    doc["id"] = out.id;
                    doc["name"] = out.name;
                    doc["position"] = out.position;
                    return sendJson(r, 200, doc);
                }
                if (r->method() == HTTP_DELETE) {
                    if (!_ctl.deletePreset(rest)) return sendError(r, 404, "preset not found");
                    return r->send(204);
                }
            }
        }
        if (_wifi.isApActive() && !url.startsWith("/api/")) {
            r->redirect(String("http://") + _wifi.currentIp() + "/");
            return;
        }
        sendError(r, 404, "not found");
    });

    _server.begin();
}

void MagloopWebServer::loop() {
    _ws.cleanupClients();
    JsonDocument doc;
    if (_ctl.consumePublish(doc)) {
        String out;
        serializeJson(doc, out);
        _ws.textAll(out);
    }
}

void MagloopWebServer::handleWsEvent(AsyncWebSocket *server, AsyncWebSocketClient *client,
                                     AwsEventType type, void *arg, uint8_t *data, size_t len) {
    if (type == WS_EVT_CONNECT) {
        JsonDocument doc;
        doc["type"] = "state";
        _ctl.writeSnapshot(doc.to<JsonObject>());
        doc["type"] = "state";
        String out;
        serializeJson(doc, out);
        client->text(out);
    } else if (type == WS_EVT_DISCONNECT) {
        if (_holdClientId == client->id()) {
            _holdClientId = 0;
            _ctl.releaseHold();
        }
    } else if (type == WS_EVT_DATA) {
        AwsFrameInfo *info = static_cast<AwsFrameInfo *>(arg);
        if (info->final && info->index == 0 && info->len == len && info->opcode == WS_TEXT) {
            handleWsMessage(client, data, len);
        }
    }
}

void MagloopWebServer::handleWsMessage(AsyncWebSocketClient *client, const uint8_t *data, size_t len) {
    JsonDocument msg;
    if (deserializeJson(msg, data, len)) {
        client->text("{\"type\":\"error\",\"message\":\"invalid JSON\"}");
        return;
    }
    const char *cmd = msg["cmd"] | "";
    if (strcmp(cmd, "ping") == 0) {
        JsonDocument resp;
        resp["type"] = "pong";
        if (!msg["t"].isNull()) resp["t"] = msg["t"];
        String out;
        serializeJson(resp, out);
        client->text(out);
    } else if (strcmp(cmd, "jog") == 0) {
        int32_t tgt = 0; bool clamped = false;
        _ctl.jog(msg["steps"].as<int32_t>(), tgt, clamped);
    } else if (strcmp(cmd, "goto") == 0) {
        int32_t tgt = 0; bool clamped = false;
        _ctl.gotoPos(msg["position"].as<int32_t>(), tgt, clamped);
    } else if (strcmp(cmd, "stop") == 0) {
        _holdClientId = 0;
        _ctl.stop();
    } else if (strcmp(cmd, "hold") == 0) {
        _holdClientId = client->id();
        bool hasSpeed = !msg["speed"].isNull();
        float sp = hasSpeed ? msg["speed"].as<float>() : 0.0f;
        int32_t holding = 0; bool atLimit = false;
        _ctl.hold(msg["direction"].as<int32_t>(), sp, hasSpeed, holding, atLimit);
    } else if (strcmp(cmd, "release") == 0) {
        _holdClientId = 0;
        _ctl.releaseHold();
    } else if (strcmp(cmd, "zero") == 0) {
        String err;
        if (!_ctl.setZero(msg["position"] | 0, err)) {
            JsonDocument resp;
            resp["type"] = "error";
            resp["message"] = err;
            String out;
            serializeJson(resp, out);
            client->text(out);
        }
    } else if (strcmp(cmd, "preset_go") == 0) {
        int32_t tgt = 0; bool clamped = false;
        if (!_ctl.gotoPreset(msg["id"].as<String>(), tgt, clamped)) {
            client->text("{\"type\":\"error\",\"message\":\"preset not found\"}");
        }
    } else {
        client->text("{\"type\":\"error\",\"message\":\"unknown command\"}");
    }
}
