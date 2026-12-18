"""串口与录波文件共享的输入流和统计，供界面或命令行复用。"""
from pathlib import Path
from collections import deque
from queue import Queue, Empty, Full
from threading import Thread, Event
from binascii import crc_hqx

from serial import Serial
from serial.tools.list_ports import comports

from sonar_control import CRC as CONTROL_CRC, HEADER as CONTROL_HEADER, MAX_PAYLOAD, SYNC as CONTROL_SYNC, ControlParser
from sonar_v1 import COUNT, CRC, SAMPLE_FORMATS, HEADER, NO_TX, SYNC, Frame, FrameParser, pack_frame


PACKED_SIZE = HEADER.size + COUNT * 3 // 2 + CRC.size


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
            size = HEADER.size + (2*count if version == 1 else 3*count//2) + (2 if version >= 5 else 0) + CRC.size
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

    def read_next(self, recording) -> Frame | None:
        while not self.replay_frames:
            # 先读取帧头，再按实际长度补齐。重同步时多读到的完整帧保留到下次。
            need = HEADER.size
            if len(self.buffer) >= HEADER.size and self.buffer.startswith(SYNC):
                _, version, _, count, _, _ = HEADER.unpack_from(self.buffer)
                if count in SAMPLE_FORMATS:
                    need += (2*count if version == 1 else 3*count//2) + (2 if version >= 5 else 0) + CRC.size
            data = recording.read(max(1, need-len(self.buffer)))
            if not data:
                return None
            self.replay_frames.extend(self.feed(data))
        return self.replay_frames.popleft()


def serial_ports():
    return [port.device for port in sorted(comports())]


def open_serial(name, baud=115200):
    port = Serial(name, baud, timeout=0)
    if hasattr(port, 'set_buffer_size'):
        try:
            port.set_buffer_size(rx_size=65536)
        except (OSError, NotImplementedError):
            pass
    return port


def read_serial(port, stream: FrameStream) -> list[Frame]:
    return stream.feed(port.read(min(65536, port.in_waiting)))


def save_frame(path, frame: Frame):
    Path(path).write_bytes(frame.raw)


def append_frame(recording, frame: Frame):
    recording.write(frame.raw)
    recording.flush()


class SerialReader:
    """后台仅收字节，Tk 主线程保持分包、录制和显示顺序。"""
    def __init__(self, port):
        self.port = port
        self.stop = Event()
        self.pending = Queue(maxsize=256)
        self.error = None
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while not self.stop.is_set():
                size = min(65536, self.port.in_waiting)
                if not size:
                    self.stop.wait(.003)
                    continue
                data = self.port.read(size)
                if data:
                    self.pending.put_nowait(data)
        except Full:
            self.error = OSError('接收队列已满，请检查界面或磁盘阻塞')
        except OSError as error:
            self.error = error

    def drain(self, stream):
        data = bytearray()
        while len(data) < 65536:
            try:
                data.extend(self.pending.get_nowait())
            except Empty:
                break
        if not data and self.error:
            raise self.error
        return stream.feed(data) if data else []

    def close(self):
        self.stop.set()
        self.thread.join()
