"""sonar_ui2 控制帧编码、解析。"""
from dataclasses import dataclass
from struct import Struct

from binascii import crc_hqx

SYNC = b'\xa5\x5a'
VERSION = 1
SET_TX = 0x01
SET_RX = 0x02
GET_CONFIG = 0x03
SET_RATE = 0x04
SET_PROFILE = 0x05
SET_MODE = 0x06
SET_TRIGGER = 0x07


def set_trigger(sequence, choice):
    if choice not in (1, 2, 3):
        raise ValueError('无效触发模式')
    return encode(SET_TRIGGER, sequence, bytes([choice]))


HPF_BANDS = (50000, 100000, 200000, 400000)
REPLY = 0x81
HEADER = Struct('<2sBBHH')
CRC = Struct('<H')
MAX_PAYLOAD = 16


@dataclass(frozen=True)
class ControlFrame:
    kind: int
    sequence: int
    payload: bytes


def encode(kind, sequence, payload=b''):
    if not 0 <= kind <= 255 or not 0 <= sequence <= 0xFFFF or len(payload) > MAX_PAYLOAD:
        raise ValueError('控制帧字段超出范围')
    header = HEADER.pack(SYNC, VERSION, kind, sequence, len(payload))
    body = header[2:] + payload
    return header + payload + CRC.pack(crc_hqx(body, 0xFFFF))


class ControlParser:
    def __init__(self):
        self.buffer = bytearray()
        self.bad_crc = self.bad_header = self.skipped = 0

    def feed(self, data):
        self.buffer.extend(data)
        frames = []
        while True:
            start = self.buffer.find(SYNC)
            if start < 0:
                keep = int(self.buffer.endswith(SYNC[:1]))
                self.skipped += len(self.buffer) - keep
                if keep:
                    self.buffer[:] = self.buffer[-1:]
                else:
                    self.buffer.clear()
                break
            if start:
                self.skipped += start
                del self.buffer[:start]
            if len(self.buffer) < HEADER.size:
                break
            _, version, kind, sequence, length = HEADER.unpack_from(self.buffer)
            if version != VERSION or length > MAX_PAYLOAD:
                self.bad_header += 1
                del self.buffer[0]
                continue
            size = HEADER.size + length + CRC.size
            if len(self.buffer) < size:
                break
            expected, = CRC.unpack_from(self.buffer, size - CRC.size)
            if crc_hqx(self.buffer[2:size - CRC.size], 0xFFFF) != expected:
                self.bad_crc += 1
                del self.buffer[0]
                continue
            frames.append(ControlFrame(kind, sequence, bytes(self.buffer[HEADER.size:size - CRC.size])))
            del self.buffer[:size]
        return frames


def set_tx(sequence, frequency_hz):
    return encode(SET_TX, sequence, Struct('<I').pack(frequency_hz))


def set_rx(sequence, mode, frequency_hz):
    return encode(SET_RX, sequence, Struct('<BI').pack(mode, frequency_hz))


def get_config(sequence):
    return encode(GET_CONFIG, sequence)


def set_rate(sequence, hz):
    if not 10000 <= hz <= 600000:
        raise ValueError('采样率应为 10000～600000 Hz')
    return encode(SET_RATE, sequence, Struct('<I').pack(hz))


def decode_reply(frame):
    if frame.kind != REPLY or len(frame.payload) != 11:
        raise ValueError('无效的 sonar_ui2 配置应答')
    request, status, tx_hz, mode, rx_hz = Struct('<BBIBI').unpack(frame.payload)
    return request, status, tx_hz, mode, rx_hz

def set_profile(sequence, tx_hz, mode, rx_hz):
    if not 40000 <= tx_hz <= 1000000:
        raise ValueError('激发频率范围为 40000–1000000 Hz')
    if mode == 0:
        if not 27480 <= rx_hz <= 731090:
            raise ValueError('带通中心请求范围为 27480–731090 Hz')
    elif mode != 1 or rx_hz not in HPF_BANDS:
        raise ValueError('请选择有效的高通档位')
    return encode(SET_PROFILE, sequence, Struct('<IBI').pack(tx_hz, mode, rx_hz))

def set_mode(sequence, mode):
    if mode not in (1, 2):
        raise ValueError('请选择浅水或深水')
    return encode(SET_MODE, sequence, bytes([mode]))
