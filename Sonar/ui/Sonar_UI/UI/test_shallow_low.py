"""100 kHz 浅水模拟数据，和实测重放分开统计。"""
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from tempfile import TemporaryDirectory
import json

from sonar_capture import Capture
from sonar_depth import mode_settings, SHALLOW, AUTO_SETTINGS
from sonar_echo import find_echoes
from sonar_size import measure, SizeTracker
from sonar_v1 import Frame


def ping(seq=1, version=8, peak=280, bottom=340):
    samples = [3200-2*i for i in range(512)]
    for center, height in ((peak, 360), (bottom, 700)):
        if center:
            for i in range(center-18,center+19):
                samples[i] += round(height*(18-abs(i))/18)
    return Frame(seq,500000,44,tuple(samples),bytes([170,85,version]))


class LowBandTests(TestCase):
    def test_sloping_background(self):
        for version in (6,8):
            cfg = mode_settings(SHALLOW,AUTO_SETTINGS)
            for peak,bottom,n in [(None,None,0),(None,340,1),(280,340,2)]:
                scan = find_echoes(ping(version=version,peak=peak,bottom=bottom),cfg,adaptive=True)
                self.assertEqual(len(scan.candidates),n)
                self.assertFalse(scan.issue)

    def test_near_bottom(self):
        self.assertAlmostEqual(measure(ping()).depth_cm,35,delta=.45)
        for f in (ping(peak=None),ping(peak=325),ping(version=6),
                  replace(ping(),rate=50000),replace(ping(),tx=65535)):
            self.assertIsNone(measure(f))
        raw=list(ping().samples)
        raw[340]=4095
        self.assertIsNone(measure(replace(ping(),samples=tuple(raw))))

    def test_no_length_transfer(self):
        t=SizeTracker()
        t.limits={}
        for i in range(5):
            item,hit=t.update(ping(i))
        self.assertIsNotNone(item)
        self.assertFalse(hit)
        self.assertIsNone(t.update(ping(6))[0])

    def test_band_change(self):
        with TemporaryDirectory() as folder:
            c=Capture(Path(folder))
            try:
                for i in range(5):
                    c.add(ping(i))
                c.add(ping(5,9))
                self.assertFalse(c.windows)
                self.assertLessEqual(len(c.rows),1)
            finally:
                c.close()
            bands=json.loads((c.path/'summary.json').read_text(encoding='utf8'))['by_band']
            self.assertEqual(bands['100 kHz']['windows'],1)
            self.assertEqual(bands['600 kHz']['windows'],0)
