"""不访问串口的换能器配置及自适应包络测试。"""
from dataclasses import replace
from struct import pack
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from serial_assistant import SerialAssistant
from sonar_control import ControlParser, ControlFrame, REPLY, SET_PROFILE, set_profile
from sonar_depth import AUTO_SETTINGS, BottomTracker
from sonar_echo import find_echoes
from sonar_v1 import COUNT, Frame


class Profiles(unittest.TestCase):
    def test_select_and_apply(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('serial_assistant.serial_ports',return_value=[]):
            app = SerialAssistant(root)
        app.port = Mock()
        app.port.write.side_effect = len
        app.refresh_buttons()
        for tx,mode,rx,nominal in [(100000,0,100000,97490),(100000,1,50000,50000),
                                   (600000,1,400000,400000),(600000,0,600000,587450)]:
            app.tx_frequency.set(str(tx))
            app.select_probe()
            self.assertEqual(app.rx_mode.current(), int(tx == 600000))
            app.rx_mode.current(mode)
            app.select_filter()
            app.settings = replace(AUTO_SETTINGS,delay_us=30)
            app.apply_device_config()
            msg, = ControlParser().feed(app.port.write.call_args.args[0])
            self.assertEqual(msg.kind, SET_PROFILE)
            self.assertEqual(msg.payload, pack('<IBI', tx, mode, rx))
            reply = ControlFrame(REPLY,msg.sequence,pack('<BBIBI',SET_PROFILE,0,tx,mode,nominal))
            app.accept_control_reply(reply)
            self.assertEqual(app.settings.delay_us, 0)
            self.assertEqual(app.rx_frequency.get(),str(nominal//1000 if mode else nominal))
            self.assertIsNone(app.history.last_id)
        app.read_device_config()
        self.assertTrue(app.control_pending)
        app.port = None
        root.after_cancel(app.timer)

    def test_discrete_hpf(self):
        for hz in (50000,100000,200000,400000):
            set_profile(3,600000,1,hz)
        with self.assertRaises(ValueError):
            set_profile(3,600000,1,600000)

    def test_ringdown(self):
        for length in (68, 140, 212):
            samples = [1300]*COUNT
            samples[53:53+length] = [2700]*length
            samples[397:420] = [2000]*23
            frame = Frame(1,600000,53,tuple(samples),b'')
            scan = find_echoes(frame,AUTO_SETTINGS,adaptive=True,skip_initial=True)
            self.assertAlmostEqual(scan.start_us,max(121,length)/0.6)
            unmasked = find_echoes(frame, replace(AUTO_SETTINGS,mask_cm=0), adaptive=True,skip_initial=True)
            self.assertAlmostEqual(unmasked.start_us,length/0.6)
            self.assertAlmostEqual(BottomTracker().update(frame,scan,AUTO_SETTINGS).depth_m,.43)

    def test_local_noise(self):
        samples = [1300]*COUNT
        for i in range(101,730):
            samples[i] += 25*(-1)**i
        for pos in (350,1100):
            samples[pos:pos+22] = [1400]*22
        frame = Frame(1,600000,53,tuple(samples),b'')
        scan = find_echoes(frame,AUTO_SETTINGS,adaptive=True,skip_initial=True)
        self.assertEqual([x.front for x in scan.candidates],[1100])
        self.assertGreater(scan.candidates[0].energy,0)
