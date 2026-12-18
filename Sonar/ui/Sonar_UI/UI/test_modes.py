"""双模式的变长帧、逐帧回放、测深边界和界面切换。"""
from binascii import crc_hqx
from io import BytesIO
from struct import pack
from unittest import TestCase
from unittest.mock import Mock, patch
import tkinter as tk

from serial_assistant import SerialAssistant
from sonar_control import ControlParser, ControlFrame, REPLY, SET_MODE
from sonar_depth import AUTO_SETTINGS, SHALLOW, DEEP, BOTTOM_BANDS, BottomTracker, mode_settings
from sonar_echo import find_echoes
from sonar_stream import FrameStream
from sonar_v1 import HEADER, CRC, SYNC, FrameParser, demo_packet


OLD_RECORDING = 3  # 仅检查旧 1024 点数据的读取兼容性


def wire(mode, seq, *ranges, width=8):
    count, rate, tx = {SHALLOW:(512,500000,40), DEEP:(8192,50000,4), OLD_RECORDING:(1024,150000,12)}[mode]
    samples = [1400]*count
    for meters, peak in ranges:
        i = tx + round(meters*rate/750)
        samples[i:i+width] = [1400+peak]*width
    data = bytearray(HEADER.pack(SYNC,2,seq,count,rate,tx))
    for a,b in zip(samples[::2],samples[1::2]):
        data.extend((a | b << 12).to_bytes(3,'little'))
    return data+CRC.pack(crc_hqx(data[2:],65535))


class Modes(TestCase):
    def test_fragmented_and_mixed_replay(self):
        packets = [wire(SHALLOW,1),wire(DEEP,2),demo_packet(3),wire(SHALLOW,4),wire(OLD_RECORDING,5)]
        self.assertEqual(list(map(len,packets)),[785,12305,8209,785,1553])
        stream = FrameStream()
        data = b''.join(packets)
        frames = []
        for i in range(0,len(data),127):
            frames.extend(stream.feed(data[i:i+127]))
        self.assertEqual([len(f.samples) for f in frames],[512,8192,4096,512,1024])
        self.assertEqual(stream.gaps,0)
        raw = b''.join(f.raw for f in frames)
        self.assertEqual(FrameParser().feed(raw),frames)
        for source in (data,raw):
            replay = FrameStream()
            recording = BytesIO(source)
            for f in frames:
                self.assertEqual(replay.read_next(recording),f)
            self.assertIsNone(replay.read_next(recording))
        packets[1][22] ^= 1
        self.assertEqual([f.frame_id for f in FrameStream().feed(b''.join(packets))],[1,3,4,5])

    def measure(self, mode, *echoes, width=8):
        settings = mode_settings(mode,AUTO_SETTINGS)
        tracker = BottomTracker()
        results = []
        for seq in range(3):
            frame, = FrameStream().feed(wire(mode,seq,*echoes,width=width))
            scan = find_echoes(frame,settings,adaptive=True,skip_initial=True)
            results.append(tracker.update(frame,scan,settings).depth_m)
        return results

    def test_bounds_and_multipath(self):
        for mode, depth in [(SHALLOW,.16),(SHALLOW,.20),(SHALLOW,.25),(SHALLOW,.30),(SHALLOW,.43),(SHALLOW,.60),
                            (DEEP,.60),(DEEP,50),(DEEP,100)]:
            with self.subTest(mode=mode,depth=depth):
                self.assertAlmostEqual(self.measure(mode,(depth,300))[-1],depth,delta=.00751)
        self.assertAlmostEqual(self.measure(SHALLOW,(.30,700),(.60,1200))[-1],.30)
        self.assertAlmostEqual(self.measure(SHALLOW,(.20,800),(.40,500))[-1],.20,delta=.001)
        for mode, depth in [(SHALLOW,.04),(SHALLOW,.12),(SHALLOW,.15),(SHALLOW,.64),(DEEP,.43),(DEEP,101)]:
            self.assertIsNone(self.measure(mode,(depth,800))[-1])
        self.assertEqual(self.measure(DEEP,(75,80),width=1),[None,None,75.0])

    def test_dual_replay_and_fish(self):
        from sonar_waterfall import Waterfall
        history = Waterfall()
        settings = mode_settings(SHALLOW, AUTO_SETTINGS)
        def tagged(seq, version, *echoes):
            data = wire(SHALLOW, seq, *echoes)
            data[2] = version
            data[-2:] = CRC.pack(crc_hqx(data[2:-2], 65535))
            return data
        packets = []
        for i in range(3):
            packets.append(tagged(2*i+1, 3, (.50, 500)))
            packets.append(tagged(2*i+2, 4, *((.20, 1200),) if i < 2 else ()))
        packets.append(tagged(8, 4, (.20, 1200)))  # 第七帧丢失
        stream = FrameStream()
        frames = stream.feed(b''.join(packets))
        self.assertEqual(stream.gaps, 1)
        replay = FrameStream()
        recording = BytesIO(b''.join(f.raw for f in frames))
        for i, frame in enumerate(frames):
            self.assertEqual(frame, replay.read_next(recording))
            self.assertEqual(frame.carrier_hz, 100000 if packets[i][2] == 3 else 600000)
            envelope = []
            scan = find_echoes(frame, settings, adaptive=True, skip_initial=True, envelope=envelope)
            history.add(frame, settings, scan, envelope)
            if i < 6:
                self.assertAlmostEqual(history.result.depth_m, .50, delta=.001)
            else:
                self.assertIsNone(history.result.depth_m)
        self.assertAlmostEqual(history.fish[1][0].depth, .20, delta=.001)
        packets[0][2] = 4
        self.assertFalse(FrameStream().feed(packets[0]))

    def test_ui_modes(self):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        self.addCleanup(root.destroy)
        with patch('serial_assistant.serial_ports',return_value=[]):
            app = SerialAssistant(root)
        root.after_cancel(app.timer)
        app.port = Mock()
        app.port.write.side_effect = len
        app.refresh_buttons()
        root.update()
        self.assertEqual(len(app.mode_buttons),2)
        old, = app.stream.feed(wire(OLD_RECORDING,0,(.385,800)))
        app.accept_frame(old)
        for mode,tx,rx,band,d in [(SHALLOW,600000,400000,1,.43),(DEEP,600000,400000,1,80),
                                  (SHALLOW,600000,400000,1,.50)]:
            button = app.mode_buttons[(DEEP,SHALLOW).index(mode)]
            app.port.write.reset_mock()
            button.event_generate('<Enter>', x=5,y=5)
            button.event_generate('<ButtonPress-1>', x=5,y=5)
            # 按住按钮期间模拟连续收帧引起的界面刷新。
            for _ in range(3):
                app.accept_frame(app.frame)
                root.update()
            self.assertTrue(button.instate(['pressed']))
            button.event_generate('<ButtonRelease-1>', x=5,y=5)
            root.update()
            self.assertEqual(app.port.write.call_count,1)
            cmd, = ControlParser().feed(app.port.write.call_args.args[0])
            self.assertEqual((cmd.kind, cmd.payload),(SET_MODE,bytes([mode])))
            reply = ControlFrame(REPLY,cmd.sequence,pack('<BBIBI',SET_MODE,0,tx,band,rx))
            app.accept_control_reply(reply)
            f, = app.stream.feed(wire(mode,cmd.sequence+1,(d,800)))
            app.accept_frame(f)
            self.assertEqual(app.mode_flag.get(),mode)
            self.assertEqual(app.tx_frequency.get(),str(tx))
            self.assertAlmostEqual(app.result.depth_m,d,delta=.008)
            self.assertEqual(len(app.history.columns),1)
            self.assertEqual(app.history.limit,BOTTOM_BANDS[mode][1])
        app.port = None
