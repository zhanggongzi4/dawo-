"""逐帧声纳处理。每条独立数据流使用一个实例，无需 Tk 窗口或串口。"""
from collections import deque
from dataclasses import replace
from math import ceil, log1p, isfinite
from statistics import median

from algorithm.depth import (echo_distance_m, BottomTracker, BOTTOM_BANDS,
                             CUSTOM, SHALLOW, DEEP, frame_mode, DepthSettings)
from algorithm.echo import find_echoes
from algorithm.fish import FishTracker, candidates
from algorithm.temperature import compensate, temperature_c
from model.frame import Frame
from model.sonar_result import DepthResult, SonarResult

ROWS, COLS = 256, 160


class SonarProcessor:
    def __init__(self):
        self.columns = deque(maxlen=COLS)
        self.breaks = deque(maxlen=COLS)
        self.bottoms = deque(maxlen=COLS)
        self.fish = deque(maxlen=COLS)
        self.times = deque(maxlen=21)
        self.tracker = BottomTracker()
        self.carrier = 0
        self.noise = None
        self.scale = self.scale_key = None
        self.water_info = ""
        self.previous = self.last_id = self.front = None
        self.fish_tracker = FishTracker()
        self.coasting = False
        self.activity = deque(maxlen=100)
        self.recent = deque(maxlen=5)
        self.jitter = 0.0
        self.marks = ()
        self.temperature_c = None

    def calibrated_delay(self, meters):
        """用连续稳定帧的原始前沿估计系统延迟，单位微秒。"""
        if len(self.times) < self.times.maxlen:
            raise ValueError('请固定探头，等待连续 21 帧有效水底后再标定')
        rate, settings, _ = self.scale
        center = median(self.times)
        tolerance = max(2e6 / rate, 0.02 * center)
        if sum(abs(t-center) <= tolerance for t in self.times) < 19:
            raise ValueError('水底位置波动过大，请固定探头后重试')
        expected = meters * 2e6 / settings.sound_speed
        if not isfinite(expected) or expected <= 0 or abs(expected-center) > center * 0.25:
            raise ValueError('参考距离与回波相差过大，请核对单位和水底候选')
        return center - expected

    def process(self, frame: Frame, settings: DepthSettings, *,
                auto_detect=True, adaptive=True) -> SonarResult:
        """输入与当前档位匹配的设置，按帧补偿声速、检测回波并更新轨迹。"""
        base_settings = settings
        settings = compensate(settings, frame)
        mode = frame_mode(frame)
        if mode != CUSTOM:
            # 搜索上界留出半个采样间隔。
            end = settings.delay_us + 2e6*BOTTOM_BANDS[mode][1]/settings.sound_speed
            settings = replace(settings, search_end_us=max(settings.search_start_us+1,
                               settings.blanking_us+1, end + .5e6/frame.rate + 1e-6))
        envelope = []
        scan = find_echoes(frame, settings, envelope=envelope, skip_initial=True,
                           adaptive=auto_detect)
        summary = self.add(frame, settings, scan, envelope, adaptive, base_settings)
        return SonarResult(frame.frame_id, settings, scan, self.result,
                           self.temperature_c, self.marks, summary)

    def add(self, frame, settings, scan, envelope, adaptive=True, base_settings=None):
        # 温度改变实时声速与搜索终点，只在用户切换参数或量程时清空历史。
        key = frame.rate, base_settings or settings, adaptive, frame.raw[2:3] == b"\x08"
        if self.scale_key != key or bool(self.carrier) != bool(frame.carrier_hz):
            self.__init__()
            self.scale_key = key
        self.scale = frame.rate, settings, adaptive
        self.temperature_c = t = temperature_c(frame.ntc_adc)
        label = f'水温 {t:.1f} °C' if t is not None else (
            '无水温 · 备用' if frame.ntc_adc is None else 'NTC 异常 · 备用')
        self.water_info = f'{label}   {settings.sound_speed:.1f} m/s'

        fish_ping = frame.carrier_hz == 600000
        elapsed = (frame.frame_id-self.last_id) % 2**32 if self.last_id is not None else 1
        skipped = elapsed == 2 and not frame.carrier_hz
        gap = elapsed != 1
        gap = gap or bool(frame.carrier_hz and self.carrier == frame.carrier_hz)
        paired = fish_ping and not gap and self.carrier == 100000
        self.carrier = frame.carrier_hz
        self.breaks.append(gap)
        if gap:
            if not skipped or self.coasting:
                self.coasting = False
                self.previous = None
                self.fish_tracker = FishTracker()
            self.recent.clear()
            # 横轴按收到的有效帧排列。跳号只重置识别状态，不插入空白列。
            self.times.clear()
        self.last_id = frame.frame_id
        if fish_ping:
            # 仅引用紧邻测底帧，不把其前沿画在另一次发射上。
            reference = self.previous if paired else None
            self.result = DepthResult(scan.issue or ('探鱼 · 沿用上一帧水底' if reference is not None
                                                     else '探鱼 · 等待测底帧'), reference)
        else:
            self.result = self.tracker.update(frame, scan, settings)
        bottom = self.result.depth_m
        # 保留失锁标记，短时补连只在绘制平滑地形时进行。
        if bottom is None:
            self.recent.clear()
        if bottom is not None and not fish_ping:
            self.recent.append(bottom)
        # 静水抑制抖动。连续单向坡面缩短窗口，减少延迟。
        values = list(self.recent)
        diffs = [b-a for a,b in zip(values, values[1:])]
        self.jitter = median(abs(x-median(diffs)) for x in diffs) if diffs else 0
        moving = len(diffs) >= 2 and diffs[-1]*diffs[-2] > 0
        contour = median(values[-3:] if moving else values) if values else None
        self.bottoms.append(min(contour, BOTTOM_BANDS[settings.mode][1]) if contour else None)
        self.fish.append([])
        if bottom is None:
            self.times.clear()
        elif not fish_ping:
            self.times.append(frame.time_us(self.result.front))
        # 满帧时长决定标尺，避免发射下标抖动导致同一深度上下跳动。
        duration = min(settings.search_end_us, len(frame.samples) * 1e6 / frame.rate)
        self.limit = max(0.1, ceil((duration - settings.delay_us) * settings.sound_speed / 2e5) / 10)
        self.limit = min(self.limit, BOTTOM_BANDS[settings.mode][1])
        column = bytearray(ROWS)
        step = settings.sound_speed * ROWS / (2 * frame.rate * self.limit)
        zero = frame.tx + settings.delay_us * frame.rate / 1e6
        # 用相邻差分估计噪声，缓慢更新以免亮度随帧闪烁。仅影响显示。
        if adaptive and envelope:
            start = max(settings.first_unmasked(frame), frame.tx + ceil(settings.blanking_us * frame.rate / 1e6))
            diff = [abs(envelope[i]-envelope[i-1]) for i in range(start+1, len(envelope))]
            floor = min(settings.threshold, 2.5 * median(diff or [0]))
            self.noise = floor if self.noise is None else 0.9*self.noise + 0.1*floor
        for i, value in enumerate(envelope):
            if i >= zero + ROWS / step:
                break
            row = int((i - zero) * step)
            if adaptive:
                value = (value - (self.noise or 0)) * (1 + 2 * max(row, 0) / ROWS)
            if i >= zero and 0 <= row < ROWS and value > 0:
                # 同一深度格取峰值，避免窄波包在缩放时消失。
                column[row] = max(column[row], min(255, round(255 * log1p(value / 12) / log1p(1024 / 12))))
        self.columns.append(bytes(column))
        self.front = scan.candidates[0].front if not scan.issue and scan.candidates else None
        distance = (echo_distance_m(frame, self.front, settings.sound_speed, settings.delay_us)
                    if self.front is not None else None)
        marks = []
        # 浅水和深水单个坏帧不确认也不结束鱼迹，恢复后按实际间隔预测。
        if (settings.mode in (SHALLOW, DEEP) and not frame.carrier_hz and bottom is None and self.previous is not None
                and not self.coasting and not gap):
            self.coasting = True
        else:
            if bottom is None or scan.issue or self.previous is None or abs(bottom-self.previous) > .12*bottom:
                self.fish_tracker = FishTracker()
            elif frame.carrier_hz != 100000:
                items = candidates(frame, settings, scan, envelope, bottom, self.result.front, self.jitter)
                marks = self.fish_tracker.update(items, self.fish[-1], settings.sound_speed/(2*frame.rate),
                                                 bottom, settings.mode, fish_ping, skipped or self.coasting)
            self.coasting = False
            self.previous = bottom
        self.marks = tuple(marks)
        events = len(marks)
        summary = f'首回波 {distance:.3f} m' if distance is not None else '无有效首回波'
        if bottom is not None and frame.carrier_hz != 100000:
            self.activity.append(events)
        if events:
            kind = '多目标' if events > 1 else '未分离' if marks[0].cluster else '弱中强'[marks[0].grade]+'回波'
            summary += f' · 疑似目标 ×{events}（{kind}）'
            if events == 1:
                summary += f' · 回波跨度 {marks[0].span_mm:.1f} mm'
        return summary
