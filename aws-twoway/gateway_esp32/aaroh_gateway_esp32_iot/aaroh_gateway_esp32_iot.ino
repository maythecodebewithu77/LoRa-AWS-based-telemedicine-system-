/*
 * ============================================================================
 * AAROH Two-Way Relay Gateway Firmware (ESP32 + SX1278 <-> AWS IoT Core)
 * ============================================================================
 * Placed at the 4G / Wi-Fi reliable network point between the offline ANM
 * sub-centre (LoRa only — ZERO AWS on ANM!) and the Hospital Doctor Station.
 *
 * TWO-WAY FLOW:
 *   UPLINK:
 *     ANM (LoRa 433 MHz) -> ESP32 RX -> MQTT/TLS publish:
 *       aaroh/v1/gateways/{THING}/uplink
 *     AWS IoT Rule -> Lambda -> DynamoDB (+ SNS/DB Alert if emergency)
 *     AWS publishes aws_ack -> aaroh/v1/gateways/{THING}/ack
 *     ESP32 receives aws_ack -> sends LoRa ACK back to ANM.
 *
 *   DOWNLINK (Doctor updates -> AWS -> ESP32 -> LoRa -> ANM):
 *     Doctor Station -> AWS API -> Lambda -> DynamoDB -> MQTT/TLS publish:
 *       aaroh/v1/gateways/{THING}/downlink
 *     ESP32 receives downlink -> sends gateway_downlink_ack to AWS
 *                             -> transmits over 433 MHz LoRa to ANM
 *                             -> retries up to 3x until ANM replies response_ack
 *                             -> publishes anm_response_ack back to AWS!
 *
 * TESTING WITHOUT WORKING LoRa HARDWARE:
 *   Build with -DSIM_LORA_LOOPBACK=1 (env:gateway_esp32_sim_no_lora):
 *     - Type `test_emergency` or paste a JSON line in Serial Monitor to inject
 *       an uplink consultation directly into AWS IoT Core.
 *     - When the Doctor responds via AWS, the ESP32 prints the downlink packet
 *       and auto-simulates ANM's `anm_response_ack` after 1.5 s so you can verify
 *       the FULL two-way AWS round-trip live!
 * ============================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>

#if __has_include("secrets.h")
  #include "secrets.h"
#else
  #error "Missing secrets.h! Copy secrets.h.example to secrets.h and add your Wi-Fi + AWS IoT Core certs."
#endif

#ifndef SIM_LORA_LOOPBACK
  #define SIM_LORA_LOOPBACK 0
#endif

#if !SIM_LORA_LOOPBACK
  #include <SPI.h>
  #include <RadioLib.h>
#endif

// ---- ESP32 VSPI <-> SX1278 (Ra-01 / Ra-02) Pinout ----
static constexpr uint8_t PIN_LORA_SCK  = 18;
static constexpr uint8_t PIN_LORA_MISO = 19;
static constexpr uint8_t PIN_LORA_MOSI = 23;
static constexpr uint8_t PIN_LORA_NSS  = 5;
static constexpr uint8_t PIN_LORA_RST  = 14;
static constexpr uint8_t PIN_LORA_DIO0 = 26;
static constexpr uint8_t PIN_LORA_DIO1 = 33;

// ---- Shared LoRa RF Config (Matches SetuCare ANM & Doctor firmware) ----
static constexpr float    RF_FREQ_MHZ     = 433.0f;
static constexpr float    RF_BW_KHZ       = 125.0f;
static constexpr uint8_t  RF_SF           = 10;
static constexpr uint8_t  RF_CR           = 5;
static constexpr uint8_t  RF_SYNC_WORD    = 0x42;
static constexpr int8_t   RF_TX_POWER_DBM = 17;
static constexpr uint16_t RF_PREAMBLE     = 8;
static constexpr uint8_t  RF_CURR_LIM_MA  = 120;
static constexpr size_t   LORA_CHUNK_SIZE = 200;
static constexpr uint32_t CHUNK_GAP_MS    = 45;
static constexpr uint32_t RX_STALE_MS     = 10000;
static constexpr size_t   MAX_FRAME_LEN   = 3800;

// ---- MQTT Topics (Matches aws/template.yaml & Least-Privilege Policy) ----
static String TOPIC_UPLINK;
static String TOPIC_DOWNLINK;
static String TOPIC_ACK;

// ---- Queues (Offline Uplink + Pending Downlink Retry) ----
static constexpr size_t UPLINK_QUEUE_CAP = 8;
static String g_uplinkQueue[UPLINK_QUEUE_CAP];
static size_t g_uplinkHead = 0, g_uplinkTail = 0, g_uplinkCount = 0;

struct PendingDownlink {
  bool     active;
  String   consultationId;
  String   messageId;
  String   payload;
  uint8_t  attempts;
  uint32_t nextAttemptMs;
  bool     simAckDue;
};
static constexpr size_t DOWNLINK_QUEUE_CAP = 6;
static PendingDownlink g_dlQueue[DOWNLINK_QUEUE_CAP];

// ---- Networking & Radio Objects ----
static WiFiClientSecure g_tlsClient;
static PubSubClient     g_mqtt(g_tlsClient);
#if !SIM_LORA_LOOPBACK
static SX1278           g_radio = new Module(PIN_LORA_NSS, PIN_LORA_DIO0, PIN_LORA_RST, PIN_LORA_DIO1, SPI);
static volatile bool    g_loraRxFlag = false;
static bool             g_loraReady  = false;
static String           g_loraRxBuf;
static uint32_t         g_lastChunkMs = 0;
#endif

static String   g_serialLine;
static uint32_t g_lastMqttRetryMs = 0;
static uint32_t g_mqttBackoffMs   = 2000;
static uint32_t g_lastHeartbeatMs = 0;

#if !SIM_LORA_LOOPBACK
static void IRAM_ATTR onDio0Rise() {
  g_loraRxFlag = true;
}

static void enterLoraRx() {
  if (!g_loraReady) return;
  g_loraRxFlag = false;
  g_radio.setPacketReceivedAction(onDio0Rise);
  g_radio.startReceive();
}

static bool initLora() {
  SPI.begin(PIN_LORA_SCK, PIN_LORA_MISO, PIN_LORA_MOSI, PIN_LORA_NSS);
  int st = g_radio.begin(RF_FREQ_MHZ, RF_BW_KHZ, RF_SF, RF_CR, RF_SYNC_WORD, RF_TX_POWER_DBM, RF_PREAMBLE);
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("[LoRa] Init failed (%d)\n", st);
    g_loraReady = false;
    return false;
  }
  g_radio.setCRC(true);
  g_radio.setCurrentLimit(RF_CURR_LIM_MA);
  g_loraReady = true;
  enterLoraRx();
  Serial.println("[LoRa] SX1278 ready (433 MHz SF10 BW125 SW=0x42)");
  return true;
}

static bool loraSendFrame(const String& jsonLine) {
  if (!g_loraReady) return false;
  String frame = jsonLine;
  if (!frame.endsWith("\n")) frame += '\n';
  g_radio.clearDio0Action();
  bool ok = true;
  for (size_t off = 0; off < frame.length(); off += LORA_CHUNK_SIZE) {
    size_t len = min(LORA_CHUNK_SIZE, frame.length() - off);
    String chunk = frame.substring(off, off + len);
    int st = g_radio.transmit(chunk);
    if (st != RADIOLIB_ERR_NONE) {
      Serial.printf("[LoRa] TX chunk failed (%d)\n", st);
      ok = false;
      break;
    }
    if (off + LORA_CHUNK_SIZE < frame.length()) delay(CHUNK_GAP_MS);
  }
  enterLoraRx();
  return ok;
}
#endif

static void enqueueUplink(const String& json) {
  if (g_uplinkCount >= UPLINK_QUEUE_CAP) {
    // Drop oldest to preserve newest emergencies
    g_uplinkHead = (g_uplinkHead + 1) % UPLINK_QUEUE_CAP;
    g_uplinkCount--;
    Serial.println("[Queue] Uplink full — dropped oldest item");
  }
  g_uplinkQueue[g_uplinkTail] = json;
  g_uplinkTail = (g_uplinkTail + 1) % UPLINK_QUEUE_CAP;
  g_uplinkCount++;
}

static bool publishUplinkNowOrQueue(const String& json) {
  if (g_mqtt.connected()) {
    if (g_mqtt.publish(TOPIC_UPLINK.c_str(), json.c_str(), false)) {
      Serial.print("[AWS TX -> uplink] ");
      Serial.println(json);
      return true;
    }
  }
  Serial.println("[Queue] Offline — buffered uplink for retry");
  enqueueUplink(json);
  return false;
}

static void flushUplinkQueue() {
  while (g_mqtt.connected() && g_uplinkCount > 0) {
    const String& item = g_uplinkQueue[g_uplinkHead];
    if (g_mqtt.publish(TOPIC_UPLINK.c_str(), item.c_str(), false)) {
      Serial.println("[Queue] Flushed buffered uplink to AWS IoT Core");
      g_uplinkHead = (g_uplinkHead + 1) % UPLINK_QUEUE_CAP;
      g_uplinkCount--;
      delay(40);
    } else {
      break;
    }
  }
}

static void queueDownlink(const String& cid, const String& msgId, const String& payload) {
  for (size_t i = 0; i < DOWNLINK_QUEUE_CAP; i++) {
    if (g_dlQueue[i].active && g_dlQueue[i].consultationId == cid && g_dlQueue[i].messageId == msgId) {
      Serial.println("[Downlink] Duplicate ignored: " + cid);
      return;
    }
  }
  for (size_t i = 0; i < DOWNLINK_QUEUE_CAP; i++) {
    if (!g_dlQueue[i].active) {
      g_dlQueue[i] = {true, cid, msgId, payload, 0, millis(), false};
      // Confirm to AWS immediately that gateway accepted downlink
      JsonDocument ack;
      ack["type"] = "gateway_downlink_ack";
      ack["consultationId"] = cid;
      ack["messageId"] = msgId;
      ack["rfAttempts"] = 0;
      String out;
      serializeJson(ack, out);
      publishUplinkNowOrQueue(out);
      return;
    }
  }
  Serial.println("[Downlink] Queue full — cannot store " + cid);
}

static void markDownlinkAckedByAnm(const String& cid) {
  for (size_t i = 0; i < DOWNLINK_QUEUE_CAP; i++) {
    if (g_dlQueue[i].active && g_dlQueue[i].consultationId == cid) {
      g_dlQueue[i].active = false;
      Serial.println("[Downlink] Confirmed delivered to ANM: " + cid);
    }
  }
  JsonDocument up;
  up["type"] = "anm_response_ack";
  up["consultationId"] = cid;
  String out;
  serializeJson(up, out);
  publishUplinkNowOrQueue(out);
}

static void processDownlinkQueue() {
  uint32_t now = millis();
  for (size_t i = 0; i < DOWNLINK_QUEUE_CAP; i++) {
    PendingDownlink& dl = g_dlQueue[i];
    if (!dl.active || (int32_t)(now - dl.nextAttemptMs) < 0) continue;

#if SIM_LORA_LOOPBACK
    if (!dl.simAckDue) {
      Serial.println("[SIM LoRa TX -> ANM] " + dl.payload);
      dl.attempts++;
      dl.simAckDue = true;
      dl.nextAttemptMs = now + 1500;
    } else {
      Serial.println("[SIM LoRa RX <- ANM] response_ack for " + dl.consultationId);
      markDownlinkAckedByAnm(dl.consultationId);
    }
#else
    if (dl.attempts >= 3) {
      Serial.println("[Downlink] Max LoRa retries reached for " + dl.consultationId);
      dl.active = false;
      continue;
    }
    Serial.printf("[LoRa Downlink TX] %s (attempt %u/3)\n", dl.consultationId.c_str(), dl.attempts + 1);
    loraSendFrame(dl.payload);
    dl.attempts++;
    dl.nextAttemptMs = now + 8000;
#endif
  }
}

static void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  String t(topic);
  String msg;
  msg.reserve(length + 1);
  for (unsigned int i = 0; i < length; i++) msg += static_cast<char>(payload[i]);

  Serial.print("[AWS RX <- ");
  Serial.print(t);
  Serial.print("] ");
  Serial.println(msg);

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, msg);
  if (err) {
    Serial.println("[AWS RX] JSON parse error");
    return;
  }

  if (t == TOPIC_ACK) {
    // AWS persisted uplink -> send LoRa ACK back to ANM node!
    String cid = doc["consultationId"] | "";
    if (!cid.isEmpty()) {
      String loraAck = "{\"type\":\"ack\",\"version\":1,\"id\":\"" + cid + "\",\"status\":\"received\"}";
#if SIM_LORA_LOOPBACK
      Serial.println("[SIM LoRa TX -> ANM] " + loraAck);
#else
      loraSendFrame(loraAck);
#endif
    }
    return;
  }

  if (t == TOPIC_DOWNLINK) {
    String cid = doc["consultationId"] | doc["id"] | "";
    String msgId = doc["messageId"] | String(millis());
    if (!cid.isEmpty()) {
      queueDownlink(cid, msgId, msg);
    }
  }
}

static void handleIncomingAnmFrame(const String& line) {
  Serial.println("[ANM RX] " + line);
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, line);
  if (err) {
    Serial.println("[ANM RX] Ignored invalid JSON");
    return;
  }
  String type = doc["type"] | "consultation";
  if (type == "response_ack" || type == "anm_response_ack") {
    String cid = doc["consultationId"] | doc["id"] | "";
    if (!cid.isEmpty()) markDownlinkAckedByAnm(cid);
    return;
  }
  // Forward consultation (plain OR encrypted secure_payload) directly to AWS IoT Core
  publishUplinkNowOrQueue(line);
}

static void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[WiFi] Connecting to %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(300);
    Serial.print('.');
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WiFi] Connected, IP: ");
    Serial.println(WiFi.localIP());
    // NTP time sync required for TLS X.509 certificate verification
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    uint32_t tStart = millis();
    while (time(nullptr) < 1700000000UL && millis() - tStart < 10000) delay(200);
  }
}

static void ensureMqtt() {
  if (g_mqtt.connected()) return;
  uint32_t now = millis();
  if (now - g_lastMqttRetryMs < g_mqttBackoffMs) return;
  g_lastMqttRetryMs = now;

  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
    if (WiFi.status() != WL_CONNECTED) return;
  }

  Serial.print("[AWS IoT] Connecting mTLS to ");
  Serial.println(AWS_IOT_ENDPOINT);
  // cleanSession = false keeps QoS 1 downlinks queued in AWS while gateway is briefly offline
  if (g_mqtt.connect(AWS_IOT_THING_NAME, nullptr, nullptr, nullptr, 0, false, nullptr, false)) {
    Serial.println("[AWS IoT] Connected!");
    g_mqtt.subscribe(TOPIC_DOWNLINK.c_str(), 1);
    g_mqtt.subscribe(TOPIC_ACK.c_str(), 1);
    g_mqttBackoffMs = 2000;
    flushUplinkQueue();
  } else {
    Serial.printf("[AWS IoT] Connect failed rc=%d (retry in %lu ms)\n", g_mqtt.state(), (unsigned long)g_mqttBackoffMs);
    g_mqttBackoffMs = min(g_mqttBackoffMs * 2UL, 30000UL);
  }
}

static void handleSerialCmd(String& line) {
  line.trim();
  if (line.isEmpty()) return;

  if (line == "test_emergency") {
    String sample =
        "{\"type\":\"consultation\",\"version\":1,\"consultationId\":\"SC-TEST-9001\","
        "\"messageId\":\"sim-" + String(millis()) + "\",\"mode\":\"hybrid\",\"isDemo\":false,"
        "\"patient\":{\"name\":\"Test Patient\",\"age\":54,\"sex\":\"Female\",\"weight\":58.5},"
        "\"observations\":{\"vitals\":{\"temp\":39.4,\"spo2\":89,\"bpSys\":182,\"bpDia\":112,\"hr\":128,\"resp\":30},"
        "\"symptoms\":[\"Fever\",\"Difficulty breathing\"],\"priority\":\"emergency\","
        "\"priorityReasons\":[\"SpO2 below 90%\",\"Very high blood pressure\"]}}";
    handleIncomingAnmFrame(sample);
    return;
  }
  if (line.startsWith("{")) {
    handleIncomingAnmFrame(line);
    return;
  }
  Serial.println("[Help] Send `test_emergency` or a raw consultation JSON line.");
}

void setup() {
  Serial.begin(115200);
  delay(200);

  TOPIC_UPLINK   = String("aaroh/v1/gateways/") + AWS_IOT_THING_NAME + "/uplink";
  TOPIC_DOWNLINK = String("aaroh/v1/gateways/") + AWS_IOT_THING_NAME + "/downlink";
  TOPIC_ACK      = String("aaroh/v1/gateways/") + AWS_IOT_THING_NAME + "/ack";

  g_tlsClient.setCACert(AWS_ROOT_CA);
  g_tlsClient.setCertificate(AWS_DEVICE_CERT);
  g_tlsClient.setPrivateKey(AWS_PRIVATE_KEY);
  g_mqtt.setServer(AWS_IOT_ENDPOINT, AWS_IOT_PORT);
  g_mqtt.setBufferSize(4096);
  g_mqtt.setKeepAlive(45);
  g_mqtt.setCallback(onMqttMessage);

#if SIM_LORA_LOOPBACK
  Serial.println("[BOOT] SIM_LORA_LOOPBACK=1 (Testing two-way AWS loop WITHOUT physical LoRa)");
  Serial.println("[BOOT] Type `test_emergency` in Serial Monitor to send a test case to AWS.");
#else
  initLora();
#endif

  connectWiFi();
  ensureMqtt();
}

void loop() {
  ensureMqtt();
  g_mqtt.loop();

  // Serial commands (manual inject / bench testing)
  while (Serial.available() > 0) {
    char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      handleSerialCmd(g_serialLine);
      g_serialLine = "";
    } else if (c != '\r' && g_serialLine.length() < MAX_FRAME_LEN) {
      g_serialLine += c;
    }
  }

#if !SIM_LORA_LOOPBACK
  if (g_loraReady && g_loraRxFlag) {
    g_loraRxFlag = false;
    String chunk;
    int st = g_radio.readData(chunk);
    if (st == RADIOLIB_ERR_NONE) {
      g_lastChunkMs = millis();
      if (g_loraRxBuf.length() + chunk.length() >= MAX_FRAME_LEN) {
        g_loraRxBuf = "";
      } else {
        g_loraRxBuf += chunk;
        int nl;
        while ((nl = g_loraRxBuf.indexOf('\n')) >= 0) {
          String frame = g_loraRxBuf.substring(0, nl);
          g_loraRxBuf.remove(0, nl + 1);
          frame.trim();
          if (!frame.isEmpty()) handleIncomingAnmFrame(frame);
        }
      }
    }
    enterLoraRx();
  }
  if (!g_loraRxBuf.isEmpty() && millis() - g_lastChunkMs > RX_STALE_MS) {
    g_loraRxBuf = "";
  }
#endif

  processDownlinkQueue();

  // Periodic gateway heartbeat every 60 s
  if (g_mqtt.connected() && millis() - g_lastHeartbeatMs > 60000UL) {
    g_lastHeartbeatMs = millis();
    JsonDocument hb;
    hb["type"] = "gateway_status";
    hb["simLoopback"] = (bool)SIM_LORA_LOOPBACK;
    hb["freeHeap"] = ESP.getFreeHeap();
    hb["uptimeS"] = millis() / 1000UL;
    String out;
    serializeJson(hb, out);
    g_mqtt.publish(TOPIC_UPLINK.c_str(), out.c_str(), false);
  }
}
