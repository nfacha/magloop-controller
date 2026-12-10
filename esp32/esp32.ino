#include "src/config.h"
#include "src/stepper.h"
#include "src/web_server.h"
#include "src/wifi_mgr.h"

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
