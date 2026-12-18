"""从同一份原始 ADC 提取候选波包；不判断水底或鱼。"""
from dataclasses import dataclass
from statistics import median
from math import ceil, isfinite

from sonar_v1 import ADC_MAX, NO_TX, Frame


@dataclass(frozen=True)
class EchoSettings:
    blanking_us: float = 150.0
    search_start_us: float = 0.0
    search_end_us: float = 409600.0  # 4096点、最低10 kS/s；实际搜索仍受帧尾限制。
    threshold: float = 35.0
    min_echo_us: float = 12.0
    baseline_us: float = 350.0

    def first_unmasked(self, frame):
        # 通用包络检测没有距离标定，由测深设置提供实际屏蔽边界。
        return frame.tx

    def __post_init__(self):
        if not all(isfinite(value) for value in vars(self).values()):
            raise ValueError('参数必须是有限数值')
        if not (self.blanking_us >= 0 and 0 <= self.search_start_us < self.search_end_us
                and self.search_end_us > self.blanking_us and 0 < self.threshold < ADC_MAX
                and self.min_echo_us > 0 and self.baseline_us > 0):
            raise ValueError('检查搜索范围、振铃屏蔽、门限和波包时间参数')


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


def low_band_rise(data, start):
    """浅水 100 kHz：以最近一个发射脉冲内的局部低点跟踪衰减背景。"""
    from collections import deque
    lows = deque()
    rise = []
    for i in range(start,len(data)):
        block = data[max(start,i-3):i+4]
        value = sum(block)/len(block)
        while lows and i-lows[0][0] > 40:
            lows.popleft()
        while lows and lows[-1][1] >= value:
            lows.pop()
        lows.append((i,value))
        rise.append(value-lows[0][1])
    return rise


def find_echoes(frame: Frame, settings: EchoSettings, *, envelope=None, skip_initial=False, adaptive=False) -> EchoScan:
    """可选输出扣除基线的整帧包络，屏蔽区填零，原始数据保持不变。"""
    if envelope is not None:
        envelope.clear()
    if frame.tx == NO_TX:
        return EchoScan(issue='未发射')
    data = frame.samples
    n = len(data)
    if any(adc > ADC_MAX for adc in data):
        return EchoScan(issue='ADC 样本超出 12 位范围')
    samples_per_us = frame.rate / 1_000_000

    def points(us):
        return ceil(min(n + 1, us * samples_per_us))

    start = frame.tx + points(settings.blanking_us)
    mask_end = settings.first_unmasked(frame)
    first = frame.tx + points(max(settings.blanking_us, settings.search_start_us))
    last = min(n, frame.tx + points(settings.search_end_us))
    if mask_end >= last:
        return EchoScan(issue='近场屏蔽覆盖搜索范围，请调小屏蔽距离')
    if first >= last:
        return EchoScan(issue='本帧没有可用搜索区间')

    if adaptive and frame.tx >= 6:
        # 从发射前背景估算恢复区。只追踪与发射相连的强信号，禁止跳过安静区去找新峰。
        pre = data[max(0, frame.tx-64):frame.tx]
        base = median(pre)
        limit = base + max(settings.threshold, 7*median(abs(x-base) for x in pre))
        quiet = max(2, points(8))
        stop = min(last, frame.tx + points(450))
        if start < stop and data[start] > limit:
            run = 0
            for j in range(start, stop):
                run = run+1 if data[j] <= limit else 0
                if run >= quiet:
                    start = j-run+1
                    break
            else:
                start = stop
            first = max(first, start)
            if first >= last:
                return EchoScan(issue='余振占满搜索窗口')

    width = max(8, points(settings.baseline_us))
    low = (frame.raw[2:3] in (b'\x06', b'\x08') and frame.rate == 500000 and n == 512)
    if low:
        residuals = low_band_rise(data, start)
    else:
        # 保持基线窗口与原始采样对齐，避免屏蔽距离改变远处波包的基线和门限。
        # 分位数跟踪慢基线；宽回波占满窗口时需增大窗口并复验。
        anchors = []
        for left in range(start, n, width):
            block = sorted(data[left:left + width])
            if anchors and len(block) < width // 2:
                break
            anchors.append((left + (len(block) - 1) / 2, block[len(block) // 4]))
        segment = 0
        residuals = []
        for i in range(start, n):
            while segment + 1 < len(anchors) and i > anchors[segment + 1][0]:
                segment += 1
            x0, y0 = anchors[segment]
            baseline = y0
            if segment + 1 < len(anchors):
                x1, y1 = anchors[segment + 1]
                baseline += (y1 - y0) * (i - x0) / (x1 - x0)
            elif segment:
                xp, yp = anchors[segment - 1]
                baseline += (y0 - yp) * (i - x0) / (x0 - xp)
            residuals.append(data[i] - baseline)

    if envelope is not None:
        blank_end = max(start, mask_end)
        envelope.extend([0] * blank_end)
        envelope.extend(residuals[blank_end-start:])
    if any(data[i] in (0, ADC_MAX) and data[i] == data[i + 1]
           for i in range(max(first, mask_end), min(last, n - 1))):
        return EchoScan(issue='搜索区出现削顶')

    threshold = settings.threshold
    # 各距离段独立估计背景波动。差分中位数抗孤立强峰，避免近端噪声抬高远端门限。
    block_size = max(32, width)
    floors = []
    for left in range(0, len(residuals), block_size):
        block = residuals[left:left+block_size]
        if adaptive and len(block) > 8:
            if low:
                # 平滑后的差分会低估底噪，保留原始 ADC 的自适应噪声约束。
                block = data[start+left:start+left+block_size]
            noise = median(abs(b-a) for a,b in zip(block, block[1:]))
            floors.append(max(threshold, 5*noise))
        else:
            floors.append(floors[-1] if floors else threshold)
    candidates = []
    masked_count = 0
    i = 0
    required = points(settings.min_echo_us)
    while i < len(residuals):
        floor = floors[i // block_size]
        if residuals[i] < floor:
            i += 1
            continue
        front = i
        while i < len(residuals) and residuals[i] >= floor:
            i += 1
        index = start + front
        # 用原始前沿判定。跨过屏蔽线的同一波包连同尾部一起剔除。
        if index < mask_end:
            # 屏蔽后不因可见波包减少而自动放宽其他距离的判鱼阈值。
            if index >= first and front and i-front >= required:
                masked_count += 1
            if envelope is not None and start+i > mask_end:
                envelope[mask_end:start+i] = [0]*(start+i-mask_end)
            continue
        if index >= last or start + i <= first:
            continue
        if i == len(residuals):
            return EchoScan(tuple(candidates), '回波可能在帧尾截断')
        if i - front < required:
            continue
        if index < first or front == 0:
            # 水缸中首段常为发射余振。只跳过跨越搜索起点的波包，不能猜测其前沿。
            if skip_initial:
                continue
            return EchoScan(tuple(candidates), '回波前沿在搜索区之外')
        pulse = residuals[front:i]
        energy = sum(x*x for x in pulse) / samples_per_us
        candidates.append(EchoCandidate(index, start+i, max(pulse), floor, energy))
    return EchoScan(tuple(candidates), threshold=median(floors), adaptive=adaptive,
                    start_us=frame.time_us(max(first, mask_end)), masked_count=masked_count)
