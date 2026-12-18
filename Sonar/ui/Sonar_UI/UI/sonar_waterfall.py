"""按发射时刻对齐包络，保留最近160次测量。"""
from collections import deque
from sonar_temperature import temperature_c
from sonar_fish import FishMark, FishTracker, candidates
from math import ceil, log1p, isfinite
from statistics import median
import tkinter as tk

from sonar_depth import echo_distance_m, BottomTracker, BOTTOM_BANDS, SHALLOW, DEEP, DepthResult

ROWS, COLS = 256, 160
STOPS = [(5, 17, 39), (11, 63, 121), (0, 184, 204),
         (251, 221, 95), (255, 94, 40), (255, 245, 215)]


def color(level, stops=STOPS):
    if level == 255:
        return bytes(stops[-1])
    a, b = stops[level // 51:level // 51 + 2]
    return bytes(round(x + (y - x) * (level % 51) / 51) for x, y in zip(a, b))


PALETTE = tuple(map(color, range(256)))


WATER = [(3, 5, 107), (0, 26, 167), (0, 83, 221),
         (0, 185, 251), (97, 235, 255), (225, 251, 255)]
BLUE = tuple(color(i, WATER) for i in range(256))


# 仅用于绘图。浅水约 10 帧/秒，最多延续约 0.8 秒。
TERRAIN_HOLD = 8


def terrain_profile(bottoms, breaks, limit, width):
    """短时失锁先保持，恢复后回填坡面。帧号跳变或长时间失锁时断开。"""
    depths = []
    last = None
    for i, depth in enumerate(bottoms):
        if breaks[i]:
            last = None
        if depth is not None and 0 < depth <= limit:
            if last is not None and i > last + 1:
                step = (depth - depths[last]) / (i - last)
                for j in range(last + 1, i):
                    depths[j] = depths[last] + step * (j - last)
            last = i
            depths.append(depth)
        elif last is not None and i - last <= TERRAIN_HOLD:
            depths.append(depths[last])
        else:
            depths.append(None)
            last = None

    profile = [None] * width
    start = 0
    while start < len(depths):
        if depths[start] is None:
            start += 1
            continue
        stop = start + 1
        while stop < len(depths) and not breaks[stop] and depths[stop] is not None:
            stop += 1
        # 对称九点三角窗，坡面两端用边界值补齐，避免整条轮廓向右偏移。
        segment = depths[start:stop]
        padded = [segment[0]]*4 + segment + [segment[-1]]*4
        weights = (1, 2, 3, 4, 5, 4, 3, 2, 1)
        smooth = [sum(w*d for w,d in zip(weights, padded[i:i+9])) / 25
                  for i in range(len(segment))]
        first = COLS - len(depths) + start
        for x in range(first*width//COLS, (first+len(segment))*width//COLS):
            pos = max(0, min(len(segment)-1, (x+.5)*COLS/width - first - .5))
            j = int(pos)
            profile[x] = smooth[j] + (pos-j)*(smooth[min(j+1,len(segment)-1)]-smooth[j])
        start = stop
    return profile


def paint_terrain(pixels, width, height, profile, limit):
    """青色边缘中心对应水底。下方渐变仅为示意，不代表底质。"""
    edge = [(10, 89, 217), (0, 187, 255), (91, 234, 255), (214, 183, 108)]
    gradient = edge + [tuple(round(a+(b-a)*min(1, i/max(1, height*.22)))
                             for a,b in zip((130, 77, 36), (236, 201, 140)))
                       for i in range(height)]
    channels = [bytes(channel) for channel in zip(*gradient)]
    for x, depth in enumerate(profile):
        if depth is None:
            continue
        y = round(depth*(height-1)/limit) - 2
        offset = 3*(max(0,y)*width+x)
        for k, channel in enumerate(channels):
            pixels[offset+k::3*width] = channel[max(0,-y):height-y]


def draw_fish(canvas, x, y, mark, right):
    gold = '#ffda18'
    if mark.cluster:
        canvas.create_oval(x-7,y-4,x+7,y+4,outline=gold,width=2,tags='fish')
        k = 1.3
    else:
        k = (.75, 1.05, 1.5)[mark.grade]
        # 横向显示补偿后的回波跨度，纵向沿用幅度分级。图标限宽以免遮盖轮廓。
        length = .7 + .7*min(1., mark.span_mm/31.5)
        canvas.create_polygon(x-5*length,y,x-13*length,y-5*k,x-12*length,y,
                              x-13*length,y+5*k,fill=gold,tags='fish')
        canvas.create_oval(x-7*length,y-4*k,x+8*length,y+4*k,fill=gold,outline='#ffb800',tags='fish')
        canvas.create_oval(x+3*length,y-2*k,x+5*length,y,fill='#182246',outline='',tags='fish')
    label = mark.label
    pad = 5 + len(label)*4
    lx = min(right-pad, max(60+pad, x))
    offset = 9 + 5*k
    ly = y-offset if y-offset >= 36 else y+offset
    for shift, ink in ((1,'#001044'),(0,'white')):
        canvas.create_text(lx+shift,ly+shift,text=label,font=('Segoe UI',8,'bold'),
                           fill=ink,tags='fish')


class Waterfall:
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
        self.image = None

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

    def add(self, frame, settings, scan, envelope, adaptive=True, base_settings=None):
        # 温度改变实时声速与搜索终点，只在用户切换参数或量程时清空历史。
        key = frame.rate, base_settings or settings, adaptive, frame.raw[2:3] == b"\x08"
        if self.scale_key != key or bool(self.carrier) != bool(frame.carrier_hz):
            self.__init__()
            self.scale_key = key
        self.scale = frame.rate, settings, adaptive
        t = temperature_c(frame.ntc_adc)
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

    def draw(self, canvas, terrain=True):
        canvas.delete('all')
        w, h = canvas.winfo_width(), canvas.winfo_height()
        width, height = w - 82, h - 56
        if width < COLS or height < 40:
            return
        text = lambda x, y, s, **kw: canvas.create_text(x, y, text=s, fill='#cee3f5', **kw)
        text(12, 14, self.water_info or '声纳瀑布图 / 深度 (m)', anchor='w')
        if w > 675:
            legend = '青线 地形估计' if terrain else '白线 水底轮廓'
            if w > 880:
                legend += '    鱼标长短看回波跨度，高低看强弱，空心未分离'
            text(252, 14, legend, anchor='w')
        palette = BLUE if terrain else PALETTE
        text(w - 172, 14, '弱')
        for i in range(128):
            canvas.create_line(w-156+i, 10, w-156+i, 19, fill='#'+palette[i*2].hex())
        text(w - 15, 14, '强')
        if not self.columns:
            text(w/2, h/2, '等待发射帧')
            return
        cols = [bytes(ROWS)] * (COLS - len(self.columns)) + list(self.columns)
        spans = [(i+1)*width//COLS - i*width//COLS for i in range(COLS)]
        # 缩小高度时再次取峰值，放大时重复最近的深度格。
        pixels = bytearray()
        for y in range(height):
            lo = y * ROWS // height
            hi = max(lo+1, (y+1)*ROWS//height)
            pixels.extend(b''.join(palette[max(col[lo:hi])] * n for col, n in zip(cols, spans)))
        if terrain:
            profile = terrain_profile(self.bottoms, self.breaks, self.limit, width)
            paint_terrain(pixels, width, height, profile, self.limit)
        data = f'P6\n{width} {height}\n255\n'.encode() + pixels
        self.image = tk.PhotoImage(master=canvas, data=data, format='PPM')
        canvas.create_image(60, 28, image=self.image, anchor='nw')
        mask_cm = self.scale[1].mask_cm if self.scale else 0
        mask_h = min(height, round(height*mask_cm/(100*self.limit)))
        if mask_h > 0:
            canvas.create_rectangle(60, 28, w-22, 28+mask_h, fill='#0b1c34', outline='', tags='near_mask')
            if mask_h >= 20:
                text(69, 28+mask_h/2, f'0–{mask_cm:g} cm 已屏蔽', anchor='w')
        for i in range(5):
            y = 28 + height * i / 4
            text(52, y, f'{self.limit*i/4:.2f}', anchor='e')
            canvas.create_line(60, y, w-22, y, fill='#27435d', dash=(2, 8))
        # 相邻显示列都有测深结果时连线，无效测深处断线。
        prev = None
        for i, (depth, targets, gap) in enumerate(zip(self.bottoms, self.fish, self.breaks), COLS-len(self.bottoms)):
            x = 60 + (i+0.5)*width/COLS
            point = (x, 28+height*depth/self.limit) if not terrain and depth and depth <= self.limit else None
            if point and prev and not gap:
                for color, size in [('#09243d', 4), ('#ffffff', 2)]:
                    canvas.create_line(*prev, *point, fill=color, width=size, capstyle='round', tags='bottom')
            elif point:
                canvas.create_oval(x-2, point[1]-2, x+2, point[1]+2,
                                   fill='white', outline='#09243d', tags='bottom')
            prev = point
            # 同列近邻目标错开标注，细线指向原回波位置。
            last_y = -100
            lane = 0
            for fish in sorted(targets, key=lambda mark: mark.depth):
                y = 28+height*fish.depth/self.limit
                lane = lane+1 if y-last_y < 32 else 0
                offset = (46 if x < w/2 else -46) * lane
                fx = min(w-43, max(81, x+offset))
                if abs(fx-x) > 3:
                    canvas.create_line(x, y, fx, y, fill='#ffda18', tags='fish')
                draw_fish(canvas, fx, y, fish, w-22)
                last_y = y
        text(60, h-12, '历史   ←   每列一帧，跳过缺帧', anchor='w')
        if w > 680 and self.activity:
            note = f'近 {len(self.activity)} 帧 · 目标提示 {sum(self.activity)} 次'
            last = next((col[-1] for col in reversed(self.fish) if col), None)
            if last and w > 960:
                note += f'   上次标记 {last.depth:.3f} m · 回波跨度 {last.span_mm:.1f} mm'
            text(w/2, h-12, note)
        text(w-22, h-12, f'最新帧 {self.last_id}', anchor='e')
