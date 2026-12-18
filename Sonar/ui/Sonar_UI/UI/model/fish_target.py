"""鱼标、跟踪候选与实验测量值。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class FishMark:
    depth: float
    ratio: float   # 轨迹峰值中位数 / 固定参考值，未标定鱼长
    cluster: bool = False
    span_mm: float = 0.0  # 回波轴向跨度，包含发射脉宽

    @property
    def grade(self):
        if self.cluster:
            return None
        return 2 if self.ratio >= 8 else 1 if self.ratio >= 4 else 0

    @property
    def label(self):
        tenths = round(self.depth * 10, 9)
        shown = int(tenths + .5)
        arrow = '↑' if tenths > shown else '↓' if tenths < shown else ''
        return f'{shown/10:.1f}{arrow}'


@dataclass(frozen=True)
class Target:
    depth: float
    peak: float
    width: int
    cluster: bool
    clearance: float = 0.0
    span_mm: float = 0.0


@dataclass(frozen=True)
class EchoSize:
    depth_cm: float
    peak_adc: float
    width_cm: float
    energy: float
    bottom_adc: float
