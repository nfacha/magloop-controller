#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <deque>
#include <vector>

struct MotionSettings {
    float max_speed;
    float start_speed;
    float accel;
    float fine_speed;
    int32_t backlash;
    int32_t approach_dir;
    bool invert;
    bool limits_enabled;
    int32_t min_steps;
    int32_t max_steps;

    static MotionSettings defaults();
    bool validate(String &err) const;
};

struct Preset {
    String id;
    String name;
    int32_t position;
};

struct MoveCmd {
    bool hold;
    uint32_t gen;
    int32_t target;
};

class StepperController {
public:
    StepperController() = default;

    void begin();

    // Commands (return false + err on validation/busy/not-found)
    void stop();
    bool jog(int32_t steps, int32_t &outTarget, bool &outClamped);
    bool gotoPos(int32_t position, int32_t &outTarget, bool &outClamped);
    bool hold(int32_t direction, float speed, bool hasSpeed, int32_t &outHolding, bool &outAtLimit);
    void releaseHold();
    bool setZero(int32_t value, String &err);

    // Presets
    bool addPreset(const String &name, bool hasPos, int32_t pos, Preset &out, String &err);
    bool updatePreset(const String &id, bool hasName, const String &name,
                      bool hasPos, int32_t pos, bool toCurrent, Preset &out, String &err);
    bool deletePreset(const String &id);
    bool gotoPreset(const String &id, int32_t &outTarget, bool &outClamped);

    // Settings
    MotionSettings getSettings();
    bool updateSettings(JsonObjectConst changes, MotionSettings &out, String &err);
    MotionSettings resetSettings();

    // State serialization
    void writeSnapshot(JsonObject doc);
    void writeSettings(JsonObject doc);
    void writePresets(JsonArray arr);

    // Called from main loop() to check if a state broadcast is due (~20 Hz or forced)
    bool consumePublish(JsonDocument &doc);

private:
    static void workerTrampoline(void *arg);
    void workerLoop();
    void runMove(int32_t target, uint32_t gen, bool hold);

    void writeCoils(uint8_t phase);
    void releaseCoils();
    void stepOnce(int32_t dir, bool invert);
    int32_t calcExtra(int32_t dir, int32_t backlash) const;
    int32_t clampTarget(int32_t t, bool &clamped) const;
    bool limitsActive() const;
    bool isBusyLocked() const;
    void stopLocked(const char *reason);
    void applySettingsTransition(const MotionSettings &oldS, const MotionSettings &newS);

    void loadSettings();
    void saveSettings();
    void requestPublish(bool force = false);

    SemaphoreHandle_t _mtx = nullptr;
    TaskHandle_t _task = nullptr;

    MotionSettings _settings = MotionSettings::defaults();
    std::vector<Preset> _presets;
    std::deque<MoveCmd> _queue;

    // Per-boot state (never persisted)
    int32_t _position = 0;
    int32_t _target = 0;
    bool _zeroed = false;
    uint8_t _phase = 0;
    int32_t _lastDir = 0;
    int32_t _gapPos = -1;       // -1 = unknown; 0 = -1 engaged; backlash = +1 engaged
    int32_t _unknownDir = 0;
    int32_t _unknownTaken = 0;

    String _state = "idle";
    int32_t _movingDir = 0;
    float _speed = 0.0f;
    String _lastError;
    String _lastEvent;

    uint32_t _gen = 0;
    bool _holdActive = false;
    int32_t _holdDir = 0;
    uint32_t _holdGen = 0;
    int64_t _holdDeadlineUs = 0;
    float _holdSpeed = 0.0f;
    bool _holdHasSpeed = false;

    volatile bool _pubPending = false;
    volatile bool _pubForce = false;
    int64_t _lastPubUs = 0;
    uint32_t _presetSeq = 1;
};
