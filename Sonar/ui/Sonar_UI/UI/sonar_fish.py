"""单波束水中目标的候选筛选、距离跟踪和回波分级。所有距离单位为米。"""
from collections import deque
from dataclasses import dataclass, field
from math import ceil
from statistics import median

from sonar_depth import SHALLOW, DEEP, echo_distance_m

# 固定参考值沿用原浅水低噪声档，避免调检测门限时直接切换鱼标大小。
REFERENCE_ADC = 75.0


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


def pulse_parts(c, envelope, minimum, wide):
    """只细分探鱼波包。谷底足够深且两侧均有足够样点时拆成两个目标。"""
    width = c.end - c.front
    unresolved = width >= wide
    if width >= 2*minimum+1 and c.end <= len(envelope):
        pulse = envelope[c.front:c.end]
        # 在两边各保留最短波宽，找左右较低峰与谷值之差最大的切点。
        right = [0.0]*width
        for i in range(width-2, -1, -1):
            right[i] = max(right[i+1], pulse[i+1])
        left = max(pulse[:minimum])
        best = None
        for i in range(minimum, width-minimum):
            lower = min(left, right[i])
            if lower >= 1.5*c.floor and lower > 0:
                drop = 1 - pulse[i]/lower
                if best is None or drop > best[0]:
                    best = (drop, i, left, right[i])
            left = max(left, pulse[i])
        if best and best[0] >= .40:
            _, i, a, b = best
            yield c.front, c.front+i, a, i >= wide
            yield c.front+i+1, c.end, b, width-i-1 >= wide
            return
        if best and best[0] >= .20:
            unresolved = True
    yield c.front, c.end, c.peak, unresolved


def candidates(frame, settings, scan, envelope, bottom, bottom_front, jitter):
    step = settings.sound_speed / (2 * frame.rate)
    minimum = max(1, ceil(settings.min_echo_us * (frame.rate / 1e6)))
    wide = max(4, ceil(.0315 / step - 1e-9))
    # 排除带随水深、底部波动和采样间距变化，另留出目标尾部空间。
    margin = max(.015, 2*step, min(.025*bottom, .35), 2*jitter)
    if bottom_front is None:  # 旧双频录波引用上一测底帧
        bottom_front = frame.tx + (settings.delay_us + 2e6*bottom/settings.sound_speed)*frame.rate/1e6
    items = []
    # 杂波多时只提高鱼标候选要求，水底跟踪仍独立工作。
    ratio_min = 2.5 if settings.mode in (SHALLOW, DEEP) and len(scan.candidates) + scan.masked_count > 10 else 1.5
    for c in scan.candidates:
        if c.front >= bottom_front:
            break
        if c.end >= bottom_front:
            continue
        floor = c.floor or settings.threshold
        for start, end, peak, cluster in pulse_parts(c, envelope, minimum, wide):
            d = echo_distance_m(frame, start, settings.sound_speed, settings.delay_us)
            if d and peak >= ratio_min*floor and bottom-d > margin and (bottom_front-end)*step > max(step, margin/3):
                items.append(Target(d, peak, end-start, cluster, bottom-d, (end-start)*step*1000))
    return sorted(items, key=lambda x: x.peak, reverse=True)[:8]


@dataclass
class Track:
    column: list
    first: float
    hits: deque = field(default_factory=lambda: deque(maxlen=4))
    velocity: float = 0.
    count: int = 0
    confirmed: bool = False
    reported: bool = False
    follows_bottom: bool = False
    recent_ticks: deque = field(default_factory=lambda: deque(maxlen=5))

    def add(self, tick, item, required):
        if self.hits:
            t, old = self.hits[-1]
            self.velocity = .5*self.velocity + .5*(item.depth-old.depth)/(tick-t)
        self.hits.append((tick, item))
        self.count += 1
        self.recent_ticks.append(tick)
        if self.count >= required and tick-self.hits[-required][0] <= required:
            self.confirmed = True

    def cost(self, tick, item, gate):
        t, old = self.hits[-1]
        dt = tick-t
        error = abs(item.depth-old.depth-self.velocity*dt)
        # 允许目标在弓顶折返，预测失败时仍参考上次实测。
        error = min(error, abs(item.depth-old.depth)*1.1)
        if error > gate * dt**.5:
            return None
        peak_diff = abs(old.peak-item.peak)/max(old.peak,item.peak)
        width_diff = abs(old.width-item.width)/max(old.width,item.width)
        return error/(gate*dt**.5) + .25*peak_diff + .15*width_diff + .1*(dt-1)

    def moving(self, step):
        # 支持半弓和完整弓，抑制单点小幅跳动。
        d = [v.depth for _,v in self.hits]
        delta = max(.006, 2*step)
        if len(d) < 3:
            return False
        arch = min(d[0], d[-1])-min(d[1:-1]) >= delta
        drift = abs(d[-1]-d[0]) >= delta and any(min(d[0], d[-1]) < v < max(d[0], d[-1])
                                                  for v in d[1:-1])
        return arch or drift

    def check_heave(self, step):
        # 船体上下起伏时，目标距离和水底距离可能同时变化。离底间距稳定则降级。
        depths = [v.depth for _, v in self.hits]
        clearances = [v.clearance for _, v in self.hits]
        if min(clearances) > 0 and max(depths)-min(depths) >= 2*step:
            self.follows_bottom = max(clearances)-min(clearances) <= step*1.1

    def reliable(self, mode, step):
        if not self.confirmed or self.reported or self.follows_bottom:
            return False
        # 弱散射需最近六次测量至少命中五次，避免振铃和间歇杂波反复建轨。
        if mode in (SHALLOW, DEEP) and median(v.peak for _, v in self.hits) < 4*REFERENCE_ADC:
            if len(self.recent_ticks) < 5 or self.recent_ticks[-1]-self.recent_ticks[0] > 5:
                return False
            # 最近四次至少三次有足够幅度，避免两个孤立高峰抬高中位数。
            if sum(v.peak >= 2*REFERENCE_ADC for _,v in self.hits) < 3:
                return False
            # 弱目标要求径向速度连续，拒绝相邻杂波拼成的跳跃轨迹。
            h = list(self.hits)
            speeds = [(b.depth-a.depth)/(j-i) for (i,a),(j,b) in zip(h,h[1:])]
            return max(speeds)-min(speeds) <= max(.018, 4*step)
        return True

    def emit(self):
        self.reported = True
        echoes = [item for _, item in self.hits]
        cluster = sum(t.cluster for t in echoes)*2 >= len(echoes)
        mark = FishMark(self.first, median(t.peak for t in echoes)/REFERENCE_ADC, cluster,
                        median(t.span_mm for t in echoes))
        self.column.append(mark)
        return mark


def assign(tracks, items, tick, gate):
    """至多 8 个目标，用位掩码求一对一匹配。优先匹配数量，再最小化总代价。"""
    states = {0: (0., ())}
    for track in tracks:
        costs = [track.cost(tick, item, gate) for item in items]
        new = {}
        for mask, (cost, path) in states.items():
            for i, inc in enumerate(costs + [0.]):
                bit = 1 << i if i < len(items) else 0
                if inc is None or mask & bit:
                    continue
                key = mask | bit
                if key not in new or cost+inc < new[key][0]:
                    new[key] = cost+inc, path+(i if bit else None,)
        states = new
    best = min(states, key=lambda m: (-m.bit_count(), states[m][0]))
    return states[best][1]


class FishTracker:
    def __init__(self):
        self.tracks = []
        self.tick = 0

    def update(self, items, column, step, bottom, mode, legacy=False, skipped=False):
        self.tick += 2 if skipped else 1
        tick = self.tick
        required = 2 if legacy else 3
        flat_limit = 8
        gate = max(.12 if mode == DEEP else .05, 3*step, min(.5, .04*bottom))
        self.tracks = [tr for tr in self.tracks if tick-tr.hits[-1][0] <= 2]
        matches = assign(self.tracks, items, tick, gate)
        keep, marks = [], []
        for tr, i in zip(self.tracks, matches):
            if i is not None:
                tr.add(tick, items[i], required)
                if mode in (SHALLOW, DEEP) and tr.confirmed:
                    tr.check_heave(step)
                if tr.reliable(mode, step) and tr.moving(step):
                    # 长期静止后才发生运动，标在当前位置，避免回写已滚出屏幕的列。
                    if tr.count > flat_limit:
                        tr.first, tr.column = items[i].depth, column
                    marks.append(tr.emit())
                keep.append(tr)
            elif not legacy and tick-tr.hits[-1][0] == 1:
                keep.append(tr)
            elif tr.reliable(mode, step) and tr.count <= flat_limit:
                # 短暂恒距目标等离开后再报。长期静止的悬物仅保留在回波图中。
                marks.append(tr.emit())
        for i, item in enumerate(items):
            if i not in matches:
                tr = Track(column, item.depth)
                tr.add(tick, item, required)
                keep.append(tr)
        self.tracks = keep
        return marks
