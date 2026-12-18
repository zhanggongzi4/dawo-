"""使用合成 ADC 和实际测底、探鱼流程检查新版单频跟踪。"""
from dataclasses import replace
from unittest import TestCase

from sonar_depth import AUTO_SETTINGS, SHALLOW, mode_settings
from sonar_echo import find_echoes
from sonar_fish import FishTracker, Target
from sonar_v1 import Frame
from sonar_waterfall import Waterfall


def replay(sequence, threshold=75, skip=0):
    cfg = replace(mode_settings(SHALLOW, AUTO_SETTINGS), threshold=threshold)
    history = Waterfall()
    for i, targets in enumerate([[]]*3 + sequence + [[], []], -2):
        data = [1400]*512
        for offset, width, peak in [(300, 8, 950)] + targets:
            for j in range(40+offset, 40+offset+width):
                data[j] += peak
        frame = Frame(i+3+int(bool(skip) and i >= skip), 500000, 40, tuple(data), b'')
        envelope = []
        scan = find_echoes(frame, cfg, adaptive=True, skip_initial=True, envelope=envelope)
        history.add(frame, cfg, scan, envelope)
    return [m for col in history.fish for m in col]


class FishTests(TestCase):
    def test_weak_tracks(self):
        weak = [[(140+5*i,8,200)] for i in range(6)]
        self.assertFalse(replay(weak[:4]))
        mark, = replay(weak)
        self.assertAlmostEqual(mark.span_mm, 12)
        self.assertFalse(replay([[(x,8,200)] for x in (140,155,140,155,140,155)]))
        self.assertFalse(replay([[(140+5*i,8,130)] for i in range(7)]))

    def test_motion_and_background(self):
        for offsets, expected in (((140,)*20, 0), ((140,)*2, 0), ((140,)*3, 1),
                                  ((140,135,130), 1), ((140,135,130,135,140), 1),
                                  (range(90, 230, 10), 1)):
            with self.subTest(offsets=offsets):
                self.assertEqual(len(replay([[(x,8,360)] for x in offsets])), expected)

    def test_missing_and_dropped_ping(self):
        one = [(140,8,360)]
        self.assertEqual(len(replay([one]*3 + [[]] + [one]*3)), 1)
        self.assertEqual(len(replay([one]*3, skip=3)), 1)
        self.assertEqual(len(replay([one, [], one, [], one])), 0)
        self.assertEqual(len(replay([one]*3 + [[], []] + [one]*3)), 2)

    def test_grade_resists_threshold_and_outlier(self):
        for floor in (40, 75, 120):
            mark, = replay([[(140, 8, peak)] for peak in (360, 800, 360)], floor)
            self.assertEqual(mark.grade, 1)

    def test_near_bottom_clearance(self):
        self.assertFalse(replay([[(289,8,360)]]*3))
        self.assertEqual(len(replay([[(288,8,360)]]*3)), 1)

    def test_joined_peaks_and_unresolved_returns(self):
        # 谷底始终在检测门限以上。深谷拆开，浅谷视作未分离。
        for valley, grades in ((120,[1,1]), (270,[None])):
            marks = replay([[(140,8,360), (148,1,valley), (149,8,360)]]*3)
            self.assertEqual([m.grade for m in marks], grades)
        broad, = replay([[(140,24,700)]]*3)
        self.assertTrue(broad.cluster)
        self.assertIsNone(broad.grade)

    def test_global_association_and_single_alert(self):
        tracker = FishTracker()
        columns = []
        marks = []
        # 0.21 可以匹配两条旧轨迹，0.16 只能与较浅的一条关联。
        for depths in ((.20,.24),(.21,.16),(.18,.22),(.19,.23)):
            columns.append([])
            marks += tracker.update([Target(d,360,8,False) for d in depths],
                                    columns[-1], .0015, .45, SHALLOW)
        self.assertEqual(len(tracker.tracks), 2)
        self.assertEqual(sorted(m.depth for m in marks), [.20,.24])
