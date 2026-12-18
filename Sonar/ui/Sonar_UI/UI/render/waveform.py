"""绘制未经修改的 ADC 样本，接收调用方提供的样点标记。"""
from model.frame import ADC_MAX, NO_TX

FONT = 'Microsoft YaHei UI'
MUTED = '#516473'
LINE = '#ccd6de'


def draw_waveform(c, frame, markers=(), *, mask_end=None):
    c.delete('all')
    w, h = c.winfo_width(), c.winfo_height()
    if w < 160 or h < 120:
        return
    if frame is None:
        c.create_text(w / 2, h / 2, text='等待原始 ADC 帧', fill=MUTED, font=(FONT, 12))
        return
    left, top, right, bottom = 60, 35, w - 18, h - 51
    n = len(frame.samples)
    scale = (right - left) / (n - 1)
    ymax = max(ADC_MAX, max(frame.samples))
    if frame.tx != NO_TX and mask_end is not None and mask_end > frame.tx:
        c.create_rectangle(left + frame.tx*scale, top, min(right, left + mask_end*scale), bottom,
                           fill='#e7edf3', outline='', tags='near_mask')
    for tick in range(5):
        x = left + tick / 4 * (right - left)
        y = bottom - tick / 4 * (bottom - top)
        c.create_line(left, y, right, y, fill='#e3e9ee')
        c.create_line(x, top, x, bottom, fill='#e3e9ee')
        c.create_text(left - 6, y, text=f'{ymax * tick / 4:.0f}', anchor='e', fill=MUTED)
        c.create_text(x, bottom + 12, text=f'{frame.time_us(tick * (n - 1) / 4):.0f}', fill=MUTED)
    c.create_rectangle(left, top, right, bottom, outline=LINE)
    c.create_text(left, 12, text='ADC 码值', anchor='w', fill=MUTED)
    origin = '发射参考为 0' if frame.tx != NO_TX else '帧首为 0 · 未发射'
    c.create_text((left + right) / 2, h - 14, text=f'时间 (µs) · {origin}', fill=MUTED)
    xy = [coordinate for i, adc in enumerate(frame.samples)
          for coordinate in (left + i * scale, bottom - adc / ymax * (bottom - top))]
    c.create_line(xy, fill='#194c69', tags='adc')
    tx_marker = ((frame.tx, '#516473', '发射'),) if frame.tx != NO_TX else ()
    for index, color, title in (*tx_marker, *markers):
        if index is not None:
            x = left + index * scale
            c.create_line(x, top, x, bottom, fill=color, dash=(4, 3), tags='marker')
            c.create_text(x, top - 10, text=title, fill=color, anchor='e' if x > right - 60 else 'w')
