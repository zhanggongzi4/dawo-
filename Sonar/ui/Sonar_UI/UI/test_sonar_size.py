from dataclasses import replace
from unittest import TestCase
from sonar_size import SizeTracker, measure
from sonar_v1 import Frame


def ping(i, peak=350):
    data = [2500]*512
    data[289:313] = [2500+peak]*24
    data[340:360] = [3200]*20
    return Frame(i,500000,44,tuple(data),b'\xaa\x55\x05')


class SizeTests(TestCase):
    def test_gap(self):
        tracker = SizeTracker()
        for i in [1,2,3,4,6,7,8,9]:
            self.assertFalse(tracker.update(ping(i))[1])
        self.assertTrue(tracker.update(ping(10))[1])
        self.assertFalse(tracker.update(ping(11,0))[1])

    def test_bottom_only_and_incompatible(self):
        self.assertIsNone(measure(ping(1,0)))
        self.assertIsNone(measure(replace(ping(1),rate=250000)))
        self.assertIsNone(measure(replace(ping(1),raw=b'')))

    def test_outside_template(self):
        tracker = SizeTracker()
        for i in range(6):
            row, hit = tracker.update(ping(i,800))
            self.assertFalse(hit)
        self.assertIsNotNone(row)
