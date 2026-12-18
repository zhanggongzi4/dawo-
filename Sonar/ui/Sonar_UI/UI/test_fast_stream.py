"""V2 无损打包、分段输入、录波和实时输入测试。"""
from binascii import crc_hqx
from io import BytesIO
from time import monotonic, sleep
import unittest

from sonar_stream import FrameStream, PACKED_SIZE, SerialReader
from sonar_v1 import COUNT, HEADER, SYNC, CRC, pack_frame


def packed(seq, samples):
    body = bytearray(HEADER.pack(SYNC, 2, seq, COUNT, 600000, 53))
    for a,b in zip(samples[::2], samples[1::2]):
        body.extend((a | b << 12).to_bytes(3, 'little'))
    return body + CRC.pack(crc_hqx(body[2:], 65535))


class FastStreamTest(unittest.TestCase):
    def test_roundtrip(self):
        for samples in (tuple(range(COUNT)), tuple(reversed(range(COUNT)))):
            wire = packed(1, samples)
            self.assertEqual(len(wire), 6161)
            stream = FrameStream()
            for i in range(0, PACKED_SIZE, 255):
                frames = stream.feed(wire[i:i+255])
            frame, = frames
            self.assertEqual(frame.samples, samples)
            self.assertEqual(frame.raw, pack_frame(1, 600000, 53, samples))

    def test_recovery(self):
        data = (0,4095) * 2048
        bad = packed(2,data)
        bad[50] ^= 1
        stream = FrameStream()
        v1 = pack_frame(1,600000,53,data)
        frames = stream.feed(v1 + bad + packed(3,data))
        self.assertEqual([x.frame_id for x in frames], [1,3])
        self.assertEqual((stream.gaps,stream.parser.bad_crc), (1,1))
        recording = BytesIO(packed(4,data)+v1)
        self.assertEqual(stream.read_next(recording).frame_id,4)
        self.assertEqual(stream.read_next(recording).frame_id,1)

    def test_reader(self):
        class Port(BytesIO):
            @property
            def in_waiting(self):
                return min(255, len(self.getbuffer())-self.tell())
        stream = FrameStream()
        reader = SerialReader(Port(b"".join(packed(i,range(COUNT)) for i in range(6))))
        try:
            end = monotonic()+2
            while stream.valid < 6 and monotonic()<end:
                reader.drain(stream)
                sleep(.003)
            self.assertEqual((stream.valid,stream.gaps), (6,0))
        finally:
            reader.close()
        self.assertFalse(reader.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
