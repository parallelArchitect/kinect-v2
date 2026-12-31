#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEScan.h>
#include <BLEAdvertisedDevice.h>
#include <BLEClient.h>
#include <BLERemoteService.h>
#include <BLERemoteCharacteristic.h>

// Separate investigative firmware. No guessed S5W UUIDs, no measurement decoding.
// 115200 baud; single owner of serial output via mutex.
static SemaphoreHandle_t outputLock;
static BLEScan *scan;
static BLEClient *client;
static String target;
static bool requested = false;
static bool connected = false;
static BLEAdvertisedDevice *targetDevice = nullptr;

static void emit(const String &s) {
  if (xSemaphoreTake(outputLock, pdMS_TO_TICKS(2000)) == pdTRUE) {
    Serial.println(s);
    xSemaphoreGive(outputLock);
  }
}
static String hexBytes(const uint8_t *p, size_t n) {
  const char *h = "0123456789abcdef";
  String out;
  out.reserve(n * 2);
  for (size_t i = 0; i < n; ++i) { out += h[p[i] >> 4]; out += h[p[i] & 15]; }
  return out;
}
static void notifyCB(BLERemoteCharacteristic *c, uint8_t *data, size_t n, bool indication) {
  emit("DATA ms=" + String(millis()) + " uuid=" + String(c->getUUID().toString().c_str()) +
       " kind=" + (indication ? "indication" : "notification") + " raw=" + hexBytes(data, n));
}
class Found : public BLEAdvertisedDeviceCallbacks {
  void onResult(BLEAdvertisedDevice d) override {
    String address(d.getAddress().toString().c_str());
    String name = d.haveName() ? String(d.getName().c_str()) : String("");
    emit("ADV ms=" + String(millis()) + " addr=" + address + " type=" + String(d.getAddressType()) +
         " rssi=" + String(d.getRSSI()) + " name_hex=" + hexBytes((const uint8_t *)name.c_str(), name.length()) +
         " raw=" + hexBytes(d.getPayload(), d.getPayloadLength()));
    if (requested && address.equalsIgnoreCase(target) && targetDevice == nullptr) {
      targetDevice = new BLEAdvertisedDevice(d);
      emit("TARGET_FOUND addr=" + address + " type=" + String(d.getAddressType()));
      scan->stop();
    }
  }
};
static Found found;
class ConnectionEvents : public BLEClientCallbacks {
  void onConnect(BLEClient *) override { emit("CONNECTED"); }
  void onDisconnect(BLEClient *) override { connected = false; emit("DISCONNECTED"); }
};
static ConnectionEvents connectionEvents;

void setup() {
  Serial.begin(115200);
  outputLock = xSemaphoreCreateMutex();
  BLEDevice::init("");
  scan = BLEDevice::getScan();
  scan->setAdvertisedDeviceCallbacks(&found, true, false);
  scan->setActiveScan(true);
  scan->setInterval(100);
  scan->setWindow(90);
  emit("S5W_GATT_READY baud=115200 commands=SCAN,CONNECT_address");
}
void loop() {
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n'); cmd.trim();
    if (cmd == "SCAN") {
      emit("SCAN_START duration_s=12");
      scan->start(12, false);
      scan->clearResults();
      emit("SCAN_END");
    } else if (cmd.startsWith("CONNECT ")) {
      target = cmd.substring(8); target.trim();
      requested = true;
    } else emit("ERROR unknown_command");
  }
  if (!requested) { delay(10); return; }
  // Capture the actual advertised device in the callback, including address type.
  if (targetDevice) { delete targetDevice; targetDevice = nullptr; }
  emit("TARGET_SCAN addr=" + target);
  scan->start(12, false);
  scan->stop();
  requested = false;
  if (!targetDevice) {
    emit("ERROR target_not_observed_during_target_scan");
    scan->clearResults();
    return;
  }
  BLEAdvertisedDevice *match = targetDevice;
  targetDevice = nullptr;
  client = BLEDevice::createClient();
  client->setClientCallbacks(&connectionEvents);
  emit("CONNECT_ATTEMPT addr=" + target);
  if (!client->connect(match)) { emit("ERROR connect_failed"); delete match; scan->clearResults(); return; }
  connected = true;
  delete match;
  scan->clearResults();
  auto *services = client->getServices();
  for (auto &serviceEntry : *services) {
    BLERemoteService *service = serviceEntry.second;
    String su(service->getUUID().toString().c_str());
    emit("SERVICE uuid=" + su);
    auto *chars = service->getCharacteristics();
    for (auto &charEntry : *chars) {
      BLERemoteCharacteristic *c = charEntry.second;
      String cu(c->getUUID().toString().c_str());
      emit("CHAR service=" + su + " uuid=" + cu + " read=" + String(c->canRead()) +
           " notify=" + String(c->canNotify()) + " indicate=" + String(c->canIndicate()) +
           " write=" + String(c->canWrite()));
      if (c->canNotify() || c->canIndicate()) {
        c->registerForNotify(notifyCB, c->canNotify());
        emit("SUBSCRIBE_ATTEMPT uuid=" + cu);
      }
    }
  }
  emit("OBSERVE_START duration_s=120");
  uint32_t until = millis() + 120000;
  while (connected && (int32_t)(until - millis()) > 0) delay(20);
  emit("OBSERVE_END");
  if (client->isConnected()) client->disconnect();
  connected = false;
}
