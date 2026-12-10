#ifdef PLATFORMIO

#include "config.h"
#include "stepper.h"
#include "web_server.h"
#include "wifi_mgr.h"

#include <Arduino.h>

static StepperController stepper;
static WifiManager wifiMgr;
static MagloopWebServer webServer(stepper, wifiMgr);

void setup() {
    Serial.begin(115200);
    Serial.println("\nMagLoop Controller (ESP32-D) starting...");

    stepper.begin();
    wifiMgr.begin();
    webServer.begin();

    Serial.print("Ready. IP: ");
    Serial.println(wifiMgr.currentIp());
}

void loop() {
    wifiMgr.loop();
    webServer.loop();
    delay(5);
}

#endif

