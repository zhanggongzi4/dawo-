"""串口主窗口的订阅者，不另外打开串口。"""
import csv
import json
import os
import tkinter as tk
from tkinter import ttk
from datetime import datetime
from pathlib import Path
from collections import deque
from dataclasses import astuple
from statistics import median, quantiles
from sonar_size import measure, supported, low_pool, aggregate, EchoSize

ROOT = Path(r'D:\work\internship\1_weike\100_projects\dawo\104_tmp\fish1217\live')
LABEL = '鲫鱼 · 体长 20–25 cm（给定） · 俯视宽约 4 cm（照片估计）'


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


class CaptureWindow(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app.window)
        self.app = app
        self.session = self.folder = None
        self.title('声纳数据采集 · 鲫鱼标定')
        self.protocol('WM_DELETE_WINDOW',self.finish)
        box=ttk.Frame(self,padding=14)
        box.pack(fill='both',expand=True)
        ttk.Label(box,text=LABEL,font=('Microsoft YaHei',10,'bold')).pack(anchor='w')
        ttk.Label(box,text='池底按 44 cm 对齐 · 搜索 30–40 cm · 回波半高宽不等于鱼宽').pack(anchor='w')
        self.info=tk.StringVar()
        self.note=tk.StringVar()
        ttk.Label(box,textvariable=self.info,justify='left',foreground='#00665d').pack(anchor='w',pady=8)
        table=ttk.Frame(box)
        table.pack(fill='x')
        self.cells=[]
        for i,label in enumerate(['连续五帧统计','目标距离 cm','峰值 ADC','回波半高宽 cm','积分 / 百万','底峰 ADC']):
            ttk.Label(table,text=label).grid(row=i,column=0,sticky='w',pady=2)
            line=[]
            for j,title in enumerate(['P5','中位数','P95']):
                cell=ttk.Label(table,text=title if not i else '—',width=10,anchor='e')
                cell.grid(row=i,column=j+1,sticky='ew')
                table.columnconfigure(j+1,weight=1)
                line.append(cell)
            if i:self.cells.append(line)
        ttk.Label(box,textvariable=self.note,wraplength=460).pack(anchor='w',pady=8)
        buttons=ttk.Frame(box)
        buttons.pack(fill='x')
        self.toggle=ttk.Button(buttons,text='开始采集',command=self.switch)
        self.toggle.pack(side='left')
        ttk.Button(buttons,text='打开数据目录',command=self.browse).pack(side='right')
        self.start()
        self.after(350, self.lift)

    def browse(self):
        if self.folder:os.startfile(self.folder)

    def switch(self):
        if self.session:self.stop()
        else:self.start()

    def start(self):
        if not self.app.port:
            self.note.set('请先连接主窗口串口，再点击开始采集。模拟和离线回放不入库。')
            return
        try:
            self.session=Capture()
        except OSError as exc:
            self.note.set(str(exc))
            return
        self.folder=self.session.path
        self.toggle.config(text='停止并保存')
        self.note.set(f'正在自动保存 · {self.folder.name} · 关闭此窗停止采集')
        self.refresh()

    def feed(self,f):
        if not self.session:return
        try:
            self.session.add(f)
            self.refresh()
        except OSError as exc:
            self.stop()
            self.note.set(f'保存失败，已停止采集 · {exc}')

    def refresh(self):
        c=self.session
        self.info.set(f'{self.app.port.port} · 已收 {c.n} 帧 · 候选 {c.accepted} 帧 · 帧号中断 {c.gaps} 次\n'
                      f'{c.state}\n累计连续段 {c.segments} · 五帧窗口 {c.total} · 上次入选 #{c.latest or "—"}')
        if c.n>1 and len(c.rows)<5 and getattr(self,'last_group',None) is c.windows:
            return
        self.last_group = c.windows
        for line,key in zip(self.cells,EchoSize.__annotations__):
            vals=[getattr(r,key)/(1e6 if key=='energy' else 1) for r in c.windows]
            q=quantiles(vals,n=20,method='inclusive') if len(vals)>1 else vals*19
            for cell,v in zip(line,(q[0],median(vals),q[-1]) if vals else [None]*3):
                cell.config(text='—' if v is None else f'{v:.2f}')

    def stop(self):
        c,self.session=self.session,None
        if c:
            self.toggle.config(text='开始新采集')
            try:
                c.close()
                self.note.set(f'已保存 · {c.path.name}')
            except OSError as exc:self.note.set(str(exc))

    def finish(self):
        self.stop()
        self.app.capture=None
        self.destroy()

