"""接收声呐串口日志并显示候选回波。"""

import codecs
from math import exp, sin
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from serial import Serial
from serial.tools import list_ports


BUFFER_SIZE = 64 * 1024
POLL_MS = 100
INK = '#101010'
MUTED = '#565d63'
SURFACE = '#f3f3f3'
BORDER = '#c8c8c8'
FONT = 'Microsoft YaHei UI'
CONTROL_CHARS = dict.fromkeys([*range(9), 11, 12, *range(14, 32), 127], '\ufffd')
ANALYSIS = re.compile(r'【分析】帧=(\d{1,10})，状态=[^，]+，候选数=\d{1,3}')
CANDIDATE = re.compile(r'【候选回波】帧=(\d{1,10})，序号=\d{1,3}，采样点=\d{1,5}，'
                       r'距离=(\d{1,5})毫米，峰值=(\d{1,5})，宽度=\d{1,5}点')


class SerialAssistant:
    def __init__(self, window):
        self.window = window
        self.port = None
        self.received = bytearray()
        self.total = 0
        self.log_tail = b''
        self.frame = None
        self.best_echo = None
        self.waveform = ()
        self.hex_view = tk.BooleanVar(window, False)
        self.auto_scroll = tk.BooleanVar(window, True)
        self.status = tk.StringVar(window)
        self.counter = tk.StringVar(window)
        self.metrics = tuple(tk.StringVar(window, '——') for _ in range(3))
        self.waveform_status = tk.StringVar(window, '等待波形数据')

        window.title('智能声呐探鱼器 - 专业串口版')
        width = min(1130, window.winfo_screenwidth() * 94 // 100)
        height = min(1050, window.winfo_screenheight() * 88 // 100)
        window.geometry(f'{width}x{height}')
        window.configure(bg=SURFACE)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(0, weight=1)
        ttk.Style(window).configure('.', font=(FONT, 9))
        sidebar = self.build_sidebar()
        self.build_dashboard()
        window.update_idletasks()
        window.minsize(780, sidebar.winfo_reqheight() + 12)
        self.refresh_ports()
        self.render()
        self.timer = window.after(POLL_MS, self.poll)
        window.protocol('WM_DELETE_WINDOW', self.close)

    def build_sidebar(self):
        sidebar = tk.Frame(self.window, bg='white', highlightbackground=BORDER, highlightthickness=1)
        sidebar.grid(row=0, column=0, sticky='ns')
        sidebar.columnconfigure(0, minsize=294, weight=1)
        tk.Label(sidebar, text='SONAR SYSTEM', bg='white', fg=INK,
                 font=('Segoe UI', 12, 'bold')).grid(row=0, sticky='ew', padx=14, pady=(12, 6))
        tk.Frame(sidebar, bg=INK, height=2).grid(row=1, sticky='ew', padx=14)

        settings = self.section(sidebar, 2, '串口通信设置')
        settings.columnconfigure(1, weight=1)
        tk.Label(settings, text='串口', bg='white', fg=MUTED, font=(FONT, 9)).grid(row=2, column=0, sticky='w')
        self.port_box = ttk.Combobox(settings, state='readonly', width=9)
        self.port_box.grid(row=2, column=1, sticky='ew', pady=(4, 3))
        self.refresh_button = ttk.Button(settings, text='刷新', width=5, command=self.refresh_ports)
        self.refresh_button.grid(row=2, column=2, padx=(6, 0))
        self.baud = self.parameter(settings, 3, '波特率',
                                  ('9600', '19200', '38400', '57600', '115200', '230400', '460800', '921600'),
                                  '115200', state='normal')
        self.data_bits = self.parameter(settings, 4, '数据位', ('5', '6', '7', '8'), '8')
        self.stop_bits = self.parameter(settings, 5, '停止位', ('1', '1.5', '2'), '1')
        self.parity = self.parameter(settings, 6, '校验位', ('None', 'Odd', 'Even'), 'None')
        self.connect_button = self.button(settings, '打开串口连接', self.open_port)
        self.connect_button.grid(row=7, columnspan=3, sticky='ew', pady=(7, 3))
        self.close_button = self.button(settings, '关闭串口', self.close_port)
        self.close_button.grid(row=8, columnspan=3, sticky='ew', pady=(3, 7))
        tk.Frame(settings, bg=BORDER, height=1).grid(row=9, columnspan=3, sticky='ew')
        status_bar = tk.Frame(settings, bg='white')
        status_bar.grid(row=10, columnspan=3, sticky='ew', pady=(4, 0))
        status_bar.columnconfigure(0, weight=1)
        tk.Label(status_bar, textvariable=self.status, bg='white', fg=MUTED, font=(FONT, 8),
                 anchor='w', justify='left', wraplength=143).grid(row=0, column=0, sticky='ew')
        tk.Label(status_bar, textvariable=self.counter, bg='white', fg=MUTED,
                 font=(FONT, 8), justify='right', wraplength=105).grid(row=0, column=1, sticky='e')

        options = self.section(sidebar, 3, '接收选项')
        options.columnconfigure((0, 1), weight=1, uniform='option')
        for row, title, variable in ((2, '十六进制显示', self.hex_view), (3, '自动滚动', self.auto_scroll)):
            tk.Checkbutton(options, text=title, variable=variable, command=self.render, bg='white',
                           activebackground='white', fg=MUTED, font=(FONT, 9)).grid(
                row=row, columnspan=3, sticky='w', pady=(2, 0))
        self.button(options, '清空接收', self.clear_capture).grid(row=4, column=0, sticky='ew', padx=(0, 3), pady=(4, 0))
        self.save_button = self.button(options, '保存接收', self.save_capture)
        self.save_button.grid(row=4, column=1, sticky='ew', padx=(3, 0), pady=(4, 0))

        debug = self.section(sidebar, 4, '开发调试')
        debug.columnconfigure(0, weight=1)
        self.button(debug, '注入模拟波形', self.inject_waveform).grid(row=2, columnspan=3, sticky='ew', pady=(5, 0))
        return sidebar

    def build_dashboard(self):
        dashboard = tk.Frame(self.window, bg=SURFACE, padx=14, pady=14)
        dashboard.grid(row=0, column=1, sticky='nsew')
        dashboard.columnconfigure(0, weight=1)
        dashboard.rowconfigure(2, weight=1)

        panel = tk.Frame(dashboard, bg='white', highlightbackground=BORDER, highlightthickness=1)
        panel.grid(row=0, sticky='ew')
        panel.columnconfigure(0, weight=1)
        self.receive_title = tk.Label(panel, bg='#f8f8f8', fg=MUTED, font=(FONT, 9), anchor='w', padx=10, pady=5)
        self.receive_title.grid(row=0, columnspan=2, sticky='ew')
        tk.Frame(panel, bg=BORDER, height=1).grid(row=1, columnspan=2, sticky='ew')
        self.receive_box = tk.Text(panel, wrap='char', state='disabled', height=7, width=1, bd=0,
                                   bg='white', fg=INK, font=(FONT, 9), padx=8, pady=5, highlightthickness=0)
        self.receive_box.grid(row=2, column=0, sticky='ew')
        scrollbar = ttk.Scrollbar(panel, orient='vertical', command=self.receive_box.yview)
        scrollbar.grid(row=2, column=1, sticky='ns')
        self.receive_box.configure(yscrollcommand=scrollbar.set)

        cards = tk.Frame(dashboard, bg=SURFACE)
        cards.grid(row=1, sticky='ew', pady=13)
        cards.columnconfigure((0, 1, 2), weight=1, uniform='metric')
        for i, (name, unit, value) in enumerate(zip(
                ('目标深度 (Depth)', '目标大小 (Target Size)', '回波强度 (Signal)'), ('m', 'cm', 'ADC'), self.metrics)):
            card = tk.Frame(cards, bg='white', highlightbackground=BORDER, highlightthickness=1)
            card.grid(row=0, column=i, sticky='ew', padx=(0, 12 if i < 2 else 0))
            tk.Frame(card, bg=INK, width=3).pack(fill='y', side='left')
            content = tk.Frame(card, bg='white', padx=9, pady=10)
            content.pack(side='left', fill='both', expand=True)
            tk.Label(content, text=name, bg='white', fg=MUTED, font=(FONT, 8)).grid(row=0, columnspan=2, sticky='w')
            tk.Label(content, textvariable=value, bg='white', fg=INK, font=('Consolas', 16, 'bold')).grid(row=1, sticky='w')
            tk.Label(content, text=unit, bg='white', fg=MUTED, font=(FONT, 8)).grid(row=1, column=1, sticky='sw', padx=5, pady=3)

        plot = tk.Frame(dashboard, bg='white', highlightbackground=BORDER, highlightthickness=1)
        plot.grid(row=2, sticky='nsew')
        plot.columnconfigure(0, weight=1)
        plot.rowconfigure(1, weight=1)
        self.waveform_title = tk.Label(plot, textvariable=self.waveform_status, bg='white', fg=MUTED,
                                       anchor='w', padx=10, pady=5, font=(FONT, 9))
        self.waveform_title.grid(row=0, sticky='ew')
        self.canvas = tk.Canvas(plot, bg='white', bd=0, highlightthickness=0, width=1, height=1)
        self.canvas.grid(row=1, sticky='nsew')
        self.canvas.bind('<Configure>', self.draw_waveform)

    @staticmethod
    def section(parent, row, title):
        box = tk.Frame(parent, bg='white', padx=9, pady=7, highlightbackground=BORDER, highlightthickness=1)
        box.grid(row=row, sticky='ew', padx=14, pady=(10, 0))
        tk.Label(box, text=title, bg='white', fg=INK, font=(FONT, 9, 'bold')).grid(row=0, columnspan=3, sticky='w')
        tk.Frame(box, bg=INK, height=1).grid(row=1, columnspan=3, sticky='ew', pady=(3, 2))
        return box

    @staticmethod
    def parameter(parent, row, name, values, default, state='readonly'):
        tk.Label(parent, text=name, bg='white', fg=MUTED, font=(FONT, 9)).grid(row=row, column=0, sticky='w', padx=(0, 8))
        field = ttk.Combobox(parent, values=values, state=state, width=10)
        field.set(default)
        field.grid(row=row, column=1, columnspan=2, sticky='ew', pady=3)
        return field

    @staticmethod
    def button(parent, title, command):
        return tk.Button(parent, text=title, command=command, font=(FONT, 9, 'bold'), bg='white', fg=INK,
                         activebackground='#ededed', relief='solid', bd=1, pady=3)

    def refresh_ports(self):
        try:
            names = [item.device for item in sorted(list_ports.comports())]
        except OSError as error:
            names = []
            status = f'刷新串口失败 · {error}'
        else:
            status = '等待连接' if names else '未发现串口'
        previous = self.port_box.get()
        self.port_box.configure(values=names)
        self.port_box.set(previous if previous in names else next(iter(names), ''))
        self.set_connected(False)
        self.status.set(status)

    def close_port(self):
        if self.port is None:
            return
        self.read_available()
        if self.port is not None:
            self.disconnect('已断开')

    def open_port(self):
        if self.port is not None:
            return
        name = self.port_box.get()
        if not name:
            self.status.set('请选择串口')
            return
        try:
            baud = int(self.baud.get())
            if baud <= 0:
                raise ValueError('波特率应为正整数')
        except ValueError:
            self.status.set('请输入有效的整数波特率')
            return
        try:
            self.port = Serial(name, baud, bytesize=int(self.data_bits.get()),
                               stopbits=float(self.stop_bits.get()), parity=self.parity.get()[0], timeout=0)
        except (OSError, ValueError) as error:
            self.status.set(f'打开 {name} 失败 · {error}')
            return
        self.clear_capture()
        self.set_connected(True)
        self.status.set(f'已连接 {name} · {baud} bps')

    def set_connected(self, connected):
        for field in (self.port_box, self.data_bits, self.stop_bits, self.parity):
            field.configure(state='disabled' if connected else 'readonly')
        self.baud.configure(state='disabled' if connected else 'normal')
        self.refresh_button.configure(state='disabled' if connected else 'normal')
        self.connect_button.configure(state='disabled' if connected or not self.port_box.get() else 'normal')
        self.close_button.configure(state='normal' if connected else 'disabled')

    def disconnect(self, status):
        port, self.port = self.port, None
        try:
            port.close()
        except OSError as error:
            status = f'{status} · 释放串口失败：{error}'
        self.set_connected(False)
        self.status.set(status)
        self.render()

    def read_available(self):
        try:
            data = self.port.read(min(self.port.in_waiting, BUFFER_SIZE))
        except OSError as error:
            self.disconnect(f'接收失败 · {error}')
            return
        if data:
            self.total += len(data)
            self.received.extend(data)
            del self.received[:-BUFFER_SIZE]
            self.update_echo_metrics(data)
            self.render()

    def poll(self):
        self.timer = self.window.after(POLL_MS, self.poll)
        if self.port is not None:
            self.read_available()

    def render(self):
        data = self.received
        if self.hex_view.get():
            mode = 'HEX'
            text = '\n'.join(data[i:i + 16].hex(' ').upper() for i in range(0, len(data), 16))
        else:
            mode = 'UTF-8'
            start = 0
            if self.total > BUFFER_SIZE:
                while start < min(3, len(data)) and 0x80 <= data[start] < 0xC0:
                    start += 1
            decoder = codecs.getincrementaldecoder('utf-8')('replace')
            text = decoder.decode(data[start:], final=self.port is None)
            text = text.replace('\r\n', '\n').replace('\r', '\n').translate(CONTROL_CHARS)
        self.receive_title.configure(text=f'接收数据  /  {mode}')
        top = self.receive_box.yview()[0]
        self.receive_box.configure(state='normal')
        self.receive_box.replace('1.0', 'end', text)
        self.receive_box.configure(state='disabled')
        if self.auto_scroll.get():
            self.receive_box.see('end')
        else:
            self.receive_box.yview_moveto(top)
        suffix = ' · 缓冲 64 KiB' if self.total > BUFFER_SIZE else ''
        self.counter.set(f'已收 {self.total:,} B{suffix}')
        self.save_button.configure(state='normal' if data else 'disabled')

    def clear_capture(self):
        self.received.clear()
        self.total = 0
        self.log_tail = b''
        self.frame = None
        self.best_echo = None
        self.set_metrics()
        self.clear_waveform('等待波形数据')
        self.render()

    def set_metrics(self, depth='——', size='——', signal='——'):
        for field, value in zip(self.metrics, (depth, size, signal)):
            field.set(value)

    def update_echo_metrics(self, data):
        lines = (self.log_tail + data).split(b'\n')
        self.log_tail = lines.pop()[-1024:]
        for line in lines:
            text = line.decode('utf-8', errors='replace').rstrip('\r')
            analysis = ANALYSIS.fullmatch(text)
            if analysis:
                self.frame = int(analysis[1])
                self.best_echo = None
                self.set_metrics()
                self.clear_waveform(f'串口回波摘要 · 帧 {self.frame} · 等待原始波形')
                continue
            candidate = CANDIDATE.fullmatch(text)
            if candidate:
                frame, distance_mm, peak = map(int, candidate.groups())
                if frame != self.frame:
                    self.frame = frame
                    self.best_echo = None
                self.clear_waveform(f'串口回波摘要 · 帧 {frame} · 等待原始波形')
                if self.best_echo is None or peak > self.best_echo[1]:
                    self.best_echo = (distance_mm, peak)
                best_distance, best_peak = self.best_echo
                self.set_metrics(depth=f'{best_distance / 1000:.3f}', signal=str(best_peak))

    def clear_waveform(self, status):
        self.waveform_status.set(status)
        if self.waveform:
            self.waveform = ()
            self.draw_waveform()

    def inject_waveform(self):
        time_ms = [6.825 * i / 399 for i in range(400)]
        self.waveform = tuple(148 + 16 * sin(t * 37) + 8 * sin(t * 119)
                              + 750 * exp(-((t - 0.23) / 0.09) ** 2)
                              + 2520 * exp(-((t - 1.67) / 0.13) ** 2)
                              + 580 * exp(-((t - 3.4) / 0.20) ** 2) for t in time_ms)
        self.waveform_status.set('回波波形 · 模拟数据')
        self.set_metrics(depth='1.250', size='18', signal=str(round(max(self.waveform))))
        self.draw_waveform()

    def draw_waveform(self, _event=None):
        canvas = self.canvas
        canvas.delete('all')
        if not self.waveform or canvas.winfo_width() < 130 or canvas.winfo_height() < 100:
            return
        left, top = 52, 26
        right, bottom = canvas.winfo_width() - 20, canvas.winfo_height() - 38
        for adc in (0, 1024, 2048, 3072, 4095):
            y = bottom - adc / 4095 * (bottom - top)
            canvas.create_line(left, y, right, y, fill='#e1e1e1')
            canvas.create_text(left - 5, y, anchor='e', text=str(adc), fill=MUTED, font=(FONT, 8))
        for ms in range(7):
            x = left + ms / 6.825 * (right - left)
            canvas.create_line(x, top, x, bottom, fill='#e1e1e1')
            canvas.create_text(x, bottom + 4, anchor='n', text=str(ms), fill=MUTED, font=(FONT, 8))
        canvas.create_rectangle(left, top, right, bottom, outline=BORDER)
        canvas.create_text(left - 5, 7, anchor='e', text='ADC', fill=MUTED, font=(FONT, 8))
        canvas.create_text((left + right) / 2, bottom + 22, text='时间 (ms)', fill=MUTED, font=(FONT, 8))
        coordinates = []
        for index, adc in enumerate(self.waveform):
            x = left + index / (len(self.waveform) - 1) * (right - left)
            y = bottom - adc / 4095 * (bottom - top)
            coordinates.extend((x, y))
        canvas.create_line(coordinates, fill='#172e44', width=2, tags=('echo',))

    def save_capture(self):
        snapshot = bytes(self.received)
        filename = filedialog.asksaveasfilename(parent=self.window, title='保存接收数据',
                                                initialfile='serial-receive.bin', defaultextension='.bin',
                                                filetypes=(('原始字节', '*.bin'), ('文本文件', '*.txt')))
        if filename:
            try:
                Path(filename).write_bytes(snapshot)
            except OSError as error:
                messagebox.showerror('保存失败', str(error), parent=self.window)

    def close(self):
        self.window.after_cancel(self.timer)
        if self.port is not None:
            self.disconnect('已断开')
        self.window.destroy()


def main():
    window = tk.Tk()
    SerialAssistant(window)
    window.mainloop()


if __name__ == '__main__':
    main()
