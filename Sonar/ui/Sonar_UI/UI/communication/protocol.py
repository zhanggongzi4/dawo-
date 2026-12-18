"""V1～V9 数据帧和控制应答的混合流解析。"""
from binascii import crc_hqx
from collections import deque
from struct import Struct

from model.frame import NO_TX, Frame
from communication.control import CRC as CONTROL_CRC, HEADER as CONTROL_HEADER, MAX_PAYLOAD, SYNC as CONTROL_SYNC, ControlParser

SYNC = b'\xaa\x55'
COUNT = 4096
HEADER = Struct('<2sBIHIH')
SAMPLE_FORMATS = {n: Struct(f'<{n}H') for n in (512, 1024, COUNT, 8192)}
SAMPLES = SAMPLE_FORMATS[COUNT]
CRC = Struct('<H')
FRAME_SIZE = HEADER.size + SAMPLES.size + CRC.size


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


PACKED_SIZE = HEADER.size + COUNT * 3 // 2 + CRC.size


def frame_size(version, count):
    """含同步字、温度扩展和 CRC 的完整字节数。"""
    payload = 2*count if version == 1 else 3*count//2
    return HEADER.size + payload + (2 if version >= 5 else 0) + CRC.size


def unpack_samples(payload):
    samples = []
    for i in range(0, len(payload), 3):
        mid = payload[i+1]
        samples.append(payload[i] | ((mid & 15) << 8))
        samples.append((mid >> 4) | (payload[i+2] << 4))
    return tuple(samples)


class FrameStream:
    def __init__(self):
        self.replay_frames = deque()
        self.parser = FrameParser()
        self.control_parser = ControlParser()
        self.control_frames = []
        self.buffer = bytearray()
        self.total = self.valid = self.gaps = 0
        self.last_id = None

    def feed(self, data: bytes) -> list[Frame]:
        self.total += len(data)
        self.buffer.extend(data)
        frames = []
        while self.buffer:
            data_start = self.buffer.find(SYNC)
            control_start = self.buffer.find(CONTROL_SYNC)
            starts = [start for start in (data_start, control_start) if start >= 0]
            if not starts:
                keep = int(self.buffer[-1:] in (SYNC[:1], CONTROL_SYNC[:1]))
                skipped = len(self.buffer) - keep
                self.parser.skipped += skipped
                if keep:
                    del self.buffer[:-1]
                else:
                    self.buffer.clear()
                break
            start = min(starts)
            if start:
                self.parser.skipped += start
                del self.buffer[:start]
            if self.buffer.startswith(CONTROL_SYNC):
                if len(self.buffer) < CONTROL_HEADER.size:
                    break
                _, version, _kind, _sequence, length = CONTROL_HEADER.unpack_from(self.buffer)
                if version != 1 or length > MAX_PAYLOAD:
                    self.control_parser.bad_header += 1
                    del self.buffer[0]
                    continue
                size = CONTROL_HEADER.size + length + 2
                if len(self.buffer) < size:
                    break
                control_end = size - CONTROL_CRC.size
                wire_crc, = CONTROL_CRC.unpack_from(self.buffer, control_end)
                if crc_hqx(self.buffer[2:control_end], 0xFFFF) != wire_crc:
                    self.control_parser.bad_crc += 1
                    del self.buffer[0]
                    continue
                self.control_frames.extend(self.control_parser.feed(self.buffer[:size]))
                del self.buffer[:size]
                continue
            if len(self.buffer) < HEADER.size:
                break
            _, version, frame_id, count, rate, tx = HEADER.unpack_from(self.buffer)
            if version in (3, 4) and (count != 512 or rate != 500000 or tx == NO_TX):
                self.parser.bad_header += 1
                del self.buffer[0]
                continue
            if version not in (1, 2, 3, 4, 5, 6, 7, 8, 9) or count not in SAMPLE_FORMATS or rate == 0 or (tx != NO_TX and tx >= count):
                self.parser.bad_header += 1
                del self.buffer[0]
                continue
            size = frame_size(version, count)
            if len(self.buffer) < size:
                break
            frame_end = size - CRC.size
            wire_crc, = CRC.unpack_from(self.buffer, frame_end)
            if crc_hqx(self.buffer[2:frame_end], 0xFFFF) != wire_crc:
                # A false/truncated sync may overlap the next valid frame.
                self.parser.bad_crc += 1
                del self.buffer[0]
                continue
            if version != 1:
                # 先校验线上帧，再无损还原为 V1，保留原有 .bin 回放兼容性。
                offset = HEADER.size
                ntc = None
                if version >= 5:
                    ntc = int.from_bytes(self.buffer[offset:offset+2], 'little')
                    offset += 2
                samples = unpack_samples(self.buffer[offset:frame_end])
                carrier = {3: 100000, 4: 600000, 6: 100000, 7: 600000}.get(version, 0)
                # 双频录波原样保存，丢帧、截取、回放均不依赖帧号奇偶。
                raw = bytes(self.buffer[:size]) if carrier or version >= 5 else pack_frame(frame_id, rate, tx, samples)
                frames.append(Frame(frame_id, rate, tx, samples, raw, carrier, ntc))
            else:
                frames.extend(self.parser.feed(self.buffer[:size]))
            del self.buffer[:size]
        for frame in frames:
            if self.last_id is not None:
                advance = (frame.frame_id - self.last_id) & 0xFFFFFFFF
                if 1 < advance < 0x80000000:
                    self.gaps += advance - 1
            self.last_id = frame.frame_id
        self.valid += len(frames)
        return frames

    def bytes_needed(self):
        """按当前接收缓冲区估算读完一帧还需的字节数。"""
        need = HEADER.size
        if len(self.buffer) >= HEADER.size and self.buffer.startswith(SYNC):
            _, version, _, count, _, _ = HEADER.unpack_from(self.buffer)
            if count in SAMPLE_FORMATS:
                need = frame_size(version, count)
        return max(1, need - len(self.buffer))

    def read_next(self, recording) -> Frame | None:
        """保留逐帧读取接口，多读出的完整帧留到下次。"""
        while not self.replay_frames:
            data = recording.read(self.bytes_needed())
            if not data:
                return None
            self.replay_frames.extend(self.feed(data))
        return self.replay_frames.popleft()
