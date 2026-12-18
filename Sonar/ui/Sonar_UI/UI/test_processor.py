"""六层接口的离线回归，旧入口仍由原有用例覆盖。"""
from io import BytesIO
from unittest import TestCase

from algorithm.depth import AUTO_SETTINGS, SHALLOW, mode_settings
from algorithm.processor import SonarProcessor
from communication.protocol import FrameStream
from model.frame import Frame
from model.sonar_result import SonarResult
from storage.recorder import append_frame
from storage.replay import demo_packet, iter_frames
from test_temperature import packet
from test_trigger import packet as trigger_packet


class ProcessorTests(TestCase):
    def test_new_and_legacy_imports(self):
        from sonar_stream import FrameStream as OldStream
        from sonar_v1 import Frame as OldFrame
        from sonar_waterfall import Waterfall
        from render.waterfall import Waterfall as CurrentWaterfall
        self.assertIs(Frame, OldFrame)
        self.assertIs(FrameStream, OldStream)
        self.assertIs(Waterfall, CurrentWaterfall)

    def test_mixed_recording(self):
        raw = demo_packet() + packet(2, 2786) + b''.join(
            trigger_packet(v, v) for v in range(6, 10))
        frames = list(iter_frames(BytesIO(raw)))
        self.assertEqual([f.raw[2] for f in frames], [1, 5, 6, 7, 8, 9])
        recording = BytesIO()
        for frame in frames:
            append_frame(recording, frame)
        self.assertEqual(recording.getvalue(), raw)

    def test_process_without_window(self):
        processor = SonarProcessor()
        cfg = mode_settings(SHALLOW, AUTO_SETTINGS)
        raw = b''.join(packet(i, 2786) for i in range(1, 7))
        results = [processor.process(f, cfg) for f in iter_frames(BytesIO(raw))]
        last = results[-1]
        self.assertIsInstance(last, SonarResult)
        self.assertEqual(last.frame_id, 6)
        self.assertAlmostEqual(last.temperature_c, 25, places=1)
        self.assertAlmostEqual(last.settings.sound_speed, 1496.7, places=1)
        self.assertAlmostEqual(last.depth.depth_m, 300*last.settings.sound_speed/1e6)
        self.assertEqual(sum(len(r.marks) for r in results), 1)
        self.assertEqual(len(processor.columns), 6)
