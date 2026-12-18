"""兼容旧串口、解帧和录制接口。"""
from communication.protocol import (FrameStream, PACKED_SIZE, unpack_samples, HEADER,
                                    CRC, SYNC, COUNT, NO_TX, SAMPLE_FORMATS, Frame,
                                    FrameParser, pack_frame)
from communication.transport import SerialReader, serial_ports, open_serial, read_serial
from storage.recorder import save_frame, append_frame
