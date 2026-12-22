/*
  ---------------------------------------------------------------------------
  Feather M0 (SAMD21) RC Transmitter
  LoRa + Physical Trims + Bind (D9) + Throttle Safety + ESC Calibration Override (D5)
  + FRAM-backed Models (rates/expo/subtrim/endpoints/bind)
  + USB Config Mode (hold D9 + D5 on boot) for GUI READ/WRITE/INFO/RANGE
  ---------------------------------------------------------------------------

  HOW TO USE
  ----------
  • Normal: Power up with throttle low → LED solid → sending.
  • Safety Lock: Power up throttle high → LED fast blink → sends nothing.
  • ESC Calibration: Power up throttle high + hold D5/aileron-right trim → LED 3x flash → solid → sends throttle immediately.
  • Bind Mode: Hold D9 LOW on boot → LED slow blink → sends BindPacket repeatedly.
  • Config Mode (GUI): Hold BOTH D9 + D5 LOW on boot → LED slow blink, USB answers PING/READ/WRITE.
  • Buddy link fault: ESP32 silent for 3 s at boot → three falling beeps, LED on with two
    quick blinks off every 2 s, flies solo without the buddy box (a radio last set as
    Student stays silent instead).
  • Setup Mode: Hold BOTH rudder trims on boot → OLED setup menu, no LoRa transmit.

  BIG PICTURE FOR BEGINNERS
  -------------------------
  This sketch runs the handheld radio transmitter.

  Every pass through loop() in normal mode does the same basic job:

    1. Read the four stick/gimbal analog voltages.
    2. Convert each reading into a servo-style pulse width, normally 1000-2000us.
    3. Apply the active model's rates, expo, reverse, endpoints, and trims.
    4. Put those four channel values into a small ControlPacket struct.
    5. Send that packet to the airplane receiver with the RFM95 LoRa radio.

  The control loop is intentionally simple and fast. Features that could slow
  down control response, such as OLED drawing or USB configuration, are kept in
  separate boot modes. The buzzer timer below is written as a non-blocking state
  machine so it can beep without pausing radio packets.
*/

#include <SPI.h>
#include <RH_RF95.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "tx_config.h"
#include "aux_channels.h"
#include "mode_rates.h"

// Bind = trim-save button (CH7 pulse) in every standard build.
#include "bind_trim_save.h"
BindTrimSave::Button bindTrimSave;
bool bindTrimSaveWasPulsing = false;

#ifdef TXV3_BUDDY_BUILD
bool txv3BuddyBegin(uint32_t timeoutMs);
bool txv3BuddyLinkFault();
void txv3BuddyService();
bool txv3BuddyIsStudent();
bool txv3BuddyIsUnconfigured();
void txv3BuddyPublishLocal(uint16_t rud, uint16_t ail, uint16_t ele, uint16_t thr, uint8_t aux);
bool txv3BuddySelectChannels(uint16_t &rud, uint16_t &ail, uint16_t &ele, uint16_t &thr, uint8_t &aux);
#endif

// The implementation is compiled once in tx_config.cpp. This translation unit
// needs only the declarations/macros for the legacy bind record.
#include <FlashStorage_SAMD.hpp>
#define HAVE_FLASH 1

// ---------------- LED Modes ----------------
// The transmitter has one built-in LED. Instead of scattering raw blink timings
// through the code, we use these names and let driveBlink() do the actual work.
enum LedMode : uint8_t { LED_SOLID, LED_FAST, LED_SLOW, LED_LINK_FAULT };

// ---------------- LoRa Pins ----------------
// These are the wires between the Feather M0 and the RFM95 radio module.
//
// CS  = chip select. The microcontroller pulls this low when talking to RFM95.
// INT = interrupt from the radio. The RadioHead library uses it internally.
// RST = reset line. We pulse this at boot to put the radio in a known state.
#define RFM95_CS   8
#define RFM95_INT  3
#define RFM95_RST  4
#define RF95_FREQ  915.0
RH_RF95 rf95(RFM95_CS, RFM95_INT);

// ---------------- Buttons -----------------
#ifndef LED_BUILTIN
  #define LED_BUILTIN 13
#endif
// Boot combinations select operating modes. In normal operation a 1 s Bind
// hold is the trim-save button (CH7); see bind_trim_save.h.
// Holding different combinations
// chooses a different operating mode before normal control packets start.
#define PIN_BIND_BTN 9   // Bind Mode (hold at boot)
#define PIN_ESC_BTN  5   // ESC Calibration Override (shared with aileron-right trim at boot)

// ---------------- Gimbals -----------------
// The gimbals are potentiometers. analogRead() converts each voltage into a
// number from roughly 0 to 1023. adcToNorm() later turns that into -1.0..+1.0.
const uint8_t PIN_THR = A3;
const uint8_t PIN_AIL = A1;
const uint8_t PIN_ELE = A2;
const uint8_t PIN_RUD = A0;

// ---------------- Physical Trims -----------------
// Each trim button nudges the matching surface slightly. These are regular
// digital inputs using INPUT_PULLUP, so "pressed" reads LOW, not HIGH.
const uint8_t PIN_TRIM_RUD_L = A4;
const uint8_t PIN_TRIM_RUD_R = 12;
const uint8_t PIN_TRIM_AIL_L = 1;
const uint8_t PIN_TRIM_AIL_R = 5;
const uint8_t PIN_TRIM_ELE_D = 2;
const uint8_t PIN_TRIM_ELE_U = 0;
const int16_t TRIM_STEP_US = 5;
const int16_t TRIM_MIN_US = -500;
const int16_t TRIM_MAX_US = 500;
const uint16_t TRIM_FIRST_REPEAT_MS = 450;
const uint16_t TRIM_REPEAT_MS = 140;

// ---------------- Flight Timer / Buzzer -----------------
// The buzzer is used as a simple "land soon" reminder. We count only actual
// throttle-on time, not wall-clock time. This avoids penalizing long glides.
const uint8_t PIN_BUZZER = 11;
const uint16_t THROTTLE_TIMER_ON_US = 1080;
const uint32_t FIRST_THROTTLE_ALARM_MS = 5UL * 60UL * 1000UL;
const uint32_t REPEAT_THROTTLE_ALARM_MS = 60UL * 1000UL;

// A beep pattern is a small script. Each row says:
//   frequency to play, how long to play it, and how long to wait afterward.
// updateBuzzer() walks through these rows without using delay().
struct BeepStep {
  uint16_t freqHz;
  uint16_t durationMs;
  uint16_t gapMs;
};

const BeepStep FIVE_MIN_PATTERN[] = {
  {2000, 360, 180},
  {2800, 360, 180},
  {2000, 360, 180},
  {2800, 900, 280},
  {2000, 360, 180},
  {2800, 360, 180},
  {2000, 360, 180},
  {2800, 1300, 0},
};

const BeepStep ONE_MIN_PATTERN[] = {
  {2600, 360, 240},
  {2600, 360, 360},
  {2600, 360, 240},
  {2600, 360, 0},
};

// Two short high chirps: the Bind trim-save pulse was sent. This confirms the
// transmitter sent it, not that the FC accepted it (the FC LED shows that).
const BeepStep TRIM_SENT_PATTERN[] = {
  {3400, 70, 70},
  {3400, 70, 0},
};

// Throttle safety lock: a falling two-note warning, repeated every 2 s until
// the transmitter is reset with throttle low. The trailing gap is part of the
// pattern, so restarting it whenever the buzzer is idle gives the repeat.
const BeepStep THROTTLE_LOCK_PATTERN[] = {
  {1400, 180, 80},
  {900, 300, 1440},
};

// LoRa radio failed to start: two short LED flashes, then a pause, repeated.
// It looks nothing like the even fast blink of the throttle lock, so a bad
// radio can't be mistaken for a throttle problem.
const uint16_t RADIO_FAIL_PERIOD_MS = 1400;
bool radioFailLedOn(uint32_t now) {
  const uint32_t t = now % RADIO_FAIL_PERIOD_MS;
  return t < 150 || (t >= 300 && t < 450);
}

// Buddy-box link fault: the ESP32 did not answer at power-up (broken M0-ESP32
// UART, or no ESP32 firmware). The radio still flies solo, but the buddy box,
// student role and Bluetooth simulator link are unavailable.
//   LED: on, with two quick blinks off every 2 s (the flight LED is otherwise
//        solid, and the radio-fail pattern is mostly off, so neither matches).
//   Buzzer: three falling low notes at power-up.
// A radio last set as a Student does not transmit at all (it could be sharing
// a bind code with the instructor's aircraft): it repeats the beeps every 10 s.
const BeepStep LINK_FAULT_PATTERN[] = {
  {1800, 220, 90},
  {1300, 220, 90},
  {900, 420, 0},
};
const uint32_t LINK_FAULT_STUDENT_REPEAT_MS = 10000;
// linkFault: the ESP32 did not answer at power-up. linkFaultStudent: and the
// last role it reported was Student, so this radio stays off the air.
bool linkFault=false, linkFaultStudent=false;
uint32_t linkFaultBeepMs=0;
bool linkFaultLedOn(uint32_t now) {
  const uint32_t t = now % 2000;
  return !(t < 120 || (t >= 240 && t < 360));
}

// ---------------- OLED Setup Menu -----------------
// OLED setup mode is deliberately separate from flight mode. In setup mode the
// transmitter does not start LoRa and does not send packets, so menu work cannot
// move the airplane controls by accident.
const uint8_t OLED_ADDR = 0x3D;
const uint8_t OLED_W = 128;
const uint8_t OLED_H = 64;
Adafruit_SSD1306 display(OLED_W, OLED_H, &Wire, -1);

// ---------------- RC Range ----------------
// RC servos and ESCs are normally commanded with pulse widths around:
//   1000us = one end / throttle low
//   1500us = center
//   2000us = other end / throttle high
const uint16_t RC_MIN = 1000, RC_MID = 1500, RC_MAX = 2000;

// ---------------- ADC Calibration (expo now from model) ----
// Calibration tells the code what analogRead() value means minimum, center,
// and maximum for each stick. invert flips a channel if the physical pot moves
// opposite the desired direction.
struct Cal {
  int minV, midV, maxV; bool invert;
  constexpr Cal(int a=0,int b=512,int c=1023,bool inv=false)
    : minV(a), midV(b), maxV(c), invert(inv) {}
};
Cal calThr{0,512,1023,true };
Cal calAil{0,512,1023,false};
Cal calEle{0,512,1023,false};
Cal calRud{0,512,1023,false};

// ---------------- Packets -----------------
// These structs describe the bytes that go over the air.
//
// __attribute__((packed)) is important: it tells the compiler not to insert
// padding bytes between fields. The receiver expects this exact byte layout.
struct __attribute__((packed)) ControlPacket {
  uint16_t ch_rud, ch_ail, ch_ele, ch_thr;
  uint16_t flags;  // bindCode + optional high bit for ESC mode
  uint8_t aux_flags;
  uint16_t seq;
};
struct __attribute__((packed)) BindPacket {
  uint32_t magic; uint16_t code; uint16_t _pad;
};
#define BIND_MAGIC 0x42494E44UL  // 'BIND'

// ---------------- Bind Store (legacy fallback) --------------
// Newer model data lives in FRAM through tx_config.h/cpp. This legacy flash
// bind store is kept as a fallback so older/unconfigured transmitters can still
// generate and remember a bind code.
struct __attribute__((packed)) BindStore {
  uint32_t magic; uint16_t bindCode; uint16_t _pad;
};
#if HAVE_FLASH
  FlashStorage(BIND_STORE, BindStore);
#endif
BindStore g_bind = {0, 0, 0};
static inline void saveBind(const BindStore &v_in) {
#if HAVE_FLASH
  BindStore v = v_in; BIND_STORE.write(v);
#endif
}
static inline void loadBind() {
#if HAVE_FLASH
  BindStore v; BIND_STORE.read(v);
  if (v.magic == BIND_MAGIC && v.bindCode != 0) { g_bind = v; return; }
#endif
  g_bind.magic = 0; g_bind.bindCode = 0;
}
#ifdef TXV3_BUDDY_BUILD
// ---------------- Last ESP32 role (for a link fault) --------------
// The ESP32 holds the real role. The M0 keeps a copy of the last role it was
// told, so that if the link later fails it knows whether it is a Student radio
// (which must not transmit). Written only when the role changes.
struct __attribute__((packed)) RoleStore {
  uint32_t magic; uint8_t role; uint8_t _pad[3];
};
#define ROLE_MAGIC 0x524F4C45UL  // 'ROLE'
#if HAVE_FLASH
  FlashStorage(ROLE_STORE, RoleStore);
#endif
static inline uint8_t loadLastRole() {
#if HAVE_FLASH
  RoleStore v; ROLE_STORE.read(v);
  if (v.magic == ROLE_MAGIC) return v.role;
#endif
  return TXV3_UNKNOWN;
}
static inline void saveLastRole(uint8_t role) {
#if HAVE_FLASH
  if (loadLastRole() == role) return;   // spare the flash
  RoleStore v = {ROLE_MAGIC, role, {0, 0, 0}};
  ROLE_STORE.write(v);
#endif
}
#endif

static inline uint16_t generateBindCode() {
  randomSeed(analogRead(PIN_THR) ^ analogRead(PIN_AIL) ^ micros());
  uint16_t c = (uint16_t)random(1, 65535);
  return c ? c : 1;
}
static inline void ensureBindCode() {
  if (g_bind.magic != BIND_MAGIC || g_bind.bindCode == 0) {
    g_bind.magic = BIND_MAGIC; g_bind.bindCode = generateBindCode();
    saveBind(g_bind);
  }
}

// ---------------- Helpers -----------------
// Exponential moving average. This smooths sudden changes a little:
//   alpha close to 1.0 = faster response
//   alpha closer to 0.0 = smoother/slower response
static inline uint16_t emaU16(uint16_t prev, uint16_t now, float alpha) {
  float y = (1.0f - alpha)*float(prev) + alpha*float(now);
  return (uint16_t)(y + 0.5f);
}
void driveBlink(LedMode m){
  // This function is non-blocking: it checks millis() and changes the LED only
  // when needed. That keeps the main control loop moving quickly.
  static bool on=false; uint32_t now=millis();
  if(m==LED_SOLID){ if(!on){digitalWrite(LED_BUILTIN,HIGH);on=true;} return; }
  if(m==LED_LINK_FAULT){ bool want=linkFaultLedOn(now); if(want!=on){digitalWrite(LED_BUILTIN,want?HIGH:LOW);on=want;} return; }
  uint32_t period=(m==LED_SLOW)?1200:200;
  bool shouldOn=((now%period)<(period/2));
  if(shouldOn!=on){digitalWrite(LED_BUILTIN,shouldOn?HIGH:LOW);on=shouldOn;}
}
void ledTripleFlash(){
  // Used only during boot to acknowledge intentional ESC calibration override.
  // It uses delay(), but that is acceptable here because we are not flying yet.
  for(int i=0;i<3;i++){
    digitalWrite(LED_BUILTIN,HIGH); delay(100);
    digitalWrite(LED_BUILTIN,LOW);  delay(100);
  }
}
float adcToNorm(int raw, const Cal& c, bool throttle=false) {
  // Convert a raw analogRead() number into a normalized stick position.
  //
  // For rudder/aileron/elevator:
  //   center is 0.0, one side is -1.0, the other side is +1.0.
  //
  // For throttle:
  //   the pot has no useful center detent, so we map the whole travel linearly.
  raw = constrain(raw, c.minV, c.maxV);
  if (!throttle) {
    float spanNeg = max(1, c.midV - c.minV);
    float spanPos = max(1, c.maxV - c.midV);
    float x = (raw >= c.midV) ? float(raw - c.midV)/spanPos : -float(c.midV - raw)/spanNeg;
    if (c.invert) x = -x;
    return constrain(x, -1.0f, 1.0f);
  } else {
    float t = float(raw - c.minV) / max(1, (c.maxV - c.minV)); // [0..1]
    if (c.invert) t = 1.0f - t;
    float x = t*2.0f - 1.0f;
    return constrain(x, -1.0f, 1.0f);
  }
}

// ---------------- USB Config Mode protocol helpers -----------
// In config mode, the Python GUI talks to this firmware using short text
// commands over USB serial. The GUI does not know how to directly talk to FRAM;
// instead it asks this firmware to READ and WRITE raw FRAM bytes.
static String gLine;
static uint8_t hexVal(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
  if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
  return 255;
}
static bool parseUint32(const String &tok, uint32_t &out) {
  char *endptr = nullptr;
  const char *c = tok.c_str();
  if (tok.startsWith("0x") || tok.startsWith("0X")) out = strtoul(c, &endptr, 16);
  else out = strtoul(c, &endptr, 10);
  return endptr && *endptr == '\0';
}
static int parseHexBlob(const String &hex, uint8_t *buf, size_t maxlen) {
  if (hex.length() % 2 != 0) return -1;
  size_t n = hex.length() / 2;
  if (n > maxlen) return -1;
  for (size_t i=0;i<n;i++) {
    uint8_t hi = hexVal(hex[2*i]), lo = hexVal(hex[2*i+1]);
    if (hi==255 || lo==255) return -1;
    buf[i] = (hi<<4) | lo;
  }
  return (int)n;
}
static String bytesToHex(const uint8_t *buf, size_t n) {
  static const char *hex = "0123456789ABCDEF";
  String s; s.reserve(n*2);
  for (size_t i=0;i<n;i++){ s += hex[(buf[i]>>4)&0xF]; s += hex[buf[i]&0xF]; }
  return s;
}
static void processBuzzerCommand(const String &command);

// ---------------- Board test (ASCEND Board Test app) -----------
// Config Mode only, so nothing is ever transmitted. IO reports the raw stick
// ADC values and every button; SELFTEST checks the chips that Config Mode
// does not otherwise touch. Button bits (1 = pressed):
//   0 Bind  1 Rud L  2 Rud R  3 Ail L  4 Ail R  5 Ele Down  6 Ele Up  7 Ch6  8 Ch5
static const uint8_t BOARD_TEST_BUTTON_PINS[] = {
  PIN_BIND_BTN, PIN_TRIM_RUD_L, PIN_TRIM_RUD_R, PIN_TRIM_AIL_L, PIN_TRIM_AIL_R,
  PIN_TRIM_ELE_D, PIN_TRIM_ELE_U, 7, 10
};

static void printBoardTestIo() {
  uint16_t buttons = 0;
  for (uint8_t i = 0; i < sizeof(BOARD_TEST_BUTTON_PINS); ++i) {
    if (digitalRead(BOARD_TEST_BUTTON_PINS[i]) == LOW) buttons |= (1u << i);
  }
  Serial.print("IO thr="); Serial.print(analogRead(PIN_THR));
  Serial.print(" ail="); Serial.print(analogRead(PIN_AIL));
  Serial.print(" ele="); Serial.print(analogRead(PIN_ELE));
  Serial.print(" rud="); Serial.print(analogRead(PIN_RUD));
  Serial.print(" btn="); Serial.println(buttons);
}

static void runBoardSelfTest() {
  // The radio is initialized (which reads its version register) and put
  // straight to sleep. It never transmits in Config Mode.
  static bool radioTested = false, radioOk = false;
  if (!radioTested) {
    pinMode(RFM95_RST, OUTPUT);
    digitalWrite(RFM95_RST, LOW); delay(10);
    digitalWrite(RFM95_RST, HIGH); delay(10);
    radioOk = rf95.init();
    if (radioOk) rf95.sleep();
    radioTested = true;
  }
  static bool oledOk = false;
  if (!oledOk) {
    Wire.beginTransmission(OLED_ADDR);
    oledOk = (Wire.endTransmission() == 0) && display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR);
  }
  if (oledOk) {
    display.clearDisplay();
    display.setTextSize(2);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 8);
    display.println("BOARD");
    display.println("TEST");
    display.display();
  }
  Serial.print("SELFTEST radio="); Serial.print(radioOk ? "OK" : "FAIL");
  Serial.print(" oled="); Serial.print(oledOk ? "OK" : "FAIL");
  Serial.print(" storage="); Serial.print(TXCF::storageName());
#ifdef TXV3_BUDDY_BUILD
  Serial.print(" esp_role=");
  Serial.print(txv3Role == TXV3_MASTER ? "MASTER" : (txv3Role == TXV3_STUDENT ? "STUDENT" :
               (txv3Role == TXV3_UNCONFIGURED ? "UNCONFIGURED" : "NONE")));
  Serial.println(linkFault ? " buddy_link=FAULT" : " buddy_link=OK");
#else
  Serial.println(" esp_role=NONE");
#endif
}

static void processConfigLine(const String &line) {
  // Each command is one line of text ending in '\n'.
  // Examples:
  //   PING
  //   INFO
  //   READ 0 32
  //   WRITE 64 AABBCCDD
  int sp = line.indexOf(' ');
  String cmd = (sp < 0) ? line : line.substring(0, sp);
  cmd.toUpperCase();

  if (cmd == "PING") { Serial.println("PONG"); return; }
  if (cmd == "IO") { printBoardTestIo(); return; }
  if (cmd == "SELFTEST") { runBoardSelfTest(); return; }
  if (cmd == "BEEP") {
    String argument = sp < 0 ? "" : line.substring(sp + 1);
    argument.trim(); argument.toUpperCase();
    processBuzzerCommand(argument);
    return;
  }

  if (cmd == "INFO") {
    Serial.print("{\"mcu\":\"SAMD21G18\",\"fram_size\":");
    Serial.print(TXCF::framSize());
    Serial.print(",\"bind_trim_save\":true,\"trim_save_channel\":7,\"trim_save_hold_ms\":");
    Serial.print(BindTrimSave::HOLD_MS);
    Serial.print(",\"trim_save_pulse_ms\":");
    Serial.print(BindTrimSave::PULSE_MS);
    Serial.print(",\"storage\":\"");
    Serial.print(TXCF::storageName());
    Serial.print("\",\"proto\":\"1.1\",\"role\":\"TX\",\"button_channels\":true,\"mode_rates\":true,\"quad_models\":true,\"buzzer_test\":true,\"board_test\":1,\"radio_role\":\"");
#ifdef TXV3_BUDDY_BUILD
    Serial.print(linkFault ? "NONE" : (txv3BuddyIsStudent() ? "STUDENT" : (txv3Role == TXV3_MASTER ? "MASTER" : "UNCONFIGURED")));
    Serial.print(linkFault ? "\",\"buddy_link\":\"fault" : "\",\"buddy_link\":\"ok");
#else
    Serial.print("MASTER");
#endif
    Serial.println("\"}");
    return;
  }
  if (cmd == "RANGE") {
    Serial.print("RANGE "); Serial.println(TXCF::framSize());
    return;
  }
  if (cmd == "READ") {
    int sp2 = line.indexOf(' ', sp+1);
    if (sp2 < 0) { Serial.println("ERR"); return; }
    String tAddr = line.substring(sp+1, sp2); tAddr.trim();
    String tLen  = line.substring(sp2+1);     tLen.trim();
    uint32_t addr, len;
    if (!parseUint32(tAddr, addr) || !parseUint32(tLen, len)) { Serial.println("ERR"); return; }
    if (len == 0 || addr + len > TXCF::framSize()) { Serial.println("ERR"); return; }
    static uint8_t buf[256];
    if (len > sizeof(buf)) { Serial.println("ERR"); return; }
    if (!TXCF::rawRead((uint16_t)addr, buf, (size_t)len)) { Serial.println("ERR"); return; }
    Serial.print("DATA "); Serial.println(bytesToHex(buf, (size_t)len));
    return;
  }
  if (cmd == "WRITE") {
    int sp2 = line.indexOf(' ', sp+1);
    if (sp2 < 0) { Serial.println("ERR"); return; }
    String tAddr = line.substring(sp+1, sp2); tAddr.trim();
    String hex   = line.substring(sp2+1);     hex.trim();
    uint32_t addr;
    if (!parseUint32(tAddr, addr)) { Serial.println("ERR"); return; }
    static uint8_t buf[256];
    int n = parseHexBlob(hex, buf, sizeof(buf));
    if (n < 0 || (addr + (uint32_t)n) > TXCF::framSize()) { Serial.println("ERR"); return; }
    bool ok = TXCF::rawWrite((uint16_t)addr, buf, (size_t)n);
    Serial.println(ok ? "OK" : "ERR");
    return;
  }
  Serial.println("ERR");
}

// ---------------- Globals -----------------
// These variables hold the transmitter's current operating state. They are
// global because setup(), loop(), menu handlers, and helper functions all need
// to see the same state.
ControlPacket pkt; uint16_t seqCounter=0;
#ifdef TXV3_BUDDY_BUILD
// Keep instructor filtering independent from the outgoing packet. The outgoing
// packet may contain student controls and must never become the next loop's
// instructor movement baseline.
uint16_t txv3SmoothRud=RC_MID, txv3SmoothAil=RC_MID;
uint16_t txv3SmoothEle=RC_MID, txv3SmoothThr=RC_MIN;
#endif
bool bindMode=false;
bool escOverride=false;
bool configMode=false;
bool setupMode=false;
bool simulatorMode=false;
bool txLocked=false;
const bool ENABLE_TX_DEBUG = false;
const bool ENABLE_TX_BOOT_LOCK = true;
const bool FORCE_THROTTLE_SAFE_LOW = false;
const float TX_SMOOTH_ALPHA = 0.65f;   // Higher = faster stick response, lower = smoother output.
const uint8_t TX_LOOP_DELAY_MS = 2;    // Small pacing delay after each LoRa packet.
const uint16_t UNLOCK_THRESH_US = RC_MIN + 60;
const uint16_t MENU_REPEAT_MS = 180;
uint32_t lastDebugMs = 0;

// Accumulated throttle-on time. This pauses when throttle is at idle and is not
// saved across power cycles. It is meant as a flight-session reminder.
uint32_t throttleRunMs = 0;
uint32_t lastThrottleTimerMs = 0;
uint32_t nextThrottleAlarmMs = FIRST_THROTTLE_ALARM_MS;

// Buzzer state machine. The active pattern pointer is null when no beep is
// playing. updateBuzzer() advances from tone to gap to next tone using millis().
const BeepStep *activeBeepPattern = nullptr;
uint8_t activeBeepCount = 0;
uint8_t activeBeepIndex = 0;
bool activeBeepToneOn = false;
uint32_t nextBeepTransitionMs = 0;

// FRAM model
// gModel is the active model loaded from FRAM. It contains rates, expo, trims,
// endpoints, reverse flags, bind code, etc. gModelLoaded tells us whether FRAM
// data was valid; if not, the transmitter falls back to simple direct mapping.
txcf_model_v1_t gModel;
AuxChannels::Button channel5Button, channel6Button;
bool gModelLoaded = false;

// Small record for each trim button. wasPressed tracks a full press-release
// cycle so a held or stuck input cannot keep walking trim to an endpoint.
struct TrimButton {
  uint8_t pin;
  uint8_t ch;
  int8_t dir;
  bool wasPressed;
  uint32_t nextMs;
};

TrimButton trimButtons[] = {
  {PIN_TRIM_RUD_L, 0, -1, false, 0},
  {PIN_TRIM_RUD_R, 0,  1, false, 0},
  {PIN_TRIM_AIL_L, 1, -1, false, 0},
  {PIN_TRIM_AIL_R, 1,  1, false, 0},
  {PIN_TRIM_ELE_D, 2, -1, false, 0},
  {PIN_TRIM_ELE_U, 2,  1, false, 0},
};
const uint8_t TRIM_BUTTON_COUNT = sizeof(trimButtons) / sizeof(trimButtons[0]);
int16_t runtimeTrimUs[4] = {0, 0, 0, 0};

enum MenuItem : uint8_t { MENU_REVERSE=0, MENU_RATE=1, MENU_EXPO=2, MENU_COUNT=3 };
const char *CHANNEL_NAMES[4] = {"RUD", "AIL", "ELE", "THR"};
const uint8_t MENU_CHANNELS[] = {0, 1, 2}; // Rudder, aileron, elevator only. No throttle setup.
const uint8_t MENU_CHANNEL_COUNT = sizeof(MENU_CHANNELS) / sizeof(MENU_CHANNELS[0]);
const char *MENU_NAMES[MENU_COUNT] = {"REVERSE", "RATE", "EXPO"};
uint8_t menuChannelIndex = 1; // Start on aileron.
uint8_t menuChannel = MENU_CHANNELS[menuChannelIndex];
uint8_t menuItem = MENU_REVERSE;
bool setupDisplayOk = false;
bool setupDirty = true;
bool setupSaveOk = true;

enum MenuButtonIndex : uint8_t {
  MB_RUD_L=0, MB_RUD_R=1, MB_AIL_L=2, MB_AIL_R=3, MB_ELE_D=4, MB_ELE_U=5, MB_COUNT=6
};
const uint8_t menuButtonPins[MB_COUNT] = {
  PIN_TRIM_RUD_L, PIN_TRIM_RUD_R, PIN_TRIM_AIL_L, PIN_TRIM_AIL_R, PIN_TRIM_ELE_D, PIN_TRIM_ELE_U
};
bool menuButtonWasPressed[MB_COUNT] = {false, false, false, false, false, false};
uint32_t menuButtonNextMs[MB_COUNT] = {0, 0, 0, 0, 0, 0};

static inline uint16_t addTrimUs(uint16_t us, int16_t trim) {
  // Add a trim amount in microseconds, then keep the result in servo range.
  return (uint16_t)constrain((long)us + (long)trim, (long)RC_MIN, (long)RC_MAX);
}

void setupTrimPins() {
  // INPUT_PULLUP means the microcontroller provides a weak internal pull-up
  // resistor. The pin reads HIGH when idle and LOW when the button shorts it to
  // ground.
  for (uint8_t i = 0; i < TRIM_BUTTON_COUNT; ++i) {
    pinMode(trimButtons[i].pin, INPUT_PULLUP);
  }
}

void stepTrim(uint8_t ch, int8_t dir) {
  // ch is the channel number: 0 rudder, 1 aileron, 2 elevator.
  // dir is -1 or +1 depending on which trim button was pressed.
  if (ch > 2) return; // No throttle trim.
  if (gModelLoaded && txcfIsQuad(gModel)) return; // Quads level in the FC, not with Tx trim.
  int16_t before = gModelLoaded ? gModel.subtrim_us[ch] : runtimeTrimUs[ch];
  int16_t after = constrain((int16_t)(before + dir * TRIM_STEP_US), TRIM_MIN_US, TRIM_MAX_US);
  if (after == before) return;

  if (gModelLoaded) {
    // Preferred path: update the active model in FRAM so the trim survives a
    // power cycle.
    gModel.subtrim_us[ch] = after;
  } else {
    // Fallback path: if no FRAM model is active, keep the trim only in RAM.
    runtimeTrimUs[ch] = after;
  }

  if (gModelLoaded && !TXCF::saveActiveModel(gModel) && ENABLE_TX_DEBUG) {
    Serial.println("TRIM save failed");
  }

  if (ENABLE_TX_DEBUG) {
    Serial.print("trim ch=");
    Serial.print(ch);
    Serial.print(" us=");
    Serial.println(after);
  }
}

void updatePhysicalTrims() {
  // Called from the fast transmit loop. A trim change is applied only when a
  // button that was pressed becomes released. This protects against a stuck
  // LOW input continuously changing trim.
  for (uint8_t i = 0; i < TRIM_BUTTON_COUNT; ++i) {
    TrimButton &b = trimButtons[i];
    bool pressed = (digitalRead(b.pin) == LOW);
    if (pressed) {
      b.wasPressed = true;
      continue;
    }

    if (b.wasPressed) {
      stepTrim(b.ch, b.dir);
      b.wasPressed = false;
      b.nextMs = 0;
    }
  }
}

bool buzzerActive() {
  // A null activeBeepPattern means the buzzer is idle.
  return activeBeepPattern != nullptr;
}

void startBuzzerPattern(const BeepStep *pattern, uint8_t count, uint32_t now) {
  // Do not interrupt an existing alarm pattern. Missing an overlap is better
  // than chopping up a warning in the middle.
  if (buzzerActive() || count == 0) return;
  activeBeepPattern = pattern;
  activeBeepCount = count;
  activeBeepIndex = 0;
  activeBeepToneOn = true;
  tone(PIN_BUZZER, activeBeepPattern[0].freqHz);
  nextBeepTransitionMs = now + activeBeepPattern[0].durationMs;
}

void updateBuzzer(uint32_t now) {
  // Non-blocking buzzer player. The important idea: this function returns
  // immediately unless it is time to start/stop the next tone. That protects
  // control response because radio packets keep flowing while the buzzer plays.
  if (!buzzerActive() || (int32_t)(now - nextBeepTransitionMs) < 0) return;

  const BeepStep &step = activeBeepPattern[activeBeepIndex];
  if (activeBeepToneOn) {
    noTone(PIN_BUZZER);
    activeBeepToneOn = false;
    if (step.gapMs > 0) {
      nextBeepTransitionMs = now + step.gapMs;
      return;
    }
  }

  activeBeepIndex++;
  if (activeBeepIndex >= activeBeepCount) {
    activeBeepPattern = nullptr;
    activeBeepCount = 0;
    activeBeepIndex = 0;
    activeBeepToneOn = false;
    nextBeepTransitionMs = 0;
    return;
  }

  tone(PIN_BUZZER, activeBeepPattern[activeBeepIndex].freqHz);
  activeBeepToneOn = true;
  nextBeepTransitionMs = now + activeBeepPattern[activeBeepIndex].durationMs;
}

void updateThrottleTimer(uint16_t throttleUs, uint32_t now) {
  // Count only time spent above the throttle threshold. This is intentionally
  // based on the final commanded throttle pulse, not the raw analog value.
  if (lastThrottleTimerMs == 0) {
    lastThrottleTimerMs = now;
    return;
  }

  uint32_t elapsed = now - lastThrottleTimerMs;
  lastThrottleTimerMs = now;

  if (throttleUs <= THROTTLE_TIMER_ON_US) return;
  throttleRunMs += elapsed;

  if (throttleRunMs < nextThrottleAlarmMs) return;

  if (nextThrottleAlarmMs == FIRST_THROTTLE_ALARM_MS) {
    startBuzzerPattern(FIVE_MIN_PATTERN, sizeof(FIVE_MIN_PATTERN) / sizeof(FIVE_MIN_PATTERN[0]), now);
  } else {
    startBuzzerPattern(ONE_MIN_PATTERN, sizeof(ONE_MIN_PATTERN) / sizeof(ONE_MIN_PATTERN[0]), now);
  }

  nextThrottleAlarmMs += REPEAT_THROTTLE_ALARM_MS;
}

// Called only by the Config Mode command parser, where LoRa transmit is off.
// Use the flight alarm's actual patterns/player without changing its timer.
static void processBuzzerCommand(const String &command) {
  if (command == "STATUS") {
    Serial.print("{\"pin\":"); Serial.print(PIN_BUZZER);
    Serial.print(",\"active\":"); Serial.print(buzzerActive() ? "true" : "false");
    Serial.print(",\"throttle_run_ms\":"); Serial.print(throttleRunMs);
    Serial.print(",\"first_alarm_ms\":"); Serial.print(FIRST_THROTTLE_ALARM_MS);
    Serial.print(",\"repeat_ms\":"); Serial.print(REPEAT_THROTTLE_ALARM_MS);
    Serial.print(",\"threshold_us\":"); Serial.print(THROTTLE_TIMER_ON_US);
    Serial.println(",\"low_battery_alarm\":false}");
    return;
  }
  if (command == "STOP") {
    noTone(PIN_BUZZER);
    activeBeepPattern = nullptr;
    activeBeepCount = activeBeepIndex = 0;
    activeBeepToneOn = false;
    nextBeepTransitionMs = 0;
    Serial.println("OK BEEP STOP");
    return;
  }
  if (command != "FIVE_MIN" && command != "ONE_MIN") {
    Serial.println("ERR BEEP: use FIVE_MIN, ONE_MIN, STATUS or STOP");
    return;
  }
  if (buzzerActive()) { Serial.println("BUSY BEEP"); return; }
  if (command == "FIVE_MIN") {
    startBuzzerPattern(FIVE_MIN_PATTERN, sizeof(FIVE_MIN_PATTERN) / sizeof(FIVE_MIN_PATTERN[0]), millis());
    Serial.println("OK BEEP FIVE_MIN");
  } else {
    startBuzzerPattern(ONE_MIN_PATTERN, sizeof(ONE_MIN_PATTERN) / sizeof(ONE_MIN_PATTERN[0]), millis());
    Serial.println("OK BEEP ONE_MIN");
  }
}

bool menuButtonEvent(uint8_t button, uint32_t now) {
  // Shared helper for OLED setup mode. It reports "true" once when a button is
  // first pressed and then repeats at MENU_REPEAT_MS while held.
  bool pressed = (digitalRead(menuButtonPins[button]) == LOW);
  if (!pressed) {
    menuButtonWasPressed[button] = false;
    menuButtonNextMs[button] = 0;
    return false;
  }
  if (!menuButtonWasPressed[button]) {
    menuButtonWasPressed[button] = true;
    menuButtonNextMs[button] = now + TRIM_FIRST_REPEAT_MS;
    return true;
  }
  if ((int32_t)(now - menuButtonNextMs[button]) >= 0) {
    menuButtonNextMs[button] = now + MENU_REPEAT_MS;
    return true;
  }
  return false;
}

void resetMenuButtons() {
  uint32_t now = millis() + TRIM_FIRST_REPEAT_MS;
  for (uint8_t i = 0; i < MB_COUNT; ++i) {
    menuButtonWasPressed[i] = (digitalRead(menuButtonPins[i]) == LOW);
    menuButtonNextMs[i] = now;
  }
}

bool channelReversed(uint8_t ch) {
  // Reverse flags are packed into gModel.reserved[0], one bit per channel.
  return (gModel.reserved[0] & (1 << ch)) != 0;
}

void setChannelReversed(uint8_t ch, bool reversed) {
  if (reversed) gModel.reserved[0] |= (1 << ch);
  else gModel.reserved[0] &= ~(1 << ch);
}

int currentMenuValue() {
  // Return the value that should be displayed for the currently selected menu
  // item. Reverse is shown as 0/1 internally, then drawn as NORMAL/REV.
  if (!gModelLoaded) return 0;
  switch (menuItem) {
    case MENU_REVERSE: return channelReversed(menuChannel) ? 1 : 0;
    case MENU_RATE: return gModel.rates_pct[menuChannel];
    case MENU_EXPO: return gModel.expo_pct[menuChannel];
    default: return 0;
  }
}

void adjustMenuValue(int8_t dir) {
  // Aileron trim buttons call this in setup mode. Values are saved immediately
  // so there is no separate "save" command for the pilot to remember.
  if (!gModelLoaded) return;

  if (menuItem == MENU_REVERSE) {
    setChannelReversed(menuChannel, !channelReversed(menuChannel));
  } else if (menuItem == MENU_RATE) {
    int v = constrain((int)gModel.rates_pct[menuChannel] + dir * 5, 0, 100);
    gModel.rates_pct[menuChannel] = (int8_t)v;
  } else if (menuItem == MENU_EXPO) {
    int v = constrain((int)gModel.expo_pct[menuChannel] + dir * 5, -100, 100);
    gModel.expo_pct[menuChannel] = (int8_t)v;
  }

  setupSaveOk = TXCF::saveActiveModel(gModel);
  setupDirty = true;
}

void drawSetupMenu() {
  // Drawing the OLED is relatively slow compared with sending packets. That is
  // why this screen exists only in setup mode, where LoRa transmit is disabled.
  if (!setupDisplayOk) return;
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);

  if (!gModelLoaded) {
    display.setTextSize(1);
    display.setCursor(0, 0);
    display.println("SETUP MODE");
    display.println();
    display.println("No active");
    display.println("FRAM model");
    display.println();
    display.println("No transmit");
    display.display();
    return;
  }

  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print("SETUP  ");
  display.print(setupSaveOk ? "SAVED" : "SAVE ERR");
  display.setCursor(0, 12);
  display.print("<");
  display.print(CHANNEL_NAMES[menuChannel]);
  display.print(">  ");
  display.print(MENU_NAMES[menuItem]);

  display.setTextSize(2);
  display.setCursor(0, 30);
  if (menuItem == MENU_REVERSE) {
    display.print(channelReversed(menuChannel) ? "REV" : "NORMAL");
  } else {
    display.print(currentMenuValue());
    display.print("%");
  }

  display.setTextSize(1);
  display.setCursor(0, 56);
  display.print("RUD=CH ELE=MODE AIL=VAL");
  display.display();
}

void updateSetupMenu() {
  // Setup mode is intentionally slow and human-paced. It blinks the LED, reads
  // buttons, redraws only when something changes, and sends no RC packets.
  driveBlink(LED_SLOW);
  uint32_t now = millis();

  if (menuButtonEvent(MB_RUD_L, now)) {
    menuChannelIndex = (menuChannelIndex + MENU_CHANNEL_COUNT - 1) % MENU_CHANNEL_COUNT;
    menuChannel = MENU_CHANNELS[menuChannelIndex];
    setupDirty = true;
  }
  if (menuButtonEvent(MB_RUD_R, now)) {
    menuChannelIndex = (menuChannelIndex + 1) % MENU_CHANNEL_COUNT;
    menuChannel = MENU_CHANNELS[menuChannelIndex];
    setupDirty = true;
  }
  if (menuButtonEvent(MB_ELE_D, now)) {
    menuItem = (menuItem + MENU_COUNT - 1) % MENU_COUNT;
    setupDirty = true;
  }
  if (menuButtonEvent(MB_ELE_U, now)) {
    menuItem = (menuItem + 1) % MENU_COUNT;
    setupDirty = true;
  }
  if (menuButtonEvent(MB_AIL_L, now)) adjustMenuValue(-1);
  if (menuButtonEvent(MB_AIL_R, now)) adjustMenuValue(1);

  if (setupDirty) {
    setupDirty = false;
    drawSetupMenu();
  }
  delay(10);
}

// ---------------- Setup -------------------
void setup() {
  // setup() runs once after reset/power-up. Its job is to choose the boot mode,
  // initialize only the hardware needed for that mode, and leave loop() ready.
  pinMode(LED_BUILTIN,OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  noTone(PIN_BUZZER);
  pinMode(PIN_BIND_BTN,INPUT_PULLUP);
  pinMode(PIN_ESC_BTN, INPUT_PULLUP);
  setupTrimPins();
  pinMode(7, INPUT_PULLUP);
  pinMode(10, INPUT_PULLUP);

  bool bindHeld = (digitalRead(PIN_BIND_BTN)==LOW);
  bool escHeld  = (digitalRead(PIN_ESC_BTN)==LOW);
  bool setupHeld = (digitalRead(PIN_TRIM_RUD_L)==LOW && digitalRead(PIN_TRIM_RUD_R)==LOW);
#ifdef TXV3_BUDDY_BUILD
  pinMode(TXV3_TRAINER_PIN, INPUT_PULLUP);
  delay(2);
  bool simulatorHeld = (digitalRead(TXV3_TRAINER_PIN)==LOW);
  // AUX alone at boot selects a USB-only simulator mode. Only a safety-mode
  // heartbeat uses the buddy UART; control forwarding and LoRa stay disabled.
  simulatorMode = simulatorHeld && !bindHeld && !escHeld && !setupHeld;
#endif

  // Modes
  // These mode checks happen before LoRa is initialized. That lets setup/config
  // modes avoid transmitting anything.
  setupMode  = setupHeld;                // Both rudder trims -> OLED Setup Mode (no LoRa)
  configMode = (!setupMode && bindHeld && escHeld);   // BOTH held -> Config Mode (for GUI)
  bindMode   = (!setupMode && bindHeld && !escHeld);  // Only bind   -> Bind Mode
  escOverride= (!setupMode && !bindHeld && escHeld);  // Only ESC    -> ESC override
#ifdef TXV3_BUDDY_BUILD
  if (simulatorMode) {
    // Report the safe USB-only mode without waiting for an ESP role reply.
    // Simulator mode must remain usable even if the ESP is absent.
    txv3BuddyModeOnlyBegin("SIMULATOR");
  } else if (txv3BuddyBegin(3000)) {
    saveLastRole(txv3Role);
  } else {
    // No answer from the ESP32. Fly solo (as a Master without the buddy box)
    // unless this radio was last a Student, which stays silent.
    linkFault = true;
    linkFaultStudent = (loadLastRole() == TXV3_STUDENT);
    linkFaultBeepMs = millis();
    startBuzzerPattern(LINK_FAULT_PATTERN, sizeof(LINK_FAULT_PATTERN) / sizeof(LINK_FAULT_PATTERN[0]), linkFaultBeepMs);
  }
  // An erased/new ESP has no role in NVS. Treat that as a completed handshake
  // and force the M0 into safe Config Mode instead of waiting forever or
  // allowing LoRa transmission. The GUI can then assign MASTER or STUDENT.
  if (!simulatorMode && !setupMode && txv3BuddyIsUnconfigured()) {
    configMode=true;
    bindMode=false;
    escOverride=false;
  }
  if (!simulatorMode && (txv3BuddyIsStudent() || linkFaultStudent)) { bindMode=false; escOverride=false; }
  if (!simulatorMode) txv3BuddySetMode(configMode ? "CONFIG" : (setupMode ? "SETUP" : (bindMode ? "BIND" : "FLIGHT")));
#endif

  if (configMode || ENABLE_TX_DEBUG) {
    // Serial is normally off in flight mode because debug printing can slow the
    // control loop. It is enabled for the desktop GUI and optional debugging.
    Serial.begin(115200);
    while (!Serial && millis() < (configMode ? 1500 : 1200)) { }
  }

  // Init I2C / FRAM header
  // TXCF handles the external FRAM model storage. begin(true) also makes sure
  // the FRAM header exists so model reads/writes have a known layout.
  TXCF::begin(true);

  if (setupMode) {
    // OLED setup mode is a safe "airplane should not move" mode. We return
    // before LoRa setup, so this mode cannot send stale controls by accident.
    gModelLoaded = TXCF::loadActiveModel(gModel);
    setupDisplayOk = display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR);
    resetMenuButtons();
    drawSetupMenu();
    return; // No LoRa init and no RC packets in setup mode.
  }

  if (configMode) {
    // USB config protocol (no LoRa)
    Serial.println("READY");
    return; // loop() handles config-mode serial
  }

  // Legacy bind (fallback) — keep your existing mechanism
  // If no FRAM model supplies a bind code, this fallback creates one in flash.
  loadBind(); ensureBindCode();

  // LoRa init
  // Reset the radio module, then let RadioHead configure it. If init fails,
  // blinking forever is safer than pretending the transmitter is working.
  bool enableLoRa = true;
#ifdef TXV3_BUDDY_BUILD
  enableLoRa = !simulatorMode && !txv3BuddyIsStudent() && !linkFaultStudent;
#endif
  if (enableLoRa) {
    pinMode(RFM95_RST,OUTPUT);
    digitalWrite(RFM95_RST,LOW); delay(10);
    digitalWrite(RFM95_RST,HIGH); delay(10);
    if(!rf95.init()){
      // Radio failed: stop here and show the double-flash pattern forever.
      // Check the RFM95 joints (SPI, CS D8, RST D4, DIO0 D3, 3.3 V, GND).
      while(1){
        digitalWrite(LED_BUILTIN, radioFailLedOn(millis()) ? HIGH : LOW);
        delay(5);
      }
    }
    rf95.setModemConfig(RH_RF95::Bw500Cr45Sf128);
    rf95.setFrequency(RF95_FREQ);
    rf95.setTxPower(17,false);
  }

  // Load model
  // The model can override the fallback bind code. Only the lower 15 bits are
  // used because the top bit of packet flags is reserved for ESC override.
  gModelLoaded = TXCF::loadActiveModel(gModel);
  if (gModelLoaded && (gModel.bind_code & 0x7FFF)) {
    g_bind.magic = BIND_MAGIC;
    g_bind.bindCode = (gModel.bind_code & 0x7FFF);
  }
  if (gModelLoaded && gModel.subtrim_us[1] == -500) {
    gModel.subtrim_us[1] = 0;
    TXCF::saveActiveModel(gModel);
    TXCF::loadActiveModel(gModel);
  }

  // Throttle safety
  // This is a critical safety check. If the transmitter powers up with throttle
  // high, normal mode locks and sends nothing. That prevents an unexpected
  // motor start after a reset or battery plug-in.
  int rawThr = analogRead(PIN_THR);
  float xThr  = adcToNorm(rawThr, calThr, true);
  bool highRates = (gModelLoaded && gModel.active_rates == 1);
  uint16_t thr = gModelLoaded
    ? (uint16_t)TXCF::channelToUs(xThr, 3, gModel, highRates) // ch3 = throttle
    : (uint16_t)constrain((int)(RC_MIN + (xThr+1.0f)*0.5f*(RC_MAX-RC_MIN) + 0.5f), RC_MIN, RC_MAX);

  txLocked = (!simulatorMode && ENABLE_TX_BOOT_LOCK && !escOverride && (thr > UNLOCK_THRESH_US));
  if (escOverride) ledTripleFlash();

  pkt.ch_rud=RC_MID; pkt.ch_ail=RC_MID; pkt.ch_ele=RC_MID; pkt.ch_thr=RC_MIN;
  pkt.flags=g_bind.bindCode; pkt.seq=0;

  if (ENABLE_TX_DEBUG) {
    Serial.print("TX Ready bind=");
    Serial.print(g_bind.bindCode & 0x7FFF);
    Serial.print(" model=");
    Serial.print(gModelLoaded ? "yes" : "no");
    Serial.print(" boot_thr=");
    Serial.print(thr);
    Serial.print(" locked=");
    Serial.println(txLocked ? "yes" : "no");
    if (gModelLoaded) {
      Serial.print("TX model ail rate=");
      Serial.print(gModel.rates_pct[1]);
      Serial.print(" expo=");
      Serial.print(gModel.expo_pct[1]);
      Serial.print(" subtrim=");
      Serial.print(gModel.subtrim_us[1]);
      Serial.print(" endpoint=");
      Serial.print(gModel.endpoints_us[1][0]);
      Serial.print("-");
      Serial.print(gModel.endpoints_us[1][1]);
      Serial.print(" reverse=");
      Serial.print((gModel.reserved[0] & (1 << 1)) ? "yes" : "no");
      Serial.print(" active_rates=");
      Serial.println(gModel.active_rates);
    }
  }
}

// ---------------- Loop --------------------
void loop() {
  // loop() runs forever. In normal mode, every pass builds and sends one fresh
  // control packet. Keep this path short and predictable.
  uint32_t loopNow = millis();

#ifdef TXV3_BUDDY_BUILD
  txv3BuddyModeService();
  txv3TrainerEnabled = !configMode && !setupMode && !bindMode && !simulatorMode &&
      AuxChannels::mode(gModelLoaded ? gModel.reserved[5] : 0, 0) == 0;
  if (!simulatorMode) txv3BuddyService();
#endif

  // The buzzer is checked first so alarm tones continue even while the rest of
  // the loop is sending packets. It does not block.
  updateBuzzer(loopNow);

  if (setupMode) {
    updateSetupMenu();
    return;
  }

  // Config Mode (USB proxy for GUI)
  if (configMode) {
    // In config mode the transmitter is just a USB-to-FRAM helper for the GUI.
    // No control packets are sent in this branch.
    driveBlink(LED_SLOW);
    while (Serial.available()) {
      char c = (char)Serial.read();
      if (c == '\r') continue;
      if (c == '\n') {
        String ln = gLine; gLine = ""; ln.trim();
        if (ln.length() > 0) processConfigLine(ln);
      } else {
        if (gLine.length() < 256) gLine += c;
      }
    }
    delay(5);
    return;
  }

  // Bind Mode
  if(bindMode){
    // Bind packets are sent slowly because bind mode is not about fast control;
    // it is just teaching the receiver the transmitter's bind code.
    driveBlink(LED_SLOW);
    BindPacket bp{BIND_MAGIC, (uint16_t)(g_bind.bindCode & 0x7FFF), 0};
    rf95.send((uint8_t*)&bp,sizeof(bp));
    rf95.waitPacketSent();
    if (ENABLE_TX_DEBUG && millis() - lastDebugMs >= 1000) {
      lastDebugMs = millis();
      Serial.print("TX bind packet code=");
      Serial.println(g_bind.bindCode & 0x7FFF);
    }
    delay(100);
    return;
  }

#ifdef TXV3_BUDDY_BUILD
  // A Student radio whose ESP32 link is down cannot reach the instructor and
  // must not transmit on its own. Show the fault and send nothing.
  if (linkFaultStudent) {
    driveBlink(LED_LINK_FAULT);
    if (loopNow - linkFaultBeepMs >= LINK_FAULT_STUDENT_REPEAT_MS) {
      linkFaultBeepMs = loopNow;
      startBuzzerPattern(LINK_FAULT_PATTERN, sizeof(LINK_FAULT_PATTERN) / sizeof(LINK_FAULT_PATTERN[0]), loopNow);
    }
    delay(10);
    return;
  }
#endif

  // Read sticks
  // analogRead() samples the physical gimbals. These raw values are still just
  // ADC counts; adcToNorm() converts them into normalized stick positions.
  int rawThr=analogRead(PIN_THR);
  int rawAil=analogRead(PIN_AIL);
  int rawEle=analogRead(PIN_ELE);
  int rawRud=analogRead(PIN_RUD);

  float xThr = adcToNorm(rawThr, calThr, true);
  float xAil = adcToNorm(rawAil, calAil, false);
  float xEle = adcToNorm(rawEle, calEle, false);
  float xRud = adcToNorm(rawRud, calRud, false);

  // The model remains the selected MANUAL rate profile. The CH5 override below
  // affects only surfaces; it never changes this stored selection or throttle.
  bool highRates = (gModelLoaded && gModel.active_rates == 1);

  updatePhysicalTrims();
  uint8_t buttonConfig = gModelLoaded ? gModel.reserved[5] : 0;
  uint8_t mode5 = AuxChannels::mode(buttonConfig, 0);
  uint8_t mode6 = AuxChannels::mode(buttonConfig, 2);
  bool student = false;
#ifdef TXV3_BUDDY_BUILD
  // A student radio never repurposes its trainer button as an aircraft command.
  student = txv3BuddyIsStudent();
  if (student) mode5 = 0;
#endif
  uint8_t localAux = AuxChannels::encode(
      channel5Button.update(digitalRead(10) == LOW, mode5, millis()),
      channel6Button.update(digitalRead(7) == LOW, mode6, millis()));
  // Bind trim-save: a 1 s Bind hold sends one 0.5 s CH7 pulse. The FC decides
  // whether to save (MANUAL only, sticks near centre, not rotating fast), so
  // the transmitter does not guess the flight mode from CH5. Inhibited on a
  // student radio, while a student has control (the FC would save the
  // student's sticks), in simulator mode and during the boot throttle lock.
  // CH5/CH6 and the surface-rate selection below are unaffected.
  bool trimHandoff = false;
#ifdef TXV3_BUDDY_BUILD
  trimHandoff = txv3StudentGranted;
#endif
  const bool trimPermitted = !student && !trimHandoff && !simulatorMode && !txLocked;
  const bool trimPulse = bindTrimSave.update(digitalRead(PIN_BIND_BTN) == LOW,
                                             trimPermitted, loopNow);
  if (trimPulse) localAux |= AuxChannels::CH7;
  if (trimPulse && !bindTrimSaveWasPulsing) {
    startBuzzerPattern(TRIM_SENT_PATTERN,
                       sizeof(TRIM_SENT_PATTERN) / sizeof(TRIM_SENT_PATTERN[0]), loopNow);
  }
  bindTrimSaveWasPulsing = trimPulse;
  // Use the same debounced CH5 state that is placed in this control packet.
  const bool fullSurfaceRates = ModeRates::fullSurfaces(buttonConfig, localAux, student);

  uint16_t thr, ail, ele, rud;
  if (gModelLoaded) {
    uint16_t outputs[4];
    TXCF::controlsToUsForMode(xRud, xAil, xEle, xThr, gModel, highRates,
                              fullSurfaceRates, outputs);
    rud = outputs[0]; ail = outputs[1]; ele = outputs[2]; thr = outputs[3];
  } else {
    // Fallback mapping (no FRAM model)
    // This makes the transmitter still basically usable if FRAM/model data is
    // missing. It does not have rates/expo/reverse, only simple scaling.
    auto lerpUs = [&](float x)->uint16_t{
      float t = (x+1.0f)*0.5f;
      return (uint16_t)constrain((int)(RC_MIN + t*(RC_MAX-RC_MIN) + 0.5f), RC_MIN, RC_MAX);
    };
    rud = lerpUs(xRud);
    ail = lerpUs(xAil);
    ele = lerpUs(xEle);
    thr = lerpUs(xThr);
    rud = addTrimUs(rud, runtimeTrimUs[0]);
    ail = addTrimUs(ail, runtimeTrimUs[1]);
    ele = addTrimUs(ele, runtimeTrimUs[2]);
  }

  if (FORCE_THROTTLE_SAFE_LOW) {
    thr = RC_MIN;
  }

  // Smoothing
  // Smooth each outgoing channel a little. The value is stored back into pkt so
  // the next loop can smooth from the previous transmitted command.
#ifdef TXV3_BUDDY_BUILD
  txv3SmoothThr=emaU16(txv3SmoothThr,thr,TX_SMOOTH_ALPHA);
  txv3SmoothAil=emaU16(txv3SmoothAil,ail,TX_SMOOTH_ALPHA);
  txv3SmoothEle=emaU16(txv3SmoothEle,ele,TX_SMOOTH_ALPHA);
  txv3SmoothRud=emaU16(txv3SmoothRud,rud,TX_SMOOTH_ALPHA);
  pkt.ch_thr=txv3SmoothThr; pkt.ch_ail=txv3SmoothAil;
  pkt.ch_ele=txv3SmoothEle; pkt.ch_rud=txv3SmoothRud;
#else
  pkt.ch_thr=emaU16(pkt.ch_thr,thr,TX_SMOOTH_ALPHA);
  pkt.ch_ail=emaU16(pkt.ch_ail,ail,TX_SMOOTH_ALPHA);
  pkt.ch_ele=emaU16(pkt.ch_ele,ele,TX_SMOOTH_ALPHA);
  pkt.ch_rud=emaU16(pkt.ch_rud,rud,TX_SMOOTH_ALPHA);
#endif

#ifdef TXV3_BUDDY_BUILD
  uint8_t buddyAux = localAux;
#endif

  // Safety
  if(txLocked){
    // In safety lock we intentionally do NOT send packets. The receiver will
    // failsafe/hold safe outputs. The pilot must lower throttle and reset.
    driveBlink(LED_FAST);
    startBuzzerPattern(THROTTLE_LOCK_PATTERN,
                       sizeof(THROTTLE_LOCK_PATTERN) / sizeof(THROTTLE_LOCK_PATTERN[0]),
                       millis());
    if (ENABLE_TX_DEBUG && millis() - lastDebugMs >= 1000) {
      lastDebugMs = millis();
      Serial.print("TX LOCKED boot safety: lower throttle and reset. bind=");
      Serial.print(g_bind.bindCode & 0x7FFF);
      Serial.print(" raw_thr=");
      Serial.print(rawThr);
      Serial.print(" mapped_thr=");
      Serial.println(thr);
    }
    delay(10);
    return;
  }

#ifdef TXV3_BUDDY_BUILD
  if (!simulatorMode && txv3BuddyIsStudent()) {
    txv3BuddyPublishLocal(pkt.ch_rud, pkt.ch_ail, pkt.ch_ele, pkt.ch_thr, buddyAux);
    driveBlink(LED_SLOW);
    delay(TX_LOOP_DELAY_MS);
    return;
  }
#endif

#ifdef TXV3_BUDDY_BUILD
  uint16_t selectedRud=pkt.ch_rud, selectedAil=pkt.ch_ail, selectedEle=pkt.ch_ele, selectedThr=pkt.ch_thr;
  if (!simulatorMode) txv3BuddySelectChannels(selectedRud, selectedAil, selectedEle, selectedThr, buddyAux);
  pkt.ch_rud=selectedRud; pkt.ch_ail=selectedAil; pkt.ch_ele=selectedEle; pkt.ch_thr=selectedThr;

  if (simulatorMode) {
    buddyAux = (buddyAux >> 4) & 3; // HID buttons 1/2, without wire marker.
    // Feed the same calibrated channels to the onboard ESP32-C3 so it can
    // expose a wireless BLE HID gamepad alongside this wired USB HID path.
    txv3BuddyPublishLocal(pkt.ch_rud, pkt.ch_ail, pkt.ch_ele, pkt.ch_thr, buddyAux);
    txv3UsbHid.send(pkt.ch_rud, pkt.ch_ail, pkt.ch_ele, pkt.ch_thr, buddyAux);
    driveBlink(LED_SOLID);
    delay(4);
    return;
  }
#endif

  updateThrottleTimer(pkt.ch_thr, loopNow);

  // Send LoRa packet
  // flags contains the bind code plus an optional ESC calibration bit. seq is a
  // rolling counter that helps with debugging and packet-loss checks.
  pkt.flags = (uint16_t)( (g_bind.bindCode & 0x7FFF) | (escOverride ? 0x8000 : 0) ); // bit15 = ESC mode
  pkt.aux_flags = localAux;
#ifdef TXV3_BUDDY_BUILD
  pkt.aux_flags = buddyAux;
#endif
  pkt.seq = ++seqCounter;
  rf95.send((uint8_t*)&pkt,sizeof(pkt));
  rf95.waitPacketSent();
  if (ENABLE_TX_DEBUG && millis() - lastDebugMs >= 1000) {
    lastDebugMs = millis();
    Serial.print("TX seq=");
    Serial.print(pkt.seq);
    Serial.print(" bind=");
    Serial.print(pkt.flags & 0x7FFF);
    Serial.print(" thr=");
    Serial.print(pkt.ch_thr);
    Serial.print(" ail=");
    Serial.print(pkt.ch_ail);
    Serial.print(" ele=");
    Serial.print(pkt.ch_ele);
    Serial.print(" rud=");
    Serial.print(pkt.ch_rud);
    Serial.print(" raw=");
    Serial.print(rawThr);
    Serial.print(",");
    Serial.print(rawAil);
    Serial.print(",");
    Serial.print(rawEle);
    Serial.print(",");
    Serial.print(rawRud);
    Serial.print(" model=");
    Serial.print(gModelLoaded ? "yes" : "no");
    if (gModelLoaded) {
      Serial.print(" ailCfg=");
      Serial.print(gModel.rates_pct[1]);
      Serial.print(",");
      Serial.print(gModel.expo_pct[1]);
      Serial.print(",");
      Serial.print(gModel.subtrim_us[1]);
      Serial.print(",");
      Serial.print(gModel.endpoints_us[1][0]);
      Serial.print("-");
      Serial.print(gModel.endpoints_us[1][1]);
      Serial.print(",");
      Serial.print((gModel.reserved[0] & (1 << 1)) ? "rev" : "norm");
      Serial.print(",ar=");
      Serial.print(gModel.active_rates);
    }
    Serial.print(" trims=");
    Serial.print(digitalRead(PIN_TRIM_RUD_L) == LOW ? "RL" : "--");
    Serial.print(",");
    Serial.print(digitalRead(PIN_TRIM_RUD_R) == LOW ? "RR" : "--");
    Serial.print(",");
    Serial.print(digitalRead(PIN_TRIM_AIL_L) == LOW ? "AL" : "--");
    Serial.print(",");
    Serial.print(digitalRead(PIN_TRIM_AIL_R) == LOW ? "AR" : "--");
    Serial.print(",");
    Serial.print(digitalRead(PIN_TRIM_ELE_D) == LOW ? "ED" : "--");
    Serial.print(",");
    Serial.print(digitalRead(PIN_TRIM_ELE_U) == LOW ? "EU" : "--");
    Serial.println();
  }

  driveBlink(linkFault ? LED_LINK_FAULT : LED_SOLID);
  delay(TX_LOOP_DELAY_MS);
}
