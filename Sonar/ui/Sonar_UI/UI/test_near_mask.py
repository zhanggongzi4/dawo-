"""验证距离屏蔽的边界、跨界拖尾、标定换算和原始包完整性。"""
from dataclasses import replace
from unittest import TestCase

from sonar_depth import AUTO_SETTINGS, SHALLOW, DEEP, mode_settings
from sonar_echo import find_echoes
from sonar_v1 import FrameParser, pack_frame
from sonar_waterfall import Waterfall


def make_frame(*pulses, seq=1, rate=500000, tx=44, count=512):
    samples = [1900]*count
    for offset, length, level in pulses:
        start = tx+offset
        samples[start:start+length] = [level]*length
    raw = pack_frame(seq, rate, tx, samples)
    frame, = FrameParser().feed(raw)
    return frame


class NearMaskTests(TestCase):
    def setUp(self):
        self.cfg = mode_settings(SHALLOW, AUTO_SETTINGS)

    def test_inclusive_boundary(self):
        for offset in (99,100,101):
            f = make_frame((offset,8,2500),(254,15,2900))
            for adaptive in (False, True):
                envelope = []
                scan = find_echoes(f,self.cfg,envelope=envelope,skip_initial=True,adaptive=adaptive)
                self.assertEqual(scan.start_us,202.)
                self.assertEqual([c.front-f.tx for c in scan.candidates],
                                 [254] if offset <= 100 else [101,254])
                self.assertFalse(any(envelope[:f.tx+101]))
                self.assertEqual(len(envelope),len(f.samples))
                self.assertEqual(f.raw, pack_frame(1,f.rate,f.tx,f.samples))

    def test_mask_tail_and_independent_target(self):
        f = make_frame((87,23,2450),(120,9,2300),(254,15,2900))
        env = []
        scan = find_echoes(f,self.cfg,envelope=env,adaptive=True,skip_initial=True)
        self.assertEqual([c.front-f.tx for c in scan.candidates],[120,254])
        self.assertFalse(any(env[:f.tx+110]))

    def test_calibration_and_speed(self):
        for rate, speed, delay, expected in ((500000,1500,20,111),(500000,1500,-20,91),
                                             (500000,1480,0,102),(50000,1500,0,11)):
            cfg = replace(self.cfg,sound_speed=speed,delay_us=delay)
            f = make_frame(rate=rate,tx=27)
            self.assertEqual(cfg.first_unmasked(f)-f.tx,expected)
        deep = mode_settings(DEEP,AUTO_SETTINGS)
        f = make_frame((80,6,2900),rate=50000,tx=4,count=8192)
        self.assertEqual(find_echoes(f,deep).start_us,240.)

    def test_masked_pulses_cannot_create_fish_or_change_bottom(self):
        h = Waterfall()
        for i in range(12):
            f = make_frame((70+i,9,2400),(254,12,2900),seq=i)
            env = []
            scan = find_echoes(f,self.cfg,envelope=env,adaptive=True,skip_initial=True)
            h.add(f,self.cfg,scan,env)
            self.assertAlmostEqual(h.result.depth_m,.381)
            self.assertFalse(any(h.columns[-1][:64]))
            self.assertEqual(h.front,f.tx+254)
        self.assertFalse(any(h.fish))

    def test_configurable_mask_and_clipping(self):
        f = make_frame((80,9,4095),(254,12,2900))
        self.assertIsNone(find_echoes(f,self.cfg).issue)
        self.assertIn('削顶',find_echoes(f,replace(self.cfg,mask_cm=10)).issue)
        self.assertIn('削顶',find_echoes(f,replace(self.cfg,mask_cm=0)).issue)
        for mask in (-1,60,float('nan')):
            with self.assertRaises(ValueError):
                replace(self.cfg,mask_cm=mask)
