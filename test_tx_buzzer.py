"""Run the production non-blocking buzzer/timer and Config Mode test commands."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class TransmitterBuzzerTests(unittest.TestCase):
    def test_actual_alarm_schedule_patterns_pause_rollover_and_commands(self):
        source = (ROOT / 'PCB/TxV3/TxV3_Full_M0/flight_core.h').read_text()
        constants = source[source.index('const uint8_t PIN_BUZZER'):source.index('// ---------------- OLED Setup Menu')]
        state = source[source.index('uint32_t throttleRunMs'):source.index('// FRAM model')]
        functions = source[source.index('bool buzzerActive()'):source.index('bool menuButtonEvent(')]
        harness = r'''
#include <stdint.h>
#include <cassert>
#include <string>
#include <sstream>
#include <vector>
uint32_t clockMs = 0;
uint32_t millis() { return clockMs; }
struct String {
  std::string value;
  String(const char* s): value(s) {}
  bool operator==(const char* s) const { return value == s; }
  bool operator!=(const char* s) const { return value != s; }
};
struct Console {
  std::ostringstream buffer;
  template <typename T> void print(T v) { buffer << v; }
  template <typename T> void println(T v) { buffer << v << "\n"; }
} Serial;
struct Tone { uint32_t at; uint16_t hz; };
std::vector<Tone> tones;
int activeHz = 0;
void tone(uint8_t pin, uint16_t hz) { assert(pin == 11); activeHz = hz; tones.push_back({clockMs,hz}); }
void noTone(uint8_t pin) { assert(pin == 11); activeHz = 0; }
''' + constants + state + functions + r'''
void tick(uint32_t now, uint16_t throttle) {
  clockMs = now; updateBuzzer(now); updateThrottleTimer(throttle, now);
}
void reset() {
  processBuzzerCommand("STOP"); tones.clear();
  throttleRunMs = lastThrottleTimerMs = 0;
  nextThrottleAlarmMs = FIRST_THROTTLE_ALARM_MS;
}
int main() {
  assert(FIRST_THROTTLE_ALARM_MS == 300000 && REPEAT_THROTTLE_ALARM_MS == 60000);
  reset(); tick(100, 1000);
  for (uint32_t t = 110; t <= 600100; t += 10) tick(t, 1080);
  assert(throttleRunMs == 0 && tones.empty()); // idle never starts a warning
  reset(); tick(100, 1500);
  for (uint32_t t = 110; t < 300100; t += 10) tick(t, 1500);
  assert(tones.empty());
  tick(300100, 1500);
  assert(throttleRunMs == 300000 && activeBeepPattern == FIVE_MIN_PATTERN);
  assert(tones.size() == 1 && tones[0].hz == 2000);
  assert(nextThrottleAlarmMs == 360000);
  for (uint32_t t = 300110; t <= 306000; t += 10) tick(t, 1500);
  assert(!buzzerActive() && activeHz == 0 && tones.size() == 8);
  for (uint32_t t = 306010; t < 360100; t += 10) tick(t, 1500);
  assert(tones.size() == 8);
  tick(360100, 1500);
  assert(activeBeepPattern == ONE_MIN_PATTERN && nextThrottleAlarmMs == 420000);
  for (uint32_t t = 360110; t <= 420100; t += 10) tick(t, 1500);
  assert(tones.size() == 13 && activeBeepPattern == ONE_MIN_PATTERN);

  reset(); tick(100, 1500);
  for (uint32_t t = 110; t <= 120100; t += 10) tick(t, 1500);
  for (uint32_t t = 120110; t <= 240100; t += 10) tick(t, 1000);
  assert(throttleRunMs == 120000 && tones.empty());
  for (uint32_t t = 240110; t < 420100; t += 10) tick(t, 1500);
  assert(tones.empty()); tick(420100, 1500);
  assert(activeBeepPattern == FIVE_MIN_PATTERN); // 5min running, not wall time

  reset(); tick(UINT32_MAX - 100, 1500); tick(99, 1500);
  assert(throttleRunMs == 200); // millis rollover
  reset(); clockMs = UINT32_MAX - 100;
  processBuzzerCommand("ONE_MIN");
  assert(buzzerActive() && activeHz == 2600);
  clockMs = 258; updateBuzzer(clockMs); assert(activeHz == 2600);
  clockMs = 259; updateBuzzer(clockMs); assert(activeHz == 0);

  reset(); clockMs = 100;
  processBuzzerCommand("FIVE_MIN");
  assert(activeBeepPattern == FIVE_MIN_PATTERN && tones.size() == 1);
  processBuzzerCommand("ONE_MIN");
  assert(activeBeepPattern == FIVE_MIN_PATTERN && tones.size() == 1); // busy
  processBuzzerCommand("STOP"); assert(!buzzerActive() && activeHz == 0);
  processBuzzerCommand("ONE_MIN");
  assert(activeBeepPattern == ONE_MIN_PATTERN && tones.size() == 2);
  processBuzzerCommand("STATUS");
  assert(Serial.buffer.str().find("\"first_alarm_ms\":300000") != std::string::npos);
  assert(Serial.buffer.str().find("\"repeat_ms\":60000") != std::string::npos);
  assert(throttleRunMs == 0 && nextThrottleAlarmMs == FIRST_THROTTLE_ALARM_MS);
  processBuzzerCommand("STOP");
  const size_t count = tones.size();
  processBuzzerCommand("INVALID");
  assert(!buzzerActive() && tones.size() == count);

  // Bind trim-save chirp: two short 3.4 kHz tones, done in 210 ms, and it
  // never interrupts a flight-time warning that is already playing.
  const uint8_t trimCount = sizeof(TRIM_SENT_PATTERN) / sizeof(TRIM_SENT_PATTERN[0]);
  reset(); clockMs = 1000;
  startBuzzerPattern(TRIM_SENT_PATTERN, trimCount, clockMs);
  assert(activeBeepPattern == TRIM_SENT_PATTERN && activeHz == 3400);
  for (uint32_t t = 1010; t <= 1300; t += 10) { clockMs = t; updateBuzzer(t); }
  assert(!buzzerActive() && activeHz == 0 && tones.size() == 2);
  assert(tones[1].hz == 3400 && tones[1].at == 1140);
  reset(); clockMs = 100; processBuzzerCommand("FIVE_MIN");
  startBuzzerPattern(TRIM_SENT_PATTERN, trimCount, clockMs);
  assert(activeBeepPattern == FIVE_MIN_PATTERN && tones.size() == 1);
  processBuzzerCommand("STOP");

  // Throttle lock: the lock branch restarts the pattern every pass; it plays
  // a 1.4 kHz then 0.9 kHz note and repeats every 2 s, never overlapping.
  const uint8_t lockCount = sizeof(THROTTLE_LOCK_PATTERN) / sizeof(THROTTLE_LOCK_PATTERN[0]);
  reset();
  for (uint32_t t = 1000; t <= 7300; t += 10) {
    clockMs = t; updateBuzzer(t);
    startBuzzerPattern(THROTTLE_LOCK_PATTERN, lockCount, t);
  }
  assert(tones.size() == 8); // 1000, 3000, 5000, 7000 cycles: two notes each
  for (size_t i = 0; i < tones.size(); i += 2) {
    assert(tones[i].hz == 1400 && tones[i + 1].hz == 900);
    assert(tones[i].at == 1000 + 2000 * (i / 2));
    assert(tones[i + 1].at == tones[i].at + 260);
  }
  processBuzzerCommand("STOP");

  // Radio failure LED: two 150 ms flashes, then off for the rest of 1.4 s.
  // Count rising edges over 7 s: exactly two per period, unlike the even
  // 5 Hz throttle-lock blink (35 flashes in 7 s).
  int edges = 0; bool was = false; uint32_t onMs = 0;
  for (uint32_t t = 0; t < 7000; t++) {
    const bool on = radioFailLedOn(t);
    if (on && !was) edges++;
    if (on) onMs++;
    was = on;
  }
  assert(edges == 10 && onMs == 1500);
  assert(radioFailLedOn(0) && !radioFailLedOn(200) && radioFailLedOn(350));
  assert(!radioFailLedOn(500) && !radioFailLedOn(1399) && radioFailLedOn(1400));

  // Buddy link fault: three falling notes (1.8, 1.3, 0.9 kHz) at power-up,
  // repeated every 10 s only on a silent Student radio.
  const uint8_t faultCount = sizeof(LINK_FAULT_PATTERN) / sizeof(LINK_FAULT_PATTERN[0]);
  reset(); clockMs = 1000;
  startBuzzerPattern(LINK_FAULT_PATTERN, faultCount, clockMs);
  for (uint32_t t = 1010; t <= 2500; t += 10) { clockMs = t; updateBuzzer(t); }
  assert(!buzzerActive() && tones.size() == 3);
  assert(tones[0].hz == 1800 && tones[1].hz == 1300 && tones[2].hz == 900);
  assert(LINK_FAULT_STUDENT_REPEAT_MS == 10000);

  // Its LED is mostly on with two 120 ms blinks off every 2 s, so it matches
  // neither the solid flight LED nor the mostly-off radio-fail flashes.
  int offEdges = 0; bool wasOn = true; uint32_t offMs = 0;
  for (uint32_t t = 0; t < 8000; t++) {
    const bool on = linkFaultLedOn(t);
    if (!on && wasOn) offEdges++;
    if (!on) offMs++;
    wasOn = on;
  }
  assert(offEdges == 8 && offMs == 960);
  assert(!linkFaultLedOn(0) && linkFaultLedOn(180) && !linkFaultLedOn(300) && linkFaultLedOn(1999));
}
'''
        with tempfile.TemporaryDirectory() as directory:
            cpp = Path(directory) / 'buzzer.cpp'
            binary = Path(directory) / 'buzzer'
            cpp.write_text(harness)
            subprocess.run(['c++', '-std=c++11', '-Wall', '-Wextra', '-Werror',
                            str(cpp), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
