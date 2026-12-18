from binascii import crc_hqx
from io import BytesIO
from unittest import TestCase

from sonar_depth import AUTO_SETTINGS, SHALLOW, mode_settings
from sonar_echo import find_echoes
from sonar_stream import FrameStream, append_frame
from sonar_temperature import compensate, freshwater_speed, temperature_c
from sonar_v1 import HEADER, CRC, SYNC
from sonar_waterfall import Waterfall


def packet(seq, adc):
    samples = [1400]*512
    samples[340:348] = [2350]*8
    if seq >= 4:
        start = 180+5*(seq-4)
        samples[start:start+8] = [1760]*8
    body = bytearray(HEADER.pack(SYNC, 5, seq, 512, 500000, 40))
    body.extend(adc.to_bytes(2, 'little'))
    for a,b in zip(samples[::2], samples[1::2]):
        body.extend((a | b << 12).to_bytes(3, 'little'))
    return body + CRC.pack(crc_hqx(body[2:], 65535))


class TemperatureTests(TestCase):
    def test_ntc(self):
        for adc in (None, 0, 2, 4093, 4095, 65535, 100):
            self.assertIsNone(temperature_c(adc))
        self.assertAlmostEqual(temperature_c(2786), 25, places=1)
        self.assertAlmostEqual(freshwater_speed(20), 1482.36, places=1)
        self.assertAlmostEqual(freshwater_speed(25), 1496.71, places=1)

    def test_crc_and_replay(self):
        stream = FrameStream()
        bad = packet(1, 2000)
        bad[HEADER.size] ^= 1
        raw = packet(2, 2786)
        self.assertFalse(stream.feed(bad+raw[:16]))
        frame, = stream.feed(raw[16:])
        self.assertEqual(stream.parser.bad_crc, 1)
        self.assertEqual(frame.ntc_adc, 2786)
        recording = BytesIO()
        append_frame(recording, frame)
        recording.seek(0)
        self.assertEqual(FrameStream().read_next(recording), frame)
        invalid, = stream.feed(packet(3, 65535))
        self.assertIs(compensate(AUTO_SETTINGS, invalid), AUTO_SETTINGS)

    def test_geometry_and_history(self):
        base = mode_settings(SHALLOW, AUTO_SETTINGS)
        history = Waterfall()
        stream = FrameStream()
        for seq in range(1,7):
            frame, = stream.feed(packet(seq, 2786+seq%2))
            cfg = compensate(base, frame)
            env = []
            scan = find_echoes(frame,cfg,envelope=env,adaptive=True,skip_initial=True)
            history.add(frame,cfg,scan,env,True,base)
        self.assertEqual(len(history.columns), 6)
        self.assertAlmostEqual(history.bottoms[-1], 300*cfg.sound_speed/1e6, places=4)
        mark, = [m for col in history.fish for m in col]
        self.assertAlmostEqual(mark.depth, 140*cfg.sound_speed/1e6)
        self.assertAlmostEqual(mark.span_mm, 8*cfg.sound_speed/1000)
        self.assertIn('1496.7 m/s', history.water_info)
