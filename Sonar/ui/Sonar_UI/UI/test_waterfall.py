import unittest
from dataclasses import replace

from sonar_depth import DepthSettings, select_bottom, BottomTracker, AUTO_SETTINGS, NEAR_SETTINGS, BUCKET_SETTINGS
from sonar_echo import find_echoes, EchoScan, EchoCandidate
from sonar_v1 import FrameParser, demo_packet, waterfall_demo, NO_TX, pack_frame, COUNT
from sonar_waterfall import FishMark, Waterfall, COLS, ROWS, TERRAIN_HOLD, terrain_profile, paint_terrain
from sonar_control import ControlParser, SET_RATE, set_rate


class WaterfallTests(unittest.TestCase):
    def setUp(self):
        self.history = Waterfall()
        self.settings = DepthSettings()

    def add(self, raw):
        frame, = FrameParser().feed(raw)
        envelope = []
        scan = find_echoes(frame, self.settings, envelope=envelope)
        self.bottom = select_bottom(frame, scan, self.settings)
        return self.history.add(frame, self.settings, scan, envelope)

    def test_terrain_smoothing_and_gaps(self):
        depths = [.2, .2, .28, .2, .2, .5, .5, None, .3]
        gaps = [False]*len(depths)
        gaps[5] = True
        line = terrain_profile(depths, gaps, .6, COLS)[-9:]
        self.assertAlmostEqual(line[2], .216)
        self.assertEqual(depths[2], .28)
        self.assertIsNone(depths[7])
        self.assertLess(line[4], .21)
        self.assertGreater(line[5], .45)
        self.assertTrue(line[6] > line[7] > line[8])

    def test_terrain_reconnects_short_dropout(self):
        depths = [.21]*10 + [None]*TERRAIN_HOLD
        gaps = [False]*COLS
        live = terrain_profile(depths, gaps, .6, COLS)
        self.assertAlmostEqual(live[-1], .21)
        recovered = depths + [.39]*10
        line = terrain_profile(recovered, gaps, .6, COLS*4)[-len(recovered)*4:]
        self.assertAlmostEqual(line[0], .21)
        self.assertAlmostEqual(line[-1], .39)
        self.assertTrue(all(-1e-10 <= b-a <= .005001 for a,b in zip(line,line[1:])))
        self.assertEqual(depths[-TERRAIN_HOLD:], [None]*TERRAIN_HOLD)

    def test_terrain_stops_at_long_dropout_or_frame_break(self):
        depths = [None, .21] + [None]*(TERRAIN_HOLD+2) + [.38]
        gaps = [False]*len(depths)
        line = terrain_profile(depths, gaps, .6, COLS)[-len(depths):]
        self.assertIsNone(line[0])
        self.assertEqual(line[-3:-1], [None, None])
        self.assertAlmostEqual(line[-1], .38)
        line = terrain_profile([.2,None,None,.4], [False,False,True,False], .6, COLS)
        self.assertAlmostEqual(line[-3], .2)
        self.assertIsNone(line[-2])
        self.assertAlmostEqual(line[-1], .4)

    def test_terrain_fill_boundaries(self):
        pixels = bytearray(3*4*40)
        paint_terrain(pixels, 4, 40, [.001, None, .3, .6], .6)
        self.assertEqual(len(pixels), 3*4*40)
        self.assertFalse(any(pixels[3::12]))
        self.assertTrue(pixels[0])
        self.assertFalse(pixels[6])
        self.assertTrue(pixels[-3])

    def test_bucket_window(self):
        for offset in (280, 344, 440):
            samples = [1300] * COUNT
            tx = 53
            for pos, peak in ((10, 1600), (offset, 1200), (2 * offset, 1500)):
                samples[tx+pos:tx+pos+45] = [1300 + peak] * 45
            frame, = FrameParser().feed(pack_frame(1, 600000, tx, samples))
            if offset == 344:
                self.assertFalse(find_echoes(frame, NEAR_SETTINGS, skip_initial=True).candidates)
            scan = find_echoes(frame, BUCKET_SETTINGS, skip_initial=True)
            result = BottomTracker().update(frame, scan, BUCKET_SETTINGS)
            self.assertAlmostEqual(result.depth_m, offset / 800)

    def ping(self, seq, *echoes, noise=0, settings=AUTO_SETTINGS):
        tx = 53
        samples = [1300 + (-1)**i * noise for i in range(COUNT)]
        for offset, strength in echoes:
            i = tx + offset
            samples[i:i+18] = [1300 + strength] * 18
        frame, = FrameParser().feed(pack_frame(seq, 600000, tx, samples))
        envelope = []
        scan = find_echoes(frame, settings, envelope=envelope, skip_initial=True, adaptive=True)
        self.history.add(frame, settings, scan, envelope)
        return self.history.result.depth_m

    def test_auto_multipath(self):
        for offset in (90, 130, 344):
            self.history = Waterfall()
            for seq in range(3):
                d = self.ping(seq, (offset, 800), (2*offset, 1050), (3*offset, 550),
                              settings=replace(AUTO_SETTINGS,mask_cm=0) if offset==90 else AUTO_SETTINGS)
            self.assertAlmostEqual(d, offset / 800)

    def test_two_strong_targets(self):
        bottom = (800, 600)
        self.ping(1, bottom)
        for i in range(2, 5):
            self.assertEqual(self.ping(i, (205+i, 1600), (510, 1000), bottom), 1)
        self.ping(5, bottom)
        self.assertFalse(any(self.history.fish))  # 等待一次漏检
        self.ping(6, bottom)
        self.assertEqual(len(self.history.fish[1]), 2)

    def test_auto_short_gaps_and_reacquisition(self):
        for seq in (1, 3, 5, 7):
            d = self.ping(seq, (344, 800), (688, 900), (1032, 500))
            if seq >= 5:
                self.assertAlmostEqual(d, .43)
        self.assertEqual(len(self.history.times), 1)
        self.assertIsNone(self.ping(15, (344, 800), (688, 900), (1032, 500)))

    def test_slope_spike_and_step(self):
        for i in range(15):
            self.assertAlmostEqual(self.ping(i, (344+i*8, 700)), (344+i*8)/800)
        self.assertAlmostEqual(self.history.bottoms[-1], 448/800)
        self.assertIsNone(self.ping(15, (200, 1500)))
        self.assertAlmostEqual(self.ping(16, (472, 700)), 472/800)
        self.assertIsNone(self.ping(17, (850, 700)))
        self.assertIsNone(self.ping(18, (850, 700)))
        self.assertAlmostEqual(self.ping(19, (850, 700)), 850/800)
        self.assertAlmostEqual(self.history.bottoms[-1], 850/800)
        self.assertFalse(any(self.history.fish))

    def test_noise_and_gaps(self):
        self.assertIsNone(self.ping(1, (240, 110), noise=20))
        for seq in (2, 3, 4):
            self.assertAlmostEqual(self.ping(seq, (160, 400), (344, 800), noise=20), .43)
        self.assertAlmostEqual(self.ping(6, (344, 800)), .43)
        self.assertTrue(self.history.breaks[-1])
        self.assertFalse(any(self.history.fish))
        self.assertIsNone(self.ping(7))
        self.assertIsNone(self.history.bottoms[-1])

    def test_depth_alignment(self):
        for rate in (300000, 600000):
            for tx in (120, 200):
                self.add(demo_packet(tx, rate, tx))
                col = self.history.columns[-1]
                self.assertEqual(col.index(max(col)), int(1.25 * ROWS / self.history.limit))
        self.add(demo_packet(201, tx=NO_TX))
        self.assertFalse(any(self.history.columns[-1]))
        self.assertIsNone(self.history.previous)

    def test_fish_labels_and_grades(self):
        for depth, label in ((.23,'0.2↑'), (.25,'0.3↓'), (.26,'0.3↓'), (.1+.2,'0.3'),
                             (.97,'1.0↓'), (1.84,'1.8↑'), (12.65,'12.7↓')):
            self.assertEqual(FishMark(depth, 4).label, label)
        self.assertEqual([FishMark(.23,r).grade for r in (3.99,4,7.99,8)], [0,1,1,2])

    def test_fish(self):
        events = []
        for index, raw in enumerate(waterfall_demo(COLS)):
            if '疑似目标' in self.add(raw):
                events.append(index)
            if index == 38:
                self.assertLess(self.history.front, self.bottom.front)
        self.assertEqual(events, [39, 94, 158])  # 运动目标第 3 帧就确认
        marks = [m for column in self.history.fish for m in column]
        self.assertEqual([m.grade for m in marks], [0,1,2])
        self.assertEqual([m.label for m in marks], ['0.2↑', '0.3↓', '1.6'])
        self.assertEqual([i for i,d in enumerate(self.history.fish) if d], [37, 92, 156])
        self.assertEqual(len(self.history.columns), COLS)

    def test_calibration(self):
        for i in range(21):
            self.add(demo_packet(i))
        self.assertAlmostEqual(self.history.calibrated_delay(1.28), -40)
        with self.assertRaises(ValueError):
            self.history.calibrated_delay(20)
        self.add(demo_packet(25))
        with self.assertRaises(ValueError):
            self.history.calibrated_delay(1.28)

    def test_gap_does_not_insert_blank_columns(self):
        for seq in (1, 2, 5, 9, 10):
            self.add(demo_packet(seq))
        self.assertEqual(len(self.history.columns), 5)
        self.assertTrue(all(any(col) for col in self.history.columns))
        self.assertEqual(len(self.history.bottoms), 5)
        self.assertEqual(len(self.history.fish), 5)
        self.assertEqual(len(self.history.times), 2)

    def test_gain_leaves_measurement_unchanged(self):
        frame, = FrameParser().feed(demo_packet())
        envelope = []
        scan = find_echoes(frame, self.settings, envelope=envelope)
        other = Waterfall()
        self.history.add(frame, self.settings, scan, envelope, True)
        other.add(frame, self.settings, scan, envelope, False)
        self.assertEqual(self.history.result, other.result)
        self.assertNotEqual(self.history.columns, other.columns)

    def test_multipath_tracking(self):
        tracker = BottomTracker()
        def run(seq, third=900):
            frame, = FrameParser().feed(demo_packet(seq))
            scan = EchoScan(tuple(EchoCandidate(frame.tx+i, frame.tx+i+12, 150)
                                  for i in (300, 600, third)))
            return tracker.update(frame, scan, self.settings).depth_m
        self.assertIsNone(run(1))
        self.assertIsNone(run(2))
        self.assertAlmostEqual(run(3), 0.375)
        self.assertIsNone(run(5))
        self.assertIsNone(run(6, 740))
        self.assertIsNone(run(7))
        self.assertIsNone(run(8))
        self.assertAlmostEqual(run(9), 0.375)

    def test_range_switch(self):
        for rate in (600000, 500000, 300000, 150000, 60000, 30000, 15000, 10000):
            command, = ControlParser().feed(set_rate(7, rate))
            self.assertEqual((command.kind, int.from_bytes(command.payload, 'little')), (SET_RATE, rate))
            tx = round(rate * 80e-6)
            data = [1900] * COUNT
            width = max(2, round(rate * 30e-6))
            data[tx+3500:tx+3500+width] = [2300] * width
            self.add(pack_frame(1, rate, tx, data))
            self.assertAlmostEqual(self.bottom.depth_m, 3500 * 750 / rate)
            self.assertEqual(len(self.history.columns), 1)
            self.assertGreater(self.history.limit, self.bottom.depth_m)
        with self.assertRaises(ValueError):
            set_rate(8, 9999)

    def test_tank_ringing(self):
        samples = [2000] * COUNT
        samples[120:240] = [3100] * 120
        samples[440:460] = [2210] * 20
        samples[2200:2220] = [2800] * 20
        frame, = FrameParser().feed(pack_frame(1, 600000, 120, samples))
        settings = DepthSettings(search_end_us=2_000_000 / 1500)
        self.assertEqual(find_echoes(frame, replace(settings,mask_cm=0)).issue, '回波前沿在搜索区之外')
        self.assertIsNone(find_echoes(frame, settings).issue)
        envelope = []
        scan = find_echoes(frame, settings, envelope=envelope, skip_initial=True)
        self.assertEqual([item.front for item in scan.candidates], [440])
        self.assertAlmostEqual(select_bottom(frame, scan, settings).depth_m, 0.4)
        self.history.add(frame, settings, scan, envelope)
        self.assertEqual(self.history.limit, 1.0)


if __name__ == '__main__':
    unittest.main()
