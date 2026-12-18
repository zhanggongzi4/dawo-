"""兼容旧帧协议和模拟数据导入。"""
from model.frame import Frame, NO_TX, ADC_MAX
from communication.protocol import (SYNC, COUNT, HEADER, SAMPLE_FORMATS, SAMPLES,
                                    CRC, FRAME_SIZE, pack_frame, FrameParser)
from storage.replay import demo_packet, waterfall_demo
