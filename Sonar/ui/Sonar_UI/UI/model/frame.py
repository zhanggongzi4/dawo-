"""统一的采样帧，保留原始帧字节用于录制。"""
from dataclasses import dataclass

NO_TX = 0xFFFF
ADC_MAX = 4095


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
