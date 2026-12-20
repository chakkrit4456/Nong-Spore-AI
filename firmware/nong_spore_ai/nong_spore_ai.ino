/************************************************************
 * NONG SPORE AI - ESP32 Mushroom House Controller (v2)
 *
 * ฮาร์ดแวร์ (เหมือน spore.ino เดิม ไม่ต้องเปลี่ยนสาย)
 *   DHT11 x2          : GPIO4, GPIO5
 *   รีเลย์พัดลม x2     : GPIO26, GPIO27 (Active-LOW)
 *   รีเลย์กดปุ่มพ่นหมอก : GPIO25 (Active-LOW)
 *   LCD I2C 16x2      : SDA GPIO21, SCL GPIO22, address 0x27
 *
 * ส่งข้อมูลผ่านอินเทอร์เน็ตไปที่ https://nong-spore.itdev.in.th
 * ใช้ Wi-Fi วงไหนก็ได้ที่ออกเน็ตได้ ไม่ต้องอยู่วง LAN เดียวกับเซิร์ฟเวอร์
 * หน้าเว็บเห็นข้อมูลแบบเรียลไทม์ (บอร์ดส่งทุก 5 วินาที)
 *
 * ก่อนอัปโหลด: คัดลอก config.example.h เป็น config.h แล้วใส่ Wi-Fi และ DEVICE_TOKEN
 *
 * ไลบรารีที่ต้องติดตั้ง (Arduino IDE > Library Manager)
 *   - DHT sensor library (Adafruit) + Adafruit Unified Sensor
 *   - LiquidCrystal I2C (Frank de Brabander)
 *   - ArduinoJson (Benoit Blanchon) เวอร์ชัน 7
 * บอร์ด: ESP32 Dev Module (esp32 by Espressif)
 ************************************************************/

#include <WiFi.h>
#include <WiFiMulti.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include "config.h"

#define FW_VERSION "2.0"

// ================= PIN =================
#define DHT_PIN_1 4
#define DHT_PIN_2 5
#define DHT_TYPE DHT11

#define FAN1_PIN 26
#define FAN2_PIN 27
#define MIST_PIN 25

#define RELAY_ON LOW
#define RELAY_OFF HIGH

#define LCD_SDA 21
#define LCD_SCL 22
#define LCD_ADDRESS 0x27

// ================= TIMING =================
const unsigned long SENSOR_INTERVAL = 2500;   // อ่าน DHT11 (ต้องไม่ถี่กว่า 1 วินาที)
const unsigned long SERVER_INTERVAL = 5000;   // ส่งขึ้นเว็บ (เรียลไทม์)
const unsigned long WIFI_RETRY      = 15000;  // ลองต่อ Wi-Fi ใหม่เมื่อหลุด
const unsigned long LCD_INTERVAL    = 1000;
const uint16_t      HTTP_TIMEOUT_MS = 8000;

// ================= OBJECT =================
DHT dht1(DHT_PIN_1, DHT_TYPE);
DHT dht2(DHT_PIN_2, DHT_TYPE);
LiquidCrystal_I2C lcd(LCD_ADDRESS, 16, 2);
WiFiMulti wifiMulti;
WiFiClientSecure tlsClient;

struct WifiCred { const char* ssid; const char* pass; };
const WifiCred WIFI_NETWORKS[] = WIFI_LIST;

// ================= SETTINGS (เว็บเปลี่ยนได้) =================
float tempOn = 30.0;
float tempOff = 28.0;
bool autoMode = true;

// เกณฑ์เครื่องพ่นหมอก (ตรงกับที่หน้าเว็บแสดง)
const float MIST_ON_HUM = 75.0;
const float MIST_OFF_HUM = 85.0;

// ================= STATE =================
bool fanState = false;
// บอร์ดสั่งเครื่องพ่นหมอกด้วยการ "กดปุ่มสลับ" จึงรู้สถานะจริงไม่ได้
// เริ่มต้นถือว่าปิดอยู่: ต้องปิดเครื่องพ่นหมอกด้วยมือก่อนเปิดบอร์ดทุกครั้ง
bool mistState = false;
bool sensorError = true;   // ยังไม่เคยอ่านค่าได้

float temp1 = NAN, temp2 = NAN, hum1 = NAN, hum2 = NAN;
float avgTemp = NAN, avgHum = NAN;

unsigned long lastSensorRead = 0;
unsigned long lastServerSend = 0;
unsigned long lastWiFiTry = 0;
unsigned long lastLCDUpdate = 0;
unsigned long fanStartedAt = 0;
unsigned long fanOnSec = 0;

// สถานะการเชื่อมต่อที่แสดงบนจอ: OK=ส่งถึงเว็บ, --=ไม่มี Wi-Fi, ER=ส่งไม่สำเร็จ, TK=token ผิด
const char* netStatus = "--";
int lastHttpCode = 0;
unsigned long okCount = 0, failCount = 0;

// ================= RELAY =================
void setFan(bool state) {
  if (state == fanState) return;
  fanState = state;
  digitalWrite(FAN1_PIN, state ? RELAY_ON : RELAY_OFF);
  digitalWrite(FAN2_PIN, state ? RELAY_ON : RELAY_OFF);

  if (state) {
    fanStartedAt = millis();
  } else if (fanStartedAt != 0) {
    fanOnSec += (millis() - fanStartedAt) / 1000;
    fanStartedAt = 0;
  }
  Serial.printf("Fan: %s\n", state ? "ON" : "OFF");
}

unsigned long fanTotalSec() {
  return fanOnSec + (fanStartedAt != 0 ? (millis() - fanStartedAt) / 1000 : 0);
}

// จำลองการกดปุ่มเครื่องพ่นหมอก 1 ครั้ง (สลับเปิด/ปิด)
void pressMistButton() {
  digitalWrite(MIST_PIN, RELAY_ON);
  delay(300);
  digitalWrite(MIST_PIN, RELAY_OFF);
  delay(200);
}

void setMist(bool state) {
  if (state == mistState) return;
  pressMistButton();
  mistState = state;
  Serial.printf("Mist Maker: %s\n", mistState ? "ON" : "OFF");
}

// ================= SENSOR =================
bool validReading(float t, float h) {
  return !isnan(t) && !isnan(h) && t > -10 && t < 70 && h >= 0 && h <= 100;
}

void readSensors() {
  temp1 = dht1.readTemperature();
  hum1 = dht1.readHumidity();
  temp2 = dht2.readTemperature();
  hum2 = dht2.readHumidity();

  bool ok1 = validReading(temp1, hum1);
  bool ok2 = validReading(temp2, hum2);
  if (!ok1) { temp1 = NAN; hum1 = NAN; }
  if (!ok2) { temp2 = NAN; hum2 = NAN; }

  if (!ok1 || !ok2) {
    sensorError = true;
    Serial.printf("ERROR: DHT11 %s%s\n", ok1 ? "" : "#1(GPIO4) ", ok2 ? "" : "#2(GPIO5)");
    return;   // ไม่สลับพัดลม/เครื่องพ่นหมอก คงสถานะเดิมไว้
  }

  sensorError = false;
  avgTemp = (temp1 + temp2) / 2.0;
  avgHum = (hum1 + hum2) / 2.0;

  Serial.printf("T1 %.1f H1 %.0f | T2 %.1f H2 %.0f | avg %.1fC %.0f%% | Fan %s Mist %s | %s\n",
                temp1, hum1, temp2, hum2, avgTemp, avgHum,
                fanState ? "ON" : "OFF", mistState ? "ON" : "OFF", autoMode ? "AUTO" : "MANUAL");
}

// ================= LOCAL CONTROL =================
// ควบคุมในบอร์ดเอง ทำงานต่อได้แม้เน็ตหลุด
void controlSystem() {
  if (sensorError || !autoMode) return;

  if (avgTemp >= tempOn) setFan(true);
  else if (avgTemp <= tempOff) setFan(false);

  if (avgHum < MIST_ON_HUM) setMist(true);
  else if (avgHum >= MIST_OFF_HUM) setMist(false);
}

// ================= WIFI =================
void setupWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(false);   // ลดความหน่วง ให้ส่งข้อมูลได้สม่ำเสมอ
  for (const WifiCred& w : WIFI_NETWORKS) {
    wifiMulti.addAP(w.ssid, w.pass);
  }
}

void ensureWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  netStatus = "--";
  unsigned long now = millis();
  if (lastWiFiTry != 0 && now - lastWiFiTry < WIFI_RETRY) return;
  lastWiFiTry = now;

  Serial.println("Connecting WiFi...");
  if (wifiMulti.run(8000) == WL_CONNECTED) {
    Serial.printf("WiFi OK: %s  IP %s  RSSI %d dBm\n",
                  WiFi.SSID().c_str(), WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else {
    Serial.println("WiFi not connected, will retry");
  }
}

// ================= SERVER =================
void applySettings(JsonDocument& res) {
  if (res["auto"].is<bool>()) {
    bool a = res["auto"].as<bool>();
    if (a != autoMode) Serial.printf("Mode: %s\n", a ? "AUTO" : "MANUAL");
    autoMode = a;
  }
  float on = tempOn, off = tempOff;
  if (res["tempOn"].is<float>() || res["tempOn"].is<int>()) on = res["tempOn"].as<float>();
  if (res["tempOff"].is<float>() || res["tempOff"].is<int>()) off = res["tempOff"].as<float>();
  if (off < on && on <= 50 && off >= 10) {   // กันค่าผิดพลาด
    tempOn = on;
    tempOff = off;
  }
  if (!autoMode && res["fan"].is<bool>()) {
    setFan(res["fan"].as<bool>());   // โหมดสั่งเองจากหน้าเว็บ
  }
}

void sendToServer() {
  if (WiFi.status() != WL_CONNECTED) {
    netStatus = "--";
    return;
  }

  JsonDocument doc;
  // ค่าที่อ่านไม่ได้จะถูกส่งเป็น null (เว็บจะแสดงว่าเซนเซอร์ตัวนั้นมีปัญหา)
  doc["sensor1_temp"] = temp1;
  doc["sensor1_hum"] = hum1;
  doc["sensor2_temp"] = temp2;
  doc["sensor2_hum"] = hum2;
  doc["sensorOk"] = !sensorError;
  if (!sensorError) {
    doc["temp"] = avgTemp;
    doc["hum"] = avgHum;
  }
  doc["fan"] = fanState;
  doc["mist"] = mistState;
  doc["auto"] = autoMode;
  doc["tempOn"] = tempOn;
  doc["tempOff"] = tempOff;
  doc["rssi"] = WiFi.RSSI();
  doc["uptime"] = millis() / 1000;
  doc["fanOnSec"] = fanTotalSec();
  doc["fw"] = FW_VERSION;

  String payload;
  serializeJson(doc, payload);

  HTTPClient http;
  http.setReuse(true);            // ใช้การเชื่อมต่อ HTTPS เดิมซ้ำ ส่งเร็วขึ้น
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  if (!http.begin(tlsClient, SERVER_URL)) {
    Serial.println("HTTP begin failed");
    netStatus = "ER";
    failCount++;
    return;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", DEVICE_TOKEN);
  http.setUserAgent("NongSporeAI-ESP32/" FW_VERSION);

  int code = http.POST(payload);
  lastHttpCode = code;

  if (code == HTTP_CODE_OK || code == HTTP_CODE_CREATED) {
    netStatus = "OK";
    okCount++;
    JsonDocument res;
    if (!deserializeJson(res, http.getString())) applySettings(res);
  } else {
    failCount++;
    netStatus = (code == 401) ? "TK" : "ER";
    if (code > 0) {
      Serial.printf("Server HTTP %d %s\n", code,
                    code == 401 ? "(DEVICE_TOKEN ไม่ตรงกับเซิร์ฟเวอร์)" :
                    code == 403 ? "(Cloudflare บล็อก ดู WAF/Bot Fight Mode)" : "");
    } else {
      Serial.printf("HTTP error: %s\n", http.errorToString(code).c_str());
      tlsClient.stop();   // ทิ้งการเชื่อมต่อเก่า รอบหน้าเริ่มใหม่
    }
  }
  http.end();
}

// ================= LCD =================
void lcdLine(uint8_t row, const String& text) {
  String t = text;
  while (t.length() < 16) t += ' ';
  lcd.setCursor(0, row);
  lcd.print(t.substring(0, 16));
}

void updateLCD() {
  if (sensorError) {
    lcdLine(0, isnan(avgTemp) ? "DHT SENSOR ERROR" : "SENSOR ERR " + String(isnan(temp1) ? "#1" : "#2"));
    lcdLine(1, String("Check Sensor W:") + netStatus);
    return;
  }
  lcdLine(0, "T:" + String(avgTemp, 1) + " H:" + String(avgHum, 0) + "%");
  lcdLine(1, String("F:") + (fanState ? "ON" : "OFF") + " M:" + (mistState ? "ON" : "OFF") + " W:" + netStatus);
}

// ================= SETUP =================
void setup() {
  Serial.begin(115200);

  pinMode(FAN1_PIN, OUTPUT);
  pinMode(FAN2_PIN, OUTPUT);
  pinMode(MIST_PIN, OUTPUT);
  digitalWrite(FAN1_PIN, RELAY_OFF);
  digitalWrite(FAN2_PIN, RELAY_OFF);
  digitalWrite(MIST_PIN, RELAY_OFF);

  dht1.begin();
  dht2.begin();

  Wire.begin(LCD_SDA, LCD_SCL);
  lcd.init();
  lcd.backlight();
  lcdLine(0, "NONG SPORE AI");
  lcdLine(1, "v" FW_VERSION " Starting...");

  // Cloudflare เปลี่ยนใบรับรองเป็นระยะ จึงไม่ตรึงใบรับรองไว้ในบอร์ด
  // การส่งข้อมูลยังเข้ารหัส HTTPS และเซิร์ฟเวอร์ยืนยันบอร์ดด้วย DEVICE_TOKEN
  tlsClient.setInsecure();
  tlsClient.setHandshakeTimeout(15);

  setupWiFi();
  lcdLine(1, "Connecting WiFi");
  ensureWiFi();

  Serial.println("NONG SPORE AI v" FW_VERSION " STARTED");
  Serial.println("Server: " SERVER_URL);
  Serial.println("Mist state assumed OFF (turn mist maker off by hand before power-on)");
  delay(1200);   // ให้ DHT11 พร้อมก่อนอ่านครั้งแรก
}

// ================= LOOP =================
void loop() {
  unsigned long now = millis();

  if (now - lastSensorRead >= SENSOR_INTERVAL || lastSensorRead == 0) {
    lastSensorRead = now;
    readSensors();
    controlSystem();
  }

  ensureWiFi();

  if (now - lastServerSend >= SERVER_INTERVAL) {
    lastServerSend = now;
    sendToServer();
  }

  if (now - lastLCDUpdate >= LCD_INTERVAL) {
    lastLCDUpdate = now;
    updateLCD();
  }

  delay(10);
}
