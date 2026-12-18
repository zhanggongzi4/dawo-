"""串口主窗口的订阅者，不另外打开串口。"""
import os
import tkinter as tk
from tkinter import ttk
from statistics import median, quantiles
from model.fish_target import EchoSize
from storage.recorder import Capture, LABEL, ROOT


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
