#include "stepper.h"
#include "config.h"

#include <Preferences.h>
#include <esp_timer.h>
#include <math.h>

static const uint8_t HALF_STEP_SEQ[8][4] = {
    {1, 0, 0, 0},
    {1, 1, 0, 0},
    {0, 1, 0, 0},
    {0, 1, 1, 0},
    {0, 0, 1, 0},
    {0, 0, 1, 1},
    {0, 0, 0, 1},
    {1, 0, 0, 1},
};

static const int32_t FAR_STEPS = 100000000;
static const int64_t PUB_INTERVAL_US = 50000; // 20 Hz

MotionSettings MotionSettings::defaults() {
    MotionSettings s;
    s.max_speed = DEFAULT_MAX_SPEED;
    s.start_speed = DEFAULT_START_SPEED;
    s.accel = DEFAULT_ACCEL;
    s.fine_speed = DEFAULT_FINE_SPEED;
    s.backlash = DEFAULT_BACKLASH;
    s.approach_dir = DEFAULT_APPROACH_DIR;
    s.invert = DEFAULT_INVERT;
    s.limits_enabled = DEFAULT_LIMITS_ENABLED;
    s.min_steps = DEFAULT_MIN_STEPS;
    s.max_steps = DEFAULT_MAX_STEPS;
    return s;
}

bool MotionSettings::validate(String &err) const {
    if (!(max_speed >= 1.0f && max_speed <= 5000.0f)) {
        err = "max_speed must be between 1 and 5000 steps/s";
        return false;
    }
    if (!(start_speed >= 1.0f && start_speed <= max_speed)) {
        err = "start_speed must be between 1 and max_speed";
        return false;
    }
    if (!(fine_speed >= 1.0f && fine_speed <= 5000.0f)) {
        err = "fine_speed must be between 1 and 5000 steps/s";
        return false;
    }
    if (!(accel >= 1.0f && accel <= 100000.0f)) {
        err = "accel must be between 1 and 100000 steps/s^2";
        return false;
    }
    if (backlash < 0 || backlash > 4096) {
        err = "backlash must be between 0 and 4096 steps";
        return false;
    }
    if (approach_dir != 1 && approach_dir != -1) {
        err = "approach_dir must be 1 or -1";
        return false;
    }
    if (min_steps >= max_steps) {
        err = "min_steps must be smaller than max_steps";
        return false;
    }
    return true;
}

void StepperController::begin() {
    _mtx = xSemaphoreCreateRecursiveMutex();

    pinMode(PIN_IN1, OUTPUT);
    pinMode(PIN_IN2, OUTPUT);
    pinMode(PIN_IN3, OUTPUT);
    pinMode(PIN_IN4, OUTPUT);
    releaseCoils();

    loadSettings();

    xTaskCreatePinnedToCore(
        workerTrampoline,
        "stepper",
        4096,
        this,
        3,
        &_task,
        1
    );
}

void StepperController::writeCoils(uint8_t phase) {
    const uint8_t *lvl = HALF_STEP_SEQ[phase & 7];
    digitalWrite(PIN_IN1, lvl[0]);
    digitalWrite(PIN_IN2, lvl[1]);
    digitalWrite(PIN_IN3, lvl[2]);
    digitalWrite(PIN_IN4, lvl[3]);
}

void StepperController::releaseCoils() {
    digitalWrite(PIN_IN1, LOW);
    digitalWrite(PIN_IN2, LOW);
    digitalWrite(PIN_IN3, LOW);
    digitalWrite(PIN_IN4, LOW);
}

void StepperController::stepOnce(int32_t dir, bool invert) {
    int32_t pd = invert ? -dir : dir;
    _phase = static_cast<uint8_t>((static_cast<int32_t>(_phase) + pd + 8) & 7);
    writeCoils(_phase);
}

bool StepperController::limitsActive() const {
    return _settings.limits_enabled && _zeroed;
}

int32_t StepperController::clampTarget(int32_t t, bool &clamped) const {
    if (!limitsActive()) {
        clamped = false;
        return t;
    }
    int32_t c = t;
    if (c < _settings.min_steps) c = _settings.min_steps;
    if (c > _settings.max_steps) c = _settings.max_steps;
    clamped = (c != t);
    return c;
}

bool StepperController::isBusyLocked() const {
    return _state != "idle" || !_queue.empty();
}

void StepperController::requestPublish(bool force) {
    if (force) _pubForce = true;
    _pubPending = true;
}

bool StepperController::consumePublish(JsonDocument &doc) {
    if (!_pubPending) return false;
    int64_t now = esp_timer_get_time();
    if (!_pubForce && (now - _lastPubUs) < PUB_INTERVAL_US) {
        return false;
    }
    _pubPending = false;
    _pubForce = false;
    _lastPubUs = now;

    doc.clear();
    doc["type"] = "state";
    writeSnapshot(doc.to<JsonObject>());
    doc["type"] = "state";
    return true;
}

void StepperController::stopLocked(const char *reason) {
    _gen++;
    _queue.clear();
    _holdActive = false;
    _holdDir = 0;
    _target = _position;
    _lastEvent = reason;
}

void StepperController::stop() {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    stopLocked("stopped");
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
}

bool StepperController::jog(int32_t steps, int32_t &outTarget, bool &outClamped) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    if (_holdActive) {
        stopLocked("hold cancelled");
    }
    int32_t next = clampTarget(_target + steps, outClamped);
    if (next != _target) {
        _queue.push_back(MoveCmd{false, _gen, next});
        _target = next;
        if (_task) xTaskNotifyGive(_task);
    }
    _lastError = "";
    outTarget = next;
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

bool StepperController::gotoPos(int32_t position, int32_t &outTarget, bool &outClamped) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    if (_holdActive) {
        stopLocked("hold cancelled");
    }
    int32_t next = clampTarget(position, outClamped);
    int32_t start = _target;
    _lastError = "";
    if (next != start) {
        int32_t a = _settings.approach_dir;
        int32_t b = _settings.backlash;
        int32_t d = (next > start) ? 1 : -1;
        if (d != a && b > 0) {
            int32_t overshoot = next - a * b;
            bool overClamped = false;
            clampTarget(overshoot, overClamped);
            if (overClamped) {
                _queue.push_back(MoveCmd{false, _gen, next});
                _target = next;
                _lastError = "could not finish in approach direction";
            } else {
                _queue.push_back(MoveCmd{false, _gen, overshoot});
                _queue.push_back(MoveCmd{false, _gen, next});
                _target = next;
            }
        } else {
            _queue.push_back(MoveCmd{false, _gen, next});
            _target = next;
        }
        if (_task) xTaskNotifyGive(_task);
    }
    outTarget = next;
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

bool StepperController::hold(int32_t direction, float speed, bool hasSpeed, int32_t &outHolding, bool &outAtLimit) {
    int32_t d = (direction > 0) ? 1 : -1;
    outAtLimit = false;
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    int64_t now = esp_timer_get_time();
    int64_t timeoutUs = static_cast<int64_t>(DEFAULT_HOLD_TIMEOUT_MS) * 1000LL;

    if (_holdActive && _holdDir == d && _holdGen == _gen) {
        _holdDeadlineUs = now + timeoutUs;
        _holdSpeed = speed;
        _holdHasSpeed = hasSpeed;
        outHolding = d;
        xSemaphoreGiveRecursive(_mtx);
        return true;
    }

    if (isBusyLocked()) {
        stopLocked("hold started");
    }

    bool dummy = false;
    int32_t far = clampTarget(_position + d * FAR_STEPS, dummy);
    if (far == _position) {
        _lastError = "at soft limit";
        outHolding = 0;
        outAtLimit = true;
        requestPublish(true);
        xSemaphoreGiveRecursive(_mtx);
        return true;
    }

    _holdActive = true;
    _holdDir = d;
    _holdGen = _gen;
    _holdDeadlineUs = now + timeoutUs;
    _holdSpeed = speed;
    _holdHasSpeed = hasSpeed;
    _queue.push_back(MoveCmd{true, _gen, far});
    _target = far;
    _lastError = "";
    if (_task) xTaskNotifyGive(_task);
    outHolding = d;
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

void StepperController::releaseHold() {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    if (_holdActive) {
        _holdDeadlineUs = 0;
    }
    xSemaphoreGiveRecursive(_mtx);
}

bool StepperController::setZero(int32_t value, String &err) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    if (isBusyLocked()) {
        err = "motor is moving; stop first";
        xSemaphoreGiveRecursive(_mtx);
        return false;
    }
    int32_t shift = value - _position;
    for (auto &p : _presets) {
        p.position += shift;
    }
    _position = value;
    _target = _position;
    _zeroed = true;
    _lastEvent = String("zeroed at ") + String(value);
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

static String cleanPresetName(const String &raw, String &err) {
    String n = raw;
    n.trim();
    if (n.length() == 0 || n.length() > 40) {
        err = "preset name must be 1-40 characters";
        return "";
    }
    return n;
}

bool StepperController::addPreset(const String &name, bool hasPos, int32_t pos, Preset &out, String &err) {
    String clean = cleanPresetName(name, err);
    if (clean.length() == 0) return false;

    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    if (_presets.size() >= 64) {
        err = "maximum 64 presets";
        xSemaphoreGiveRecursive(_mtx);
        return false;
    }
    char buf[12];
    snprintf(buf, sizeof(buf), "%08lx", static_cast<unsigned long>(_presetSeq++));
    Preset p{String(buf), clean, hasPos ? pos : _position};
    _presets.push_back(p);
    out = p;
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

bool StepperController::updatePreset(const String &id, bool hasName, const String &name,
                                     bool hasPos, int32_t pos, bool toCurrent, Preset &out, String &err) {
    String clean;
    if (hasName) {
        clean = cleanPresetName(name, err);
        if (clean.length() == 0) return false;
    }
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    for (auto &p : _presets) {
        if (p.id == id) {
            if (hasName) p.name = clean;
            if (toCurrent) p.position = _position;
            else if (hasPos) p.position = pos;
            out = p;
            requestPublish(true);
            xSemaphoreGiveRecursive(_mtx);
            return true;
        }
    }
    err = "not_found";
    xSemaphoreGiveRecursive(_mtx);
    return false;
}

bool StepperController::deletePreset(const String &id) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    for (auto it = _presets.begin(); it != _presets.end(); ++it) {
        if (it->id == id) {
            _presets.erase(it);
            requestPublish(true);
            xSemaphoreGiveRecursive(_mtx);
            return true;
        }
    }
    xSemaphoreGiveRecursive(_mtx);
    return false;
}

bool StepperController::gotoPreset(const String &id, int32_t &outTarget, bool &outClamped) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    for (const auto &p : _presets) {
        if (p.id == id) {
            int32_t pos = p.position;
            xSemaphoreGiveRecursive(_mtx);
            return gotoPos(pos, outTarget, outClamped);
        }
    }
    xSemaphoreGiveRecursive(_mtx);
    return false;
}

MotionSettings StepperController::getSettings() {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    MotionSettings s = _settings;
    xSemaphoreGiveRecursive(_mtx);
    return s;
}

void StepperController::applySettingsTransition(const MotionSettings &oldS, const MotionSettings &newS) {
    if (newS.invert != oldS.invert) {
        _lastDir = 0;
        _gapPos = -1;
        _unknownDir = 0;
        _unknownTaken = 0;
    } else if (newS.backlash != oldS.backlash && _gapPos >= 0) {
        if (_lastDir == 1 && _gapPos >= oldS.backlash) {
            _gapPos = newS.backlash;
        } else if (_lastDir == -1 && _gapPos <= 0) {
            _gapPos = 0;
        } else {
            if (_gapPos < 0) _gapPos = 0;
            if (_gapPos > newS.backlash) _gapPos = newS.backlash;
        }
    }
}

bool StepperController::updateSettings(JsonObjectConst changes, MotionSettings &out, String &err) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    MotionSettings next = _settings;

    if (!changes["max_speed"].isNull())      next.max_speed = changes["max_speed"].as<float>();
    if (!changes["start_speed"].isNull())    next.start_speed = changes["start_speed"].as<float>();
    if (!changes["accel"].isNull())          next.accel = changes["accel"].as<float>();
    if (!changes["fine_speed"].isNull())     next.fine_speed = changes["fine_speed"].as<float>();
    if (!changes["backlash"].isNull())       next.backlash = changes["backlash"].as<int32_t>();
    if (!changes["approach_dir"].isNull())   next.approach_dir = changes["approach_dir"].as<int32_t>();
    if (!changes["invert"].isNull())         next.invert = changes["invert"].as<bool>();
    if (!changes["limits_enabled"].isNull()) next.limits_enabled = changes["limits_enabled"].as<bool>();
    if (!changes["min_steps"].isNull())      next.min_steps = changes["min_steps"].as<int32_t>();
    if (!changes["max_steps"].isNull())      next.max_steps = changes["max_steps"].as<int32_t>();

    if (!next.validate(err)) {
        xSemaphoreGiveRecursive(_mtx);
        return false;
    }
    applySettingsTransition(_settings, next);
    _settings = next;
    saveSettings();
    out = _settings;
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return true;
}

MotionSettings StepperController::resetSettings() {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    MotionSettings next = MotionSettings::defaults();
    applySettingsTransition(_settings, next);
    _settings = next;
    saveSettings();
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);
    return next;
}

void StepperController::loadSettings() {
    Preferences prefs;
    if (!prefs.begin("magloop", true)) return;
    MotionSettings s = MotionSettings::defaults();
    s.max_speed      = prefs.getFloat("max_spd", s.max_speed);
    s.start_speed    = prefs.getFloat("start_spd", s.start_speed);
    s.accel          = prefs.getFloat("accel", s.accel);
    s.fine_speed     = prefs.getFloat("fine_spd", s.fine_speed);
    s.backlash       = prefs.getInt("backlash", s.backlash);
    s.approach_dir   = prefs.getInt("appr_dir", s.approach_dir);
    s.invert         = prefs.getBool("invert", s.invert);
    s.limits_enabled = prefs.getBool("lim_en", s.limits_enabled);
    s.min_steps      = prefs.getInt("min_st", s.min_steps);
    s.max_steps      = prefs.getInt("max_st", s.max_steps);
    prefs.end();

    String err;
    if (s.validate(err)) {
        _settings = s;
    }
}

void StepperController::saveSettings() {
    Preferences prefs;
    if (!prefs.begin("magloop", false)) {
        _lastError = "could not save settings to NVS";
        return;
    }
    prefs.putFloat("max_spd", _settings.max_speed);
    prefs.putFloat("start_spd", _settings.start_speed);
    prefs.putFloat("accel", _settings.accel);
    prefs.putFloat("fine_spd", _settings.fine_speed);
    prefs.putInt("backlash", _settings.backlash);
    prefs.putInt("appr_dir", _settings.approach_dir);
    prefs.putBool("invert", _settings.invert);
    prefs.putBool("lim_en", _settings.limits_enabled);
    prefs.putInt("min_st", _settings.min_steps);
    prefs.putInt("max_st", _settings.max_steps);
    prefs.end();
}

void StepperController::writeSettings(JsonObject doc) {
    doc["max_speed"] = _settings.max_speed;
    doc["start_speed"] = _settings.start_speed;
    doc["accel"] = _settings.accel;
    doc["backlash"] = _settings.backlash;
    doc["approach_dir"] = _settings.approach_dir;
    doc["invert"] = _settings.invert;
    doc["limits_enabled"] = _settings.limits_enabled;
    doc["min_steps"] = _settings.min_steps;
    doc["max_steps"] = _settings.max_steps;
    doc["fine_speed"] = _settings.fine_speed;
}

void StepperController::writePresets(JsonArray arr) {
    for (const auto &p : _presets) {
        JsonObject o = arr.add<JsonObject>();
        o["id"] = p.id;
        o["name"] = p.name;
        o["position"] = p.position;
    }
}

void StepperController::writeSnapshot(JsonObject doc) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    const int32_t spr = DEFAULT_STEPS_PER_REV;
    int32_t holding = _holdActive ? _holdDir : 0;
    int32_t target = holding ? _position : _target;

    int32_t posMod = ((_position % spr) + spr) % spr;
    int32_t tgtMod = ((target % spr) + spr) % spr;

    doc["position"] = _position;
    doc["zeroed"] = _zeroed;
    doc["limits_active"] = limitsActive();
    doc["target"] = target;
    doc["state"] = _state;
    doc["busy"] = isBusyLocked();
    doc["holding"] = holding;
    doc["direction"] = _movingDir;
    doc["speed"] = roundf(_speed * 10.0f) / 10.0f;
    doc["angle"] = roundf((posMod * 360.0f / spr) * 100.0f) / 100.0f;
    doc["target_angle"] = roundf((tgtMod * 360.0f / spr) * 100.0f) / 100.0f;
    doc["turns"] = roundf((static_cast<float>(_position) / spr) * 10000.0f) / 10000.0f;
    doc["steps_per_rev"] = spr;
    doc["coils_on"] = (_state == "moving");
    doc["backend"] = "esp32";
    doc["queue"] = static_cast<uint32_t>(_queue.size());
    if (_lastError.length()) doc["last_error"] = _lastError; else doc["last_error"] = nullptr;
    if (_lastEvent.length()) doc["last_event"] = _lastEvent; else doc["last_event"] = nullptr;

    writeSettings(doc["settings"].to<JsonObject>());
    writePresets(doc["presets"].to<JsonArray>());
    xSemaphoreGiveRecursive(_mtx);
}

int32_t StepperController::calcExtra(int32_t dir, int32_t backlash) const {
    if (backlash <= 0) return 0;
    if (_gapPos >= 0) {
        return (dir == 1) ? (backlash - _gapPos) : _gapPos;
    }
    if (_unknownDir == dir) {
        int32_t rem = backlash - _unknownTaken;
        return rem > 0 ? rem : 0;
    }
    return backlash;
}

void StepperController::workerTrampoline(void *arg) {
    static_cast<StepperController *>(arg)->workerLoop();
}

void StepperController::workerLoop() {
    while (true) {
        MoveCmd cmd;
        bool hasCmd = false;

        xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
        if (!_queue.empty()) {
            cmd = _queue.front();
            _queue.pop_front();
            hasCmd = true;
        }
        xSemaphoreGiveRecursive(_mtx);

        if (!hasCmd) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(50));
            continue;
        }

        if (cmd.gen != _gen) continue;

        runMove(cmd.target, cmd.gen, cmd.hold);
        releaseCoils();

        xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
        if (cmd.hold && _holdActive && _holdGen == cmd.gen) {
            _holdActive = false;
            _holdDir = 0;
        }
        _speed = 0.0f;
        _movingDir = 0;
        if (_queue.empty()) {
            _state = "idle";
            _target = _position;
        }
        requestPublish(true);
        xSemaphoreGiveRecursive(_mtx);
    }
}

void StepperController::runMove(int32_t target, uint32_t gen, bool hold) {
    xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
    MotionSettings s = _settings;
    int32_t start = _position;
    int32_t delta = target - start;
    if (delta == 0) {
        xSemaphoreGiveRecursive(_mtx);
        return;
    }
    int32_t d = (delta > 0) ? 1 : -1;
    int32_t b = s.backlash;
    int32_t extra = calcExtra(d, b);
    if (_gapPos < 0 && _unknownDir != d) {
        _unknownDir = d;
        _unknownTaken = 0;
    }
    int32_t total = abs(delta) + extra;
    float a = s.accel;
    _state = "moving";
    _movingDir = d;
    _lastEvent = "";
    requestPublish(true);
    xSemaphoreGiveRecursive(_mtx);

    float v0 = s.start_speed;
    float v = v0;
    int32_t done = 0;
    bool stopping = false;
    int64_t tNextUs = esp_timer_get_time();

    while (done < total) {
        xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
        bool aborted = (gen != _gen);
        float vmax = s.max_speed;
        if (hold && !aborted) {
            int64_t nowUs = esp_timer_get_time();
            if (!stopping && (!_holdActive || _holdGen != gen || nowUs > _holdDeadlineUs)) {
                stopping = true;
                int32_t dist = (v > v0) ? static_cast<int32_t>(ceilf(fmaxf(v * v - v0 * v0, 0.0f) / (2.0f * a))) : 0;
                int32_t cap = done + dist;
                if (cap < extra) cap = extra;
                if (cap < total) total = cap;
                if (done >= total) {
                    xSemaphoreGiveRecursive(_mtx);
                    break;
                }
            }
            if (_holdActive && _holdHasSpeed && _holdSpeed > 0.0f) {
                vmax = fmaxf(1.0f, fminf(_holdSpeed, s.max_speed));
            }
        }
        xSemaphoreGiveRecursive(_mtx);

        if (aborted) break;

        float vstart = fminf(v0, vmax);
        int32_t remaining = total - done;
        float vUp = sqrtf(vstart * vstart + 2.0f * a * static_cast<float>(done));
        float vDn = sqrtf(vstart * vstart + 2.0f * a * static_cast<float>(remaining > 1 ? remaining - 1 : 0));
        v = fminf(vmax, fminf(vUp, vDn));
        if (v < 1.0f) v = 1.0f;

        stepOnce(d, s.invert);
        done++;

        xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
        if (done <= extra) {
            if (_gapPos >= 0) {
                _gapPos += d;
                if ((d == 1 && _gapPos >= b) || (d == -1 && _gapPos <= 0)) {
                    _gapPos = (d == 1) ? b : 0;
                    _lastDir = d;
                }
            } else {
                _unknownTaken++;
                if (_unknownTaken >= b) {
                    _gapPos = (d == 1) ? b : 0;
                    _unknownDir = 0;
                    _unknownTaken = 0;
                    _lastDir = d;
                }
            }
        } else {
            if (_gapPos < 0) {
                _gapPos = (d == 1) ? b : 0;
            }
            _lastDir = d;
            _position += d;
        }
        _speed = v;
        requestPublish(false);
        xSemaphoreGiveRecursive(_mtx);

        tNextUs += static_cast<int64_t>(1000000.0f / v);
        int64_t dtUs = tNextUs - esp_timer_get_time();
        if (dtUs > 0) {
            if (dtUs >= 2000) {
                vTaskDelay(pdMS_TO_TICKS(static_cast<uint32_t>(dtUs / 1000)));
            }
            int64_t remUs = tNextUs - esp_timer_get_time();
            if (remUs > 0 && remUs < 50000) {
                delayMicroseconds(static_cast<uint32_t>(remUs));
            }
        } else if (dtUs < -50000) {
            tNextUs = esp_timer_get_time();
        }
    }

    if (hold && gen == _gen && !stopping) {
        xSemaphoreTakeRecursive(_mtx, portMAX_DELAY);
        _lastError = "reached soft limit";
        xSemaphoreGiveRecursive(_mtx);
    }
}
