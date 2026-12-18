"""浅水、深水共用的行船抗干扰回归检查。"""
from unittest import TestCase

from sonar_depth import AUTO_SETTINGS, SHALLOW, DEEP, mode_settings
from sonar_echo import find_echoes
from sonar_v1 import Frame
from sonar_waterfall import Waterfall


class BoatTests(TestCase):
    def start(self, mode):
        self.h = Waterfall()
        self.cfg = mode_settings(mode, AUTO_SETTINGS)
        self.seq = 0
        self.n, self.rate, self.tx, self.bottom, self.width = (
            (512,500000,40,.45,8) if mode == SHALLOW else (8192,50000,4,6.,3))
        self.step = 750/self.rate

    def ping(self, fish=None, bottom=None, noise=0, clutter=False, lost=False):
        self.seq += 1
        data = [1250 + (-1)**i * noise for i in range(self.n)]
        if bottom is None:
            bottom = self.bottom
        pulses = [(fish, 340), (None if lost else bottom, 850)]
        if clutter:
            pulses.extend((self.bottom*.28 + i*self.bottom*.043, 125) for i in range(12))
        for d, amplitude in pulses:
            if d is not None:
                start = self.tx + round(d/self.step)
                for i in range(start, start+self.width):
                    data[i] += amplitude
        frame = Frame(self.seq, self.rate, self.tx, tuple(data), b'')
        envelope = []
        scan = find_echoes(frame, self.cfg, adaptive=True, skip_initial=True, envelope=envelope)
        if clutter:
            self.assertGreater(len(scan.candidates),10)
        self.h.add(frame, self.cfg, scan, envelope)
        return self.h.result.depth_m

    def test_dense_echoes_still_measure(self):
        for mode in (SHALLOW, DEEP):
            self.start(mode)
            for _ in range(25):
                self.assertAlmostEqual(self.ping(clutter=True), self.bottom, delta=self.step)
            self.assertTrue(all(self.h.bottoms))

    def test_quality_and_recovery(self):
        for mode in (SHALLOW, DEEP):
            self.start(mode)
            self.ping()
            self.assertAlmostEqual(self.ping(noise=50), self.bottom, delta=self.step)
            self.assertEqual(self.h.result.confidence,'低')
            self.assertIsNone(self.ping(lost=True))
            self.assertAlmostEqual(self.ping(), self.bottom, delta=self.step)

    def test_isolated_false_bottom(self):
        for mode in (SHALLOW, DEEP):
            self.start(mode)
            self.ping()
            self.assertIsNone(self.ping(bottom=self.bottom*.7))
            self.assertAlmostEqual(self.ping(), self.bottom, delta=self.step)
            for _ in range(2):
                self.assertIsNone(self.ping(bottom=self.bottom*1.25))
            self.assertAlmostEqual(self.ping(bottom=self.bottom*1.25),self.bottom*1.25,delta=self.step)

    def test_hull_heave(self):
        for mode in (SHALLOW, DEEP):
            self.start(mode)
            self.ping()
            for n in (0, 3, 6, 3, 0, -3, 0):
                delta = n*self.step
                self.ping(.6*self.bottom+delta, self.bottom+delta)
            self.ping()
            self.ping()
            self.assertFalse(any(self.h.fish))

    def test_track_through_lost_bottom(self):
        for mode in (SHALLOW, DEEP):
            self.start(mode)
            self.ping()
            d = self.bottom*.65
            change = 5*self.step
            self.ping(d)
            self.ping(d-change)
            self.assertIsNone(self.ping(lost=True))
            self.assertFalse(any(self.h.fish))
            self.ping(d-3*change)
            self.assertEqual(sum(map(len,self.h.fish)),1)
            self.ping(lost=True)
            for n in (5,6,7):
                self.ping(d-n*change)
            self.ping()
            self.ping()
            self.assertEqual(sum(map(len,self.h.fish)),1)
