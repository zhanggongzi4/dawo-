"""单次采样的检测结果。"""
from dataclasses import dataclass
from typing import TYPE_CHECKING

from model.fish_target import FishMark

if TYPE_CHECKING:
    from algorithm.depth import DepthSettings


@dataclass(frozen=True)
class EchoCandidate:
    front: int
    end: int  # 首个未过门限的样点；区间为 [front, end)。
    peak: float  # 扣除慢基线后的峰值，单位 ADC。
    floor: float = 0.0
    energy: float = 0.0  # 包络平方积分，ADC²·µs，仅供相对比较。


@dataclass(frozen=True)
class EchoScan:
    candidates: tuple[EchoCandidate, ...] = ()  # 按前沿时间排序。
    issue: str | None = None
    threshold: float = 0.0  # 本帧检测门限，单位 ADC。
    adaptive: bool = False
    start_us: float = 0.0
    masked_count: int = 0  # 仅保留杂波密度统计，不输出这些目标


@dataclass(frozen=True)
class DepthResult:
    status: str
    depth_m: float | None = None
    front: int | None = None
    confidence: str = ""


@dataclass(frozen=True)
class SonarResult:
    """marks 为本次确认的目标，绘图时可回标到首次检测列。"""
    frame_id: int
    settings: 'DepthSettings'
    scan: EchoScan
    depth: DepthResult
    temperature_c: float | None
    marks: tuple[FishMark, ...]
    summary: str
