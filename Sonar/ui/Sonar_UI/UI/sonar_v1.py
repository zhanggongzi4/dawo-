"""sonar_ui V1 帧模型、线协议和模拟帧。"""
from binascii import crc_hqx
from dataclasses import dataclass
from struct import Struct

SYNC = b'\xaa\x55'
COUNT = 4096
NO_TX = 0xFFFF
ADC_MAX = 4095
HEADER = Struct('<2sBIHIH')
SAMPLE_FORMATS = {n: Struct(f'<{n}H') for n in (512, 1024, COUNT, 8192)}
SAMPLES = SAMPLE_FORMATS[COUNT]
CRC = Struct('<H')
FRAME_SIZE = HEADER.size + SAMPLES.size + CRC.size


@dataclass(frozen=True)
class Frame:
    frame_id: int
    rate: int
    tx: int
    samples: tuple[int, ...]
    raw: bytes
    carrier_hz: int = 0  # 旧录波无频率标签
    ntc_adc: int | None = None

    def time_us(self, index):
        return (index - (0 if self.tx == NO_TX else self.tx)) * 1_000_000 / self.rate


def pack_frame(frame_id, rate, tx, samples):
    count = len(samples)
    body = HEADER.pack(SYNC, 1, frame_id, count, rate, tx) + SAMPLE_FORMATS[count].pack(*samples)
    return body + CRC.pack(crc_hqx(body[2:], 0xFFFF))


class FrameParser:
    def __init__(self):
        self.buffer = bytearray()
        self.bad_crc = self.bad_header = self.skipped = 0

    def feed(self, data):
        self.buffer.extend(data)
        frames = []
        pos = 0
        while True:
            start = self.buffer.find(SYNC, pos)
            if start < 0:
                end = max(pos, len(self.buffer) - int(self.buffer.endswith(b'\xaa')))
                self.skipped += end - pos
                pos = end
                break
            self.skipped += start - pos
            pos = start
            if len(self.buffer) - pos < HEADER.size:
                break
            _, version, frame_id, count, rate, tx = HEADER.unpack_from(self.buffer, pos)
            if version != 1 or count not in SAMPLE_FORMATS or rate == 0 or (tx != NO_TX and tx >= count):
                self.bad_header += 1
                pos += 1
                continue
            size = HEADER.size + SAMPLE_FORMATS[count].size + CRC.size
            if len(self.buffer) - pos < size:
                break
            end = pos + size
            wire_crc, = CRC.unpack_from(self.buffer, end - CRC.size)
            if crc_hqx(self.buffer[pos + 2:end - CRC.size], 0xFFFF) != wire_crc:
                self.bad_crc += 1
                pos += 1
                continue
            raw = bytes(self.buffer[pos:end])
            frames.append(Frame(frame_id, rate, tx, SAMPLE_FORMATS[count].unpack_from(raw, HEADER.size), raw))
            pos = end
        del self.buffer[:pos]
        return frames


def demo_packet(frame_id=1, rate=600_000, tx=120):
    samples = [500 - i // 15 + i % 5 for i in range(COUNT)]
    if tx != NO_TX:
        front = tx + round(rate / 600)
        samples[tx:tx + 18] = [1500] * 18
        for i in range(front, min(COUNT, front + 24)):
            samples[i] += 650 - 19 * (i - front)
    return pack_frame(frame_id, rate, tx, samples)


def waterfall_demo(count):
    """生成可回放的模拟地形和短时浅层回波，不访问串口。"""
    from math import sin
    base = [500 - i // 15 + i % 5 for i in range(COUNT)]
    for k in range(count):
        samples = base.copy()
        samples[120:138] = [1500] * 18
        bottom = 2700 + round(230*sin(k/18) + 65*sin(k/7))
        for j in range(90):
            samples[bottom+j] += round((900+90*sin(k/4)) * (1-j/90)**2)
        # 三条模拟轨迹分别演示弱、中、强回波，首次距离为 0.23、0.26、1.60 m。
        for center, offset, peak in ((38, 184, 165), (93, 208, 400), (count-3, 1280, 640)):
            if abs(k-center) <= 1:
                front = 120 + offset - 35 + 35*(k-center)**2
                for j in range(20):
                    samples[front+j] += peak * (30-j) // 30
        yield pack_frame(k+1, 600_000, 120, samples)
