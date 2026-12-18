"""Tk 瀑布图。沿用原有的历史数据及 draw 接口。"""
import tkinter as tk

from algorithm.processor import SonarProcessor, ROWS, COLS
from model.fish_target import FishMark
from render.terrain import TERRAIN_HOLD, terrain_profile, paint_terrain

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


class Waterfall(SonarProcessor):
    def __init__(self):
        super().__init__()
        self.image = None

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
