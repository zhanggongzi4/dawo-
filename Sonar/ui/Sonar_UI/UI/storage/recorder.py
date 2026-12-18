"""保存原始帧、逐帧特征和标定统计。"""
import csv
import json
from datetime import datetime
from pathlib import Path
from collections import deque
from dataclasses import astuple
from statistics import median, quantiles
from model.frame import Frame
from model.fish_target import EchoSize
from algorithm.size import measure, supported, low_pool, aggregate

ROOT = Path(r'D:\work\internship\1_weike\100_projects\dawo\104_tmp\fish1217\live')
LABEL = '鲫鱼 · 体长 20–25 cm（给定） · 俯视宽约 4 cm（照片估计）'


def save_frame(path, frame: Frame):
    Path(path).write_bytes(frame.raw)


def append_frame(recording, frame: Frame):
    recording.write(frame.raw)
    recording.flush()


class Capture:
    def __init__(self, root=ROOT):
        self.path = root/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        self.path.mkdir(parents=True)
        self.rows = deque(maxlen=5)
        self.band = None
        self.by_band = {}
        self.windows = deque(maxlen=2000)
        self.n = self.accepted = self.total = self.segments = self.gaps = 0
        self.last = self.latest = None
        self.state = '等待串口数据'
        self.raw = (self.path/'raw.bin').open('xb')
        try:
            self.fp = (self.path/'frames.csv').open('x',encoding='utf-8-sig',newline='')
        except OSError:
            self.raw.close()
            raise
        self.writer = csv.writer(self.fp)
        self.writer.writerow(['local_time','frame','version','tx_hz','status','depth_cm','peak_adc','echo_fwhm_cm','energy_adc2_us','bottom_adc','window_end'])

    def add(self,f):
        self.raw.write(f.raw)
        self.raw.flush()
        self.n += 1
        row = measure(f)
        band = '不适用'
        if low_pool(f):
            band = '100 kHz'
        elif supported(f):
            band = '600 kHz' if f.raw[2] == 9 else 'V5'
        changed = band != self.band
        self.band = band
        if band not in self.by_band:
            self.by_band[band] = dict(frames=0,candidates=0,windows=0,rows=deque(maxlen=2000))
        group = self.by_band[band]
        self.windows = group['rows']
        group['frames'] += 1
        group['candidates'] += int(row is not None)
        gap = self.last is not None and f.frame_id != (self.last+1)%2**32
        self.gaps += int(gap)
        self.last = f.frame_id
        if changed or gap or not row or (self.rows and abs(row.depth_cm-self.rows[-1].depth_cm)>1.5):
            self.rows.clear()
        if row:
            self.accepted += 1
            if len(self.rows)==4:
                self.segments += 1
            self.rows.append(row)
            self.state = f'候选回波 {len(self.rows)}/5 · 距 {row.depth_cm:.1f} cm · 峰值 {row.peak_adc:.0f} ADC'
        else:
            self.state = '未分离出合格近峰' if supported(f) or low_pool(f) else '采样配置不适用，仅保存原始帧'
        self.state = f'{band} · {self.state}'
        ready = len(self.rows)==5
        group['windows'] += int(ready)
        if ready:
            self.latest = self.last
            self.windows.append(aggregate(self.rows))
            self.total += 1
        self.writer.writerow([datetime.now().isoformat(timespec='milliseconds'),self.last,f.raw[2],f.carrier_hz or {8:100000,9:600000}.get(f.raw[2],""),self.state,
                              *(astuple(row) if row else ['']*5),int(ready)])
        self.fp.flush()
        if self.n==1 or self.n%20==0 or ready and self.total==1:
            self.save()

    @staticmethod
    def stats(rows):
        stats = {}
        for key in EchoSize.__annotations__:
            vals = [getattr(r,key) for r in rows]
            if vals:
                q = quantiles(vals,n=20,method='inclusive') if len(vals)>1 else vals*19
                stats[key] = [round(x,3) for x in (q[0],median(vals),q[-1])]
        return stats

    def save(self):
        bands = {name:dict(frames=g['frames'], candidates=g['candidates'], windows=g['windows'],
                           p05_p50_p95=self.stats(g['rows'])) for name,g in self.by_band.items()}
        data = dict(label=LABEL,assumed_bottom_cm=44,range_cm=[30,40],frames=self.n,
                    discontinuities=self.gaps,candidates=self.accepted,segments=self.segments,
                    windows=self.total,latest_window_frame=self.latest,rolling_count=len(self.windows),
                    active_band=self.band,by_band=bands,p05_p50_p95=self.stats(self.windows),note='连续五帧中位数，最多最近2000个重叠窗口。未确认目标身份，半高宽不是体宽。')
        tmp = self.path/'summary.tmp'
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
        tmp.replace(self.path/'summary.json')

    def close(self):
        try:
            self.save()
        finally:
            self.raw.close()
            self.fp.close()
