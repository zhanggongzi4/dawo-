"""水底候选选择和声学距离换算，不依赖串口或窗口。"""
from dataclasses import dataclass, replace
from math import floor, isfinite

from sonar_echo import EchoScan, EchoSettings, find_echoes
from sonar_v1 import Frame, NO_TX


CUSTOM, SHALLOW, DEEP = range(3)
BOTTOM_BANDS = {CUSTOM: (0.0, float('inf')), SHALLOW: (0., .60), DEEP: (.60, 100.)}


@dataclass(frozen=True)
class DepthSettings(EchoSettings):
    sound_speed: float = 1500.0
    delay_us: float = 0.0
    ambiguity_ratio: float = 0.8
    mode: int = CUSTOM
    mask_cm: float = 15.0

    def first_unmasked(self, frame):
        """按标定后的距离屏蔽闭区间 [0, mask_cm]，返回首个可用采样下标。"""
        if self.mask_cm == 0:
            return frame.tx
        boundary_us = self.delay_us + 20000*self.mask_cm/self.sound_speed
        offset = round(boundary_us*frame.rate/1e6, 9)
        return frame.tx + max(0, floor(offset)+1)

    def accepts(self, distance, rate):
        lo, hi = BOTTOM_BANDS[self.mode]
        # 实际深度可能位于两采样点之间，边界容许半个采样间隔。
        eps = self.sound_speed / (4*rate) + 1e-9
        return distance is not None and lo-eps <= distance <= hi+eps

    def __post_init__(self):
        super().__post_init__()
        if self.mode not in BOTTOM_BANDS:
            raise ValueError('未知测深模式')
        if not 0 <= self.mask_cm < 100*BOTTOM_BANDS[self.mode][1]:
            raise ValueError('近场屏蔽距离应为非负数并小于当前量程，填 0 可关闭')
        if not (self.sound_speed > 0 and 0 < self.ambiguity_ratio <= 1):
            raise ValueError('检查声速和候选强度比（0～1）')


@dataclass(frozen=True)
class DepthResult:
    status: str
    depth_m: float | None = None
    front: int | None = None
    confidence: str = ""


def echo_distance_m(frame: Frame, front: int, sound_speed: float, delay_us: float) -> float | None:
    if frame.tx == NO_TX:
        return None
    distance = (sound_speed / 2_000_000) * (frame.time_us(front) - delay_us)
    return distance if isfinite(distance) and distance > 0 else None


def select_bottom(frame: Frame, scan: EchoScan, settings: DepthSettings) -> DepthResult:
    if scan.issue:
        return DepthResult(scan.issue)
    candidates = [c for c in scan.candidates if settings.mode == CUSTOM or settings.accepts(
        echo_distance_m(frame, c.front, settings.sound_speed, settings.delay_us), frame.rate)]
    if not candidates:
        return DepthResult('未检出可信回波')
    strongest, *others = sorted(candidates, key=lambda item: item.peak, reverse=True)
    if others and others[0].peak >= strongest.peak * settings.ambiguity_ratio:
        return DepthResult('有多个强度接近的候选回波')
    front = strongest.front
    depth = echo_distance_m(frame, front, settings.sound_speed, settings.delay_us)
    if depth is None:
        return DepthResult('补偿后的往返时间或水深无效', front=front)
    return DepthResult('已检出水底候选（需标定）', depth, front)


def detect_depth(frame: Frame, settings: DepthSettings) -> DepthResult:
    return select_bottom(frame, find_echoes(frame, settings), settings)


NEAR_SETTINGS = DepthSettings(blanking_us=80, search_start_us=100, search_end_us=500,
                              threshold=80, baseline_us=200, min_echo_us=10)

# 中浅水桶单次回波测试，避开发射余振，保留较宽的背景估计窗口。
BUCKET_SETTINGS = DepthSettings(blanking_us=280, search_start_us=320, search_end_us=900,
                                threshold=180, baseline_us=400, min_echo_us=15)


AUTO_SETTINGS = DepthSettings(blanking_us=80, search_start_us=100, threshold=35, min_echo_us=10)


def mode_settings(mode, source):
    """保留标定参数。水底区间独立于浅层目标检测窗口。"""
    if mode == CUSTOM:
        return source
    shallow = mode == SHALLOW
    end = source.delay_us + 2e6*BOTTOM_BANDS[mode][1]/source.sound_speed
    # 右边界不含端点，加入半个采样间隔。
    return replace(source, mode=mode, blanking_us=80 if shallow else 180,
                   search_start_us=100 if shallow else 240, search_end_us=end+(1 if shallow else 10)+1e-6,
                   threshold=75 if shallow else 24, baseline_us=400 if shallow else 900,
                   min_echo_us=12 if shallow else 16, ambiguity_ratio=.85)


def frame_mode(frame):
    """以帧头确认模式，兼容 4096 点旧录波和调试档。"""
    return {(512, 500000): SHALLOW, (8192, 50000): DEEP}.get(
        (len(frame.samples), frame.rate), CUSTOM)


class BottomTracker:
    """按连续帧预测搜索位置，输出仅来自实测前沿。"""
    def __init__(self):
        self.key = self.last = self.depth = self.pending = None
        self.count = self.misses = 0
        self.slope = 0.0

    def miss(self, status):
        self.count = 0
        self.misses += 1
        if self.misses >= 3:
            self.depth = None
        self.slope = 0.0
        return DepthResult(status)

    def update(self, frame, scan, settings):
        key = frame.rate, settings
        gap = 1 if self.last is None else (frame.frame_id - self.last) % 2**32
        if frame.carrier_hz == 100000 and gap == 2:
            gap = 1  # 双频模式每两帧测底一次
        if self.key != key or gap == 0 or gap > 3:
            self.__init__()
            gap = 1
        self.key, self.last = key, frame.frame_id
        if gap != 1:
            if not scan.adaptive:
                self.count = 0
            self.slope = 0.0
        if scan.issue:
            return self.miss(scan.issue)
        # 多峰或噪声只降低可信度，不凭波包数量屏蔽整帧。
        noisy = settings.mode in (SHALLOW, DEEP) and scan.threshold > 2*settings.threshold
        if not scan.candidates:
            return self.miss('未检出可信回波')

        step = settings.sound_speed / (2 * frame.rate)
        items = []
        for c in scan.candidates:
            d = echo_distance_m(frame, c.front, settings.sound_speed, settings.delay_us)
            if settings.accepts(d, frame.rate):
                width_us = (c.end - c.front) * 1e6 / frame.rate
                score = c.peak * (1 + min(width_us, 100) / 250)
                if scan.adaptive and c.floor:
                    # 用局部门限归一化，限制宽尾对积分项的贡献。
                    relative = min(1.0, c.energy / (100*c.peak**2))
                    score *= (1 + .25*relative) / (c.floor/settings.threshold)**.5
                items.append((d, c, score))
        if not items:
            return self.miss('模式范围内无可信水底' if settings.mode else '补偿后的往返时间或水深无效')

        ranked = sorted(items, key=lambda x: x[2], reverse=True)
        target = ranked[0]
        strongest = target[2]
        ambiguous = len(items)>1 and ranked[1][2] >= strongest * settings.ambiguity_ratio
        # 只在较强波包里检查相邻三次回波，避免任意组合噪声。
        peaks = sorted(ranked[:10], key=lambda x: x[0])
        multiple = False
        for a, b, c in zip(peaks, peaks[1:], peaks[2:]):
            d = a[0]
            if (a[2] >= .5 * strongest and min(b[2], c[2]) >= .25 * a[2]
                    and abs(b[0]-2*d) <= max(3*step, .18*d)
                    and abs(c[0]-3*d) <= max(4*step, .23*d)):
                target = a
                multiple = True
                break

        # 30 cm 桶底的二次回波可能正好落在 60 cm 上限。
        if settings.mode == SHALLOW and len(peaks) >= 2:
            a = peaks[0]
            if (a[2] >= .4*strongest and any(abs(x[0]-2*a[0]) <= max(.01, 2*step)
                    and x[2] >= .4*strongest for x in peaks[1:])):
                target, multiple = a, True

        matched = False
        if self.depth is not None:
            predicted = self.depth + self.slope * gap
            drift = .08*self.depth if settings.mode != DEEP else min(1.5, .05*self.depth)
            gate = max(.025, 3*step, drift, 2*abs(self.slope)) * gap**0.5
            nearby = [x for x in items if abs(x[0]-predicted) <= gate and x[2] >= .15*strongest]
            if nearby and not (ambiguous and gap != 1 and not scan.adaptive):
                target = max(nearby, key=lambda x: x[2]/strongest - abs(x[0]-predicted)/gate)
                matched = True
        d, candidate, _ = target
        if not matched:
            if ambiguous and not multiple and settings.mode == CUSTOM:
                return self.miss('有多个强度接近的候选回波')
            # 深水窄包可能仅一个采样点，先用重复观测排除孤立尖峰。
            narrow = settings.mode == DEEP and candidate.end-candidate.front == 1
            if self.depth is not None or multiple or narrow or ambiguous or noisy:
                if not self.count or abs(d-self.pending) > max(.02, 3*step, .08*d):
                    self.count = 0
                self.pending = d
                self.count += 1
                if self.count < 3:
                    if gap != 1 and not scan.adaptive:
                        self.depth = None
                    reason = '疑似多次反射' if multiple else ('窄波包' if narrow else '水底突变')
                    if not multiple and (ambiguous or noisy):
                        reason = '多峰或噪声'
                    return DepthResult(reason + f'，确认中 {self.count}/3')
        slope = .5*self.slope + .5*(d-self.depth)/gap if matched else 0.0
        bound = max(.01, .05*d)
        self.slope = min(bound, max(-bound, slope))
        self.depth = d
        self.misses = self.count = 0
        # 证据等级只表达当前判据支持程度，不代表统计概率。
        strong = candidate.peak >= 3*(candidate.floor or settings.threshold)
        confidence = '高' if (matched or multiple) and strong else ('中' if strong or matched else '低')
        if noisy:
            return DepthResult('噪声较高，测底参考', d, candidate.front, '低')
        return DepthResult('水底跟踪' if matched else '水底候选', d, candidate.front, confidence)
