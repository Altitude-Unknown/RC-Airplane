"""Board test: receiver SBUS test pattern (rx_firmware v8) and fc_board_test.py matching."""
from pathlib import Path
from types import SimpleNamespace
import re
import unittest

import fc_board_test
from test_bind_trim_save import run_cpp

ROOT = Path(__file__).resolve().parent
RX = ROOT / 'rx_firmware/rx_firmware.ino'


def ardupilot_sbus_us(value):
    # ArduPilot's SBUS decoding: 200..1800 corresponds to 1000..2000 us.
    return value * 5 // 8 + 875


class ReceiverTestPatternTests(unittest.TestCase):
    def setUp(self):
        self.source = RX.read_text()

    def test_script_and_firmware_use_the_same_pattern(self):
        values = re.search(r'SBUS_TEST_US\[7\] = \{([^}]*)\}', self.source).group(1)
        self.assertEqual([int(v) for v in values.split(',')], fc_board_test.SBUS_TEST_US)
        self.assertIn(f'SBUS_TEST_RADIO_OK_US = {fc_board_test.SBUS_RADIO_OK_US};', self.source)
        self.assertIn(f'SBUS_TEST_RADIO_FAIL_US = {fc_board_test.SBUS_RADIO_FAIL_US};', self.source)

    def test_pattern_cannot_arm_or_trigger_switch_functions(self):
        us = fc_board_test.SBUS_TEST_US
        self.assertLess(us[2], 950)                    # below THR_FS_VALUE: radio failsafe, no arming
        for aux in us[4:7]:                            # CH5-CH7 low: FBWA, no AUTO, no trim-save
            self.assertLess(aux, 1200)

    def test_frames_decode_to_pattern_and_stop_once_bound(self):
        start = self.source.index('static uint16_t rcMicrosecondsToSbus')
        end = self.source.index('// Return to the locked state and force throttle low.')
        board = self.source[self.source.index('// Board test (fc_board_test.py)'):
                            self.source.index('void runSbusTest()')]
        expected = fc_board_test.SBUS_TEST_US
        run_cpp(r'''
#include "aux_channels.h"
#include <cstring>
#include <cassert>
#include <cstdint>
const uint16_t RC_MIN=1000,RC_MID=1500,RC_MAX=2000;
const uint8_t SBUS_CHANNEL_COUNT=16,SBUS_CHANNEL_PAYLOAD_SIZE=22,SBUS_FRAME_SIZE=25;
const uint32_t SBUS_FRAME_PERIOD_US=10000;
const uint32_t BIND_MAGIC=0x42494E44UL;
struct BindStore{uint32_t magic;uint32_t bindCode;uint32_t crc;} g_bind={0,0,0};
bool bindMode=false,bindRestartRequired=false,haveSbusControl=false,radioInitialized=true;
uint16_t sbus_a=1500,sbus_e=1500,sbus_t=1000,sbus_r=1500;uint8_t sbusAuxFlags=0;unsigned sbusFrames=0;
uint32_t fakeMicros=0; uint32_t micros(){return fakeMicros;}
struct Port {uint8_t data[25];void write(uint8_t* p,unsigned n){assert(n==25);memcpy(data,p,n);}} sbusSerial;
''' + self.source[start:end] + board + r'''
int channel(int index){
 int result=0;for(int bit=0;bit<11;bit++){
 int offset=index*11+bit;result|=((sbusSerial.data[1+offset/8]>>(offset%8))&1)<<bit;
 }return result;
}
int us(int index){return channel(index)*5/8+875;}
int main(){
 const int expected[7]={''' + ','.join(map(str, expected)) + r'''};
 fakeMicros=20000; serviceUnboundSbusTest(); assert(sbusFrames==1);
 for(int i=0;i<7;i++) assert(us(i)==expected[i]);
 assert(us(7)==''' + str(fc_board_test.SBUS_RADIO_OK_US) + r''');
 for(int ch=8;ch<16;ch++) assert(us(ch)==1500);
 radioInitialized=false; fakeMicros=40000; serviceUnboundSbusTest(); assert(sbusFrames==2);
 assert(us(7)==''' + str(fc_board_test.SBUS_RADIO_FAIL_US) + r''');
 // 100 Hz: nothing more until the frame period has passed.
 fakeMicros=45000; serviceUnboundSbusTest(); assert(sbusFrames==2);
 // Never once bound, in bind mode, or with a live transmitter.
 g_bind.magic=BIND_MAGIC; fakeMicros=80000; serviceUnboundSbusTest(); assert(sbusFrames==2);
 g_bind.magic=0; bindMode=true; fakeMicros=100000; serviceUnboundSbusTest(); assert(sbusFrames==2);
 bindMode=false; haveSbusControl=true; fakeMicros=120000; serviceUnboundSbusTest(); assert(sbusFrames==2);
}
''', ROOT / 'rx_firmware')


def rc(values, count=16):
    fields = {f'chan{i + 1}_raw': v for i, v in enumerate(values)}
    return SimpleNamespace(chancount=count, **fields)


class PatternMatchingTests(unittest.TestCase):
    def test_exact_pattern_matches(self):
        frame = rc(fc_board_test.SBUS_TEST_US + [1800])
        good, ch8, _ = fc_board_test.match_test_pattern([frame] * 6)
        self.assertEqual((good, ch8), (6, 1800))

    def test_failsafe_trims_on_roll_pitch_yaw_still_match(self):
        # Seen on hardware: ArduPlane in radio failsafe reports CH1/2/4 at trim.
        frame = rc([1500, 1500, 900, 1500, 1050, 1100, 1150, 1800])
        good, ch8, _ = fc_board_test.match_test_pattern([frame] * 6)
        self.assertEqual((good, ch8), (6, 1800))

    def test_real_transmitter_does_not_match(self):
        frame = rc([1500, 1500, 1000, 1500, 1000, 1000, 1000, 1500])
        good, _, seen = fc_board_test.match_test_pattern([frame] * 6)
        self.assertEqual(good, 0)
        self.assertEqual(seen[2], 1000)

    def test_radio_flag_from_ch8(self):
        ok = fc_board_test.Result('radio')
        fc_board_test.radio_from_ch8(ok, 1800)
        self.assertEqual(ok.status, fc_board_test.PASS)
        bad = fc_board_test.Result('radio')
        fc_board_test.radio_from_ch8(bad, 1200)
        self.assertEqual(bad.status, fc_board_test.FAIL)


if __name__ == '__main__':
    unittest.main()
