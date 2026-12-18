from test_modes import wire, SHALLOW, DEEP
from unittest import TestCase
from unittest.mock import Mock, patch
from binascii import crc_hqx
from struct import pack
import tkinter as tk
from serial_assistant import SerialAssistant
from sonar_control import ControlParser, ControlFrame, REPLY, SET_TRIGGER
from sonar_v1 import HEADER, CRC
from sonar_stream import FrameStream


def packet(version, seq, mode=SHALLOW):
    raw = wire(mode,seq)[:-2]
    raw[2] = version
    raw[HEADER.size:HEADER.size] = pack('<H',2048)
    return raw + CRC.pack(crc_hqx(raw[2:],65535))


class TriggerTests(TestCase):
    def test_fragmented_frequency_frames(self):
        for mode in (SHALLOW, DEEP):
            s = FrameStream()
            for v,carrier in [(6,100000),(7,600000),(8,0),(9,0)]:
                raw = packet(v,v,mode)
                self.assertFalse(s.feed(raw[:17]))
                f, = s.feed(raw[17:])
                self.assertEqual((f.raw,f.ntc_adc,f.carrier_hz),(raw,2048,carrier))

    def test_modes_and_rejection(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('serial_assistant.serial_ports',return_value=[]):
            app=SerialAssistant(root)
        root.after_cancel(app.timer)
        app.port=Mock()
        app.port.write.side_effect=len
        app.refresh_buttons()
        for choice,versions in [(1,[6,7,6,7]),(2,[8]),(3,[9]),(1,[])]:
            app.trigger_choice.current(choice-1)
            app.trigger_button.invoke()
            cmd,=ControlParser().feed(app.port.write.call_args.args[0])
            self.assertEqual((cmd.kind,cmd.payload),(SET_TRIGGER,bytes([choice])))
            low=choice!=3
            reply=pack('<BBIBI',SET_TRIGGER,0 if versions else 5,100000 if low else 600000,
                       0 if low else 1,97490 if low else 400000)
            app.accept_control_reply(ControlFrame(REPLY,cmd.sequence,reply))
            for i,v in enumerate(versions):
                f,=app.stream.feed(packet(v,i))
                app.accept_frame(f)
                self.assertIn('100 kHz' if v in (6,8) else '600 kHz',app.trigger_status.get())
                self.assertIn('双频交替' if choice==1 else '单频',app.trigger_status.get())
        self.assertIn('升级',app.status.get())
        self.assertIn('600 kHz 单频',app.trigger_status.get())
