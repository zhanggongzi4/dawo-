"""44 cm 测试池单鱼模板。距离按水底峰对齐，幅值为基线扣除后的 ADC。"""
from collections import deque
from sonar_echo import low_band_rise
from dataclasses import dataclass
from statistics import median
import json
from pathlib import Path


@dataclass(frozen=True)
class EchoSize:
    depth_cm: float
    peak_adc: float
    width_cm: float
    energy: float
    bottom_adc: float


def low_pool(frame):
    return (frame.raw[2:3] == b'\x08' and frame.rate == 500000 and
            len(frame.samples) == 512 and frame.tx == 44)


def low_pair(frame):
    """44 cm 池的独立双峰试验。局部上升量用于选峰，原包络必须有真实谷底。"""
    x = frame.samples
    if any(v in (0,4095) for v in x[190:383]):
        return None
    rise = [0]*190 + low_band_rise(x,190)
    smooth = {i:sum(x[i-3:i+4])/7 for i in range(220,380)}
    b = max(range(324,365),key=rise.__getitem__)
    if b in (324,364) or rise[b]<150:
        return None
    for i in sorted(range(b-93,b-39),key=rise.__getitem__,reverse=True):
        h = rise[i]
        if h < 150:
            break
        if not rise[i-1]<h>=rise[i+1]:
            continue
        valley = min(smooth[j] for j in range(i,b+1))
        if min(smooth[i],smooth[b])-valley < max(75,.25*min(h,rise[b])):
            continue
        l = r = i
        while l>220 and rise[l-1]>=h/2:
            l-=1
        while r<b and rise[r+1]>=h/2:
            r+=1
        if l>220 and r<b and 10<=r-l+1<=50:
            return EchoSize(44-(b-i)*.15,h,(r-l+1)*.15,2*sum(v*v for v in rise[l:r+1]),rise[b])
    return None


def supported(frame):
    return (frame.rate == 500000 and frame.tx == 44 and len(frame.samples) == 512
            and frame.raw[2:3] in (b'\x05', b'\x09'))


def measure(frame):
    if low_pool(frame):
        return low_pair(frame)
    if not supported(frame):
        return None
    x = frame.samples
    smooth = {i: sum(x[i-2:i+3])/5 for i in range(160, 381)}
    base = median(smooth[i] for i in range(160, 230))
    a = {i: v-base for i, v in smooth.items()}
    b = max(range(334, 372), key=a.get)
    if a[b] < 120 or b in (334, 371):
        return None
    # 只接受局部峰，且与底峰之间有清楚的谷；拒绝半高宽被底峰截断的情况。
    for i in sorted(range(b-93, b-26), key=a.get, reverse=True):
        h = a[i]
        if h < 200:
            break
        if not a[i-1] < h >= a[i+1]:
            continue
        if min(a[j] for j in range(i,b)) > .75*min(h,a[b]):
            continue
        l = r = i
        while l > i-30 and a[l-1] >= h/2:
            l -= 1
        while r < min(i+30,b) and a[r+1] >= h/2:
            r += 1
        if l == i-30 or r == min(i+30,b) or not 7 <= r-l+1 <= 40:
            continue
        return EchoSize(44-(b-i)*.15, h, (r-l+1)*.15, 2*sum(a[j]**2 for j in range(l,r+1)), a[b])


def aggregate(rows):
    return EchoSize(*(median(getattr(r,k) for r in rows) for k in EchoSize.__annotations__))


class SizeTracker:
    def __init__(self):
        self.rows = deque(maxlen=5)
        self.last = self.version = None
        self.limits = json.loads(Path(__file__).with_name('fish_20_25.json').read_text(encoding='utf8'))['limits']

    def update(self, frame):
        row = measure(frame)
        low = low_pool(frame)
        if (row is None or self.last != frame.frame_id-1 or frame.raw[2:3] != self.version or
                (self.rows and abs(row.depth_cm-self.rows[-1].depth_cm)>1.5)):
            self.rows.clear()
        self.version = frame.raw[2:3]
        self.last = frame.frame_id
        if row:
            self.rows.append(row)
        if len(self.rows)<5:
            return None, False
        item = aggregate(self.rows)
        return item, not low and all(lo <= getattr(item,k) <= hi for k,(lo,hi) in self.limits.items())
