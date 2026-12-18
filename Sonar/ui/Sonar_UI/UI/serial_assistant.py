"""sonar_ui V1：实时串口、原始 ADC 波形、测深和触发模式。"""
from collections import deque
from dataclasses import replace
import tkinter as tk
from tkinter import messagebox, ttk, simpledialog
from time import monotonic

from sonar_control import GET_CONFIG, REPLY, SET_PROFILE, HPF_BANDS, decode_reply, get_config, set_profile
from sonar_depth import DepthSettings, NEAR_SETTINGS, BUCKET_SETTINGS, AUTO_SETTINGS
from sonar_echo import find_echoes
from sonar_capture import CaptureWindow
from sonar_size import SizeTracker, supported, low_pool
from sonar_stream import FrameStream, open_serial, SerialReader, serial_ports
from sonar_temperature import compensate
from sonar_v1 import waterfall_demo
from sonar_waveform import draw_waveform
from sonar_waterfall import COLS, Waterfall
from sonar_control import SET_TRIGGER, set_trigger, SET_MODE, set_mode, SET_RATE, set_rate
from sonar_depth import BOTTOM_BANDS, CUSTOM, SHALLOW, DEEP, frame_mode, mode_settings

RATES = (600000, 500000, 300000, 150000, 60000, 30000, 15000, 10000)

POLL_MS = 15
FONT = 'Microsoft YaHei UI'
INK = '#152939'
MUTED = '#516473'
BG = '#f1f4f6'
LINE = '#ccd6de'
SETTINGS = {
    'sound_speed': '备用声速 (m/s)', 'blanking_us': '振铃屏蔽 (µs)', 'delay_us': '等效延迟 (µs)',
    'mask_cm': '近场屏蔽 (cm，0 关闭)',
    'search_start_us': '搜索起点 (µs)', 'search_end_us': '搜索终点 (µs)', 'threshold': '回波门限 (ADC)',
    'min_echo_us': '最短波包 (µs)', 'baseline_us': '基线窗口 (µs)', 'ambiguity_ratio': '候选强度比 (0–1)',
}


class SerialAssistant:
    def __init__(self, window):
        self.window = window
        self.port = self.frame = self.result = None
        self.stream = FrameStream()
        self.capture = None
        self.size_enabled = tk.BooleanVar(window, False)
        self.size_text = tk.StringVar(window, '仅限原采集参数 · 鱼距 30–40 cm')
        self.size_tracker = None
        self.last_size = ''
        self.scan = None
        self.waveform_cleared = False
        self.settings = AUTO_SETTINGS
        self.simulated = False
        self.demo_defaults = False
        self.auto_detect = tk.BooleanVar(window, True)
        self.terrain = tk.BooleanVar(window, True)
        self.adaptive = tk.BooleanVar(window, True)
        self.auto_range = tk.BooleanVar(window, False)
        self.history = Waterfall()
        self.arrivals = deque(maxlen=51)
        self.draws = deque(maxlen=51)
        self.active_mode = CUSTOM
        self.mode_flag = tk.IntVar(window, CUSTOM)
        self.mode_settings = {}
        self.mode_request = None
        self.control_sequence = 0
        self.control_pending = None
        self.status = tk.StringVar(window)
        self.stats = tk.StringVar(window)
        self.source = tk.StringVar(window, '等待数据')
        self.depth = tk.StringVar(window, '—')
        self.frame_info = tk.StringVar(window)
        self.detection = tk.StringVar(window, '等待有效帧')
        window.title('SONAR SYSTEM · 水深与声纳瀑布图')
        window.geometry('1120x760')
        window.minsize(800, 560)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(0, weight=1)
        window.configure(bg=BG)
        ttk.Style(window).configure('.', font=(FONT, 9))
        left = ttk.Frame(window, padding=12)
        left.grid(row=0, column=0, sticky='ns')
        ttk.Label(left, text='SONAR SYSTEM', font=('Segoe UI', 14, 'bold')).pack(anchor='w', pady=(0, 10))
        serial = self.section(left, '串口连接 · 8N1')
        line = ttk.Frame(serial)
        line.pack(fill='x')
        self.port_box = ttk.Combobox(line, state='readonly', width=9)
        self.port_box.pack(side='left', fill='x', expand=True)
        self.baud = ttk.Combobox(line, state='readonly', width=8, values=('921600', '115200'))
        self.baud.current(0)
        self.baud.pack(side='right')
        self.refresh_button = self.button(serial, '刷新串口', self.refresh_ports)
        self.open_button = self.button(serial, '打开串口', self.open_port)
        self.close_button = self.button(serial, '关闭串口', self.close_port)
        tools = self.section(left, '参数与调试')
        self.button(tools, '调整测深参数', self.edit_settings)
        self.demo_button = self.button(tools, '模拟波形与瀑布图', self.demo)
        control = self.section(left, '设备控制 · sonar_ui2')
        ttk.Label(control,text='触发模式（选择后点击切换）').pack(anchor='w')
        self.trigger_choice = ttk.Combobox(control,state='readonly',width=16,
            values=('双频交替 100 / 600 kHz','100 kHz 单频','600 kHz 单频'))
        self.trigger_choice.current(2)
        self.trigger_choice.pack(fill='x')
        self.trigger_button = ttk.Button(control,text='切换触发模式',command=self.change_trigger)
        self.trigger_button.pack(fill='x',pady=(3,0))
        self.trigger_status = tk.StringVar(window,'等待设备回报')
        ttk.Label(control,textvariable=self.trigger_status,foreground='#00675f').pack(anchor='w',pady=(2,6))
        rate_line = ttk.Frame(control)
        rate_line.pack(fill='x')
        self.rate_choice = ttk.Combobox(rate_line, width=14, state='readonly',
            values=[f'{r//1000}k · 约{3072000/r:.0f} m' for r in RATES])
        self.rate_choice.set('跟随测深模式')
        self.rate_choice.bind('<<ComboboxSelected>>', lambda _: self.refresh_buttons())
        self.rate_choice.pack(side='left', expand=True, fill='x')
        self.rate_button = ttk.Button(rate_line, text='调试量程', width=9, command=self.change_rate)
        self.rate_button.pack(side='right')
        ttk.Label(control, text='换能器激发频率 (Hz)').pack(anchor='w')
        self.tx_frequency = ttk.Combobox(control, values=('100000', '600000'), width=16)
        self.tx_frequency.set('100000')
        self.tx_frequency.pack(fill='x')
        ttk.Label(control, text='接收滤波模式').pack(anchor='w', pady=(5, 0))
        self.rx_mode = ttk.Combobox(control, state='readonly', values=('带通', '高通'), width=16)
        self.rx_mode.current(1)
        self.rx_mode.pack(fill='x')
        self.rx_label = ttk.Label(control)
        self.rx_label.pack(anchor='w', pady=(5, 0))
        self.rx_frequency = ttk.Combobox(control, width=16)
        self.rx_frequency.pack(fill='x')
        self.profile = None
        self.tx_frequency.bind('<<ComboboxSelected>>', self.select_probe)
        self.tx_frequency.bind('<FocusOut>', self.sync_typed_probe)
        self.rx_mode.bind('<<ComboboxSelected>>', self.select_filter)
        self.select_probe()
        self.apply_config_button = ttk.Button(control, text='应用配置', command=self.apply_device_config)
        self.apply_config_button.pack(fill='x', pady=(5, 0))
        self.read_config_button = ttk.Button(control, text='读取设备配置', command=self.read_device_config)
        self.read_config_button.pack(fill='x', pady=(4, 0))

        right = tk.Frame(window, bg=BG, padx=12, pady=12)
        right.grid(row=0, column=1, sticky='nsew')
        right.rowconfigure(2, weight=1, minsize=282)
        right.columnconfigure(0, weight=1)
        header = tk.Frame(right, bg='white', padx=13, pady=8)
        header.grid(row=0, sticky='ew', pady=(0, 8))
        actions = ttk.Frame(header)
        actions.grid(row=0, column=2, rowspan=2, sticky='e')
        header.columnconfigure(2, weight=1)
        ttk.Checkbutton(actions, text='平滑地形', variable=self.terrain,
                        command=lambda: self.history.draw(self.water, self.terrain.get())).pack(anchor='w')
        ttk.Checkbutton(actions, text='自适应增益', variable=self.adaptive, command=self.recalculate).pack(anchor='w')
        self.range_toggle = ttk.Checkbutton(actions, text='调试自动量程', variable=self.auto_range)
        self.range_toggle.pack(anchor='w')
        ttk.Button(actions, text='自动标定', command=self.calibrate).pack(fill='x')
        tk.Label(header, text='本帧水深 · 距换能器', font=(FONT, 9), fg=MUTED, bg='white').grid(row=0, sticky='w')
        tk.Label(header, textvariable=self.depth, font=('Segoe UI', 26, 'bold'), fg=INK, bg='white').grid(row=1, sticky='w')
        tk.Label(header, textvariable=self.detection, font=(FONT, 10), fg=INK, bg='white').grid(row=0, column=1, sticky='w', padx=20)
        tk.Label(header, textvariable=self.frame_info, font=(FONT, 9), fg=MUTED, bg='white', justify='left').grid(row=1, column=1, sticky='w', padx=20)
        size_bar = ttk.Frame(header)
        size_bar.grid(row=2, columnspan=3, sticky='ew', pady=(4,0))
        ttk.Button(size_bar,text='数据采集',command=self.open_capture).pack(side='right')
        ttk.Checkbutton(size_bar, text='44 cm 池 · 鲫鱼体长试标', variable=self.size_enabled,
                        command=self.reset_size).pack(side='left')
        ttk.Label(size_bar, textvariable=self.size_text, foreground='#00675f').pack(side='left', padx=8)
        title = tk.Frame(right, bg=BG)
        title.grid(row=1, sticky='ew', pady=(0, 4))
        tk.Label(title, text='原始 ADC 波形', font=(FONT, 11, 'bold'), fg=INK, bg=BG).pack(side='left')
        ttk.Button(title, text='清除波形图', command=self.clear_waveform).pack(side='right', padx=(8, 0))
        self.mode_buttons = []
        for value, label in ((DEEP, '深水 0.6–100 m'), (SHALLOW, '浅水 0–0.6 m')):
            button = ttk.Radiobutton(title, text=label, style='Toolbutton', variable=self.mode_flag,
                                     value=value, command=lambda m=value: self.change_mode(m))
            button.pack(side='right', padx=4)
            self.mode_buttons.append(button)
        tk.Label(title, textvariable=self.source, font=(FONT, 9), fg=MUTED, bg=BG).pack(side='right')
        self.plots = tk.PanedWindow(right, orient=tk.VERTICAL, bg='#b9cdd9', bd=0,
                                    sashwidth=12, sashcursor='sb_v_double_arrow',
                                    showhandle=True, handlesize=8, handlepad=24,
                                    opaqueresize=True)
        self.plots.grid(row=2, sticky='nsew')
        self.canvas = tk.Canvas(self.plots, bg='white', highlightbackground=LINE,
                                highlightthickness=1, width=1, height=198)
        self.water = tk.Canvas(self.plots, bg='#051127', highlightthickness=0, height=300, width=1)
        self.plots.add(self.canvas, minsize=130, stretch='always')
        self.plots.add(self.water, minsize=140, stretch='always')
        self.plots.bind('<Double-Button-1>', self.reset_plot_split)
        self.canvas.bind('<Configure>', self.draw)
        self.water.bind('<Configure>', lambda _: self.history.draw(self.water, self.terrain.get()))
        tk.Label(right, textvariable=self.status, anchor='w', font=(FONT, 9), fg=INK, bg=BG).grid(row=4, sticky='ew', pady=(6, 0))
        tk.Label(right, textvariable=self.stats, anchor='w', font=(FONT, 9), fg=MUTED, bg=BG).grid(row=5, sticky='ew')
        self.refresh_ports()
        self.refresh_stats()
        self.timer = window.after(POLL_MS, self.poll)
        window.protocol('WM_DELETE_WINDOW', self.close)

    def reset_plot_split(self, event):
        if self.plots.identify(event.x, event.y):
            available = self.plots.winfo_height() - int(self.plots.cget('sashwidth'))
            self.plots.sash_place(0, 0, round(available * .4))
            return 'break'

    @staticmethod
    def section(parent, title):
        box = ttk.LabelFrame(parent, text=title, padding=(6, 3))
        box.pack(fill='x', pady=(0, 4))
        return box

    @staticmethod
    def button(parent, label, command):
        widget = ttk.Button(parent, text=label, command=command)
        widget.pack(fill='x', pady=(2, 0))
        return widget

    def refresh_buttons(self):
        live = self.port is not None
        self.port_box.configure(state='disabled' if live else 'readonly')
        self.baud.configure(state='disabled' if live else 'readonly')
        for button, enabled in ((self.refresh_button, not live), (self.open_button, not live and bool(self.port_box.get())),
                                (self.close_button, live), (self.demo_button, not live)):
            button.configure(state='normal' if enabled else 'disabled')
        control_enabled = live and self.control_pending is None
        state = 'normal' if control_enabled else 'disabled'
        self.tx_frequency.configure(state=state if self.active_mode == CUSTOM else 'disabled')
        manual = control_enabled and self.active_mode != SHALLOW
        self.rx_mode.configure(state='readonly' if manual else 'disabled')
        self.rx_frequency.configure(state=('readonly' if self.rx_mode.current()==1 else 'normal')
                                    if manual else 'disabled')
        # 选中态由 mode_flag 控制。逐帧重写 pressed 会取消鼠标按下与松开之间的点击。
        for button in self.mode_buttons:
            if button.instate(['disabled']) == control_enabled:
                button.state(['!disabled' if control_enabled else 'disabled'])
        self.apply_config_button.configure(state='normal' if manual else 'disabled')
        self.rate_button.configure(state=state if self.rate_choice.current() >= 0 else 'disabled')
        self.range_toggle.configure(state=state if self.active_mode == CUSTOM else 'disabled')
        self.rate_choice.configure(state='readonly' if control_enabled else 'disabled')
        self.read_config_button.configure(state=state)
        self.trigger_button.configure(state=state)
        self.trigger_choice.configure(state='readonly' if self.control_pending is None else 'disabled')

    def change_trigger(self):
        choice = self.trigger_choice.current()+1
        self.send_control(SET_TRIGGER, set_trigger(self.control_sequence, choice))

    def refresh_ports(self):
        try:
            names = serial_ports()
        except OSError as error:
            self.status.set(f'刷新串口失败：{error}')
            return
        current = self.port_box.get()
        self.port_box.configure(values=names)
        self.port_box.set(current if current in names else next(iter(names), ''))
        self.status.set('等待连接' if names else '未发现串口，可使用模拟帧')
        self.refresh_buttons()

    def open_port(self):
        try:
            self.port = open_serial(self.port_box.get(), int(self.baud.get()))
        except (OSError, ValueError) as error:
            self.status.set(f'打开串口失败：{error}')
            return
        self.reader = SerialReader(self.port)
        self.profile = None
        self.reset_stream('串口实时')
        self.status.set(f'已连接 {self.port.port} · {self.baud.get()} / 8N1 · 等待声纳数据帧')
        self.refresh_buttons()

    def reset_stream(self, source, simulated=False):
        if self.active_mode != CUSTOM:
            self.settings = self.mode_settings.get(CUSTOM, AUTO_SETTINGS)
        self.active_mode = CUSTOM
        self.mode_flag.set(CUSTOM)
        self.mode_request = None
        self.mode_settings.clear()
        self.simulated = self.demo_defaults = simulated
        self.arrivals.clear()
        self.draws.clear()
        self.waveform_cleared = False
        self.stream = FrameStream()
        self.source.set(source)
        self.show_frame(None)
        self.refresh_stats()

    def close_port(self, status='已断开'):
        if self.capture is not None:
            self.capture.stop()
        self.auto_range.set(False)
        self.control_pending = None
        if self.port is not None:
            self.reader.close()
            port, self.port = self.port, None
            try:
                port.close()
            except OSError as error:
                status += f'；释放串口失败：{error}'
        self.trigger_status.set('等待设备回报')
        self.status.set(status)
        self.refresh_buttons()

    def poll(self):
        self.timer = self.window.after(POLL_MS, self.poll)
        if self.port is None:
            return
        try:
            frames = self.reader.drain(self.stream)
        except OSError as error:
            self.close_port(f'接收失败：{error}')
            return
        for index, frame in enumerate(frames):
            self.accept_frame(frame, redraw=index == len(frames)-1)
        while self.stream.control_frames:
            self.accept_control_reply(self.stream.control_frames.pop(0))
        if self.control_pending and monotonic() >= self.control_pending[2]:
            if self.control_pending[1] == SET_RATE:
                self.auto_range.set(False)
            self.control_pending = None
            self.mode_request = None
            self.mode_flag.set(self.active_mode)
            self.status.set('设备配置应答超时；请确认已连接 sonar_ui2')
            self.refresh_buttons()
        self.refresh_stats()

    def send_control(self, request, packet):
        if self.port is None or self.control_pending is not None:
            return
        try:
            if self.port.write(packet) != len(packet):
                raise OSError('控制帧未完整写入串口')
        except OSError as error:
            self.status.set(f'发送配置命令失败：{error}')
            return
        self.control_pending = (self.control_sequence, request, monotonic() + 3.5)
        self.control_sequence = (self.control_sequence + 1) & 0xFFFF
        self.status.set('等待单片机应用配置…')
        self.refresh_buttons()

    def change_mode(self, mode):
        self.auto_range.set(False)
        self.send_control(SET_MODE, set_mode(self.control_sequence, mode))
        if self.control_pending and self.control_pending[1] == SET_MODE:
            self.mode_request = mode
            self.status.set('正在切换收发和采集窗口，等待设备确认…')
        else:
            self.mode_flag.set(self.active_mode)

    def change_rate(self):
        self.auto_range.set(False)
        if self.rate_choice.current() >= 0:
            self.send_control(SET_RATE, set_rate(self.control_sequence, RATES[self.rate_choice.current()]))

    def follow_range(self, frame):
        if not self.port or not self.auto_range.get() or self.control_pending:
            return
        # 仅在连续有效水底出现后改变采样率。留出余量，防止档位间反复跳变。
        times = self.history.times
        if len(times) < 12 or frame.rate not in RATES:
            return
        i = RATES.index(frame.rate)
        end = max(list(times)[-12:])
        fraction = end * frame.rate / (len(frame.samples) * 1e6)
        if fraction > 0.84 and i+1 < len(RATES):
            i += 1
        elif i and end * RATES[i-1] < 0.65 * len(frame.samples) * 1e6:
            i -= 1
        else:
            return
        self.rate_choice.current(i)
        self.send_control(SET_RATE, set_rate(self.control_sequence, RATES[i]))
        self.history.times.clear()

    def sync_typed_probe(self, event=None):
        if self.tx_frequency.get() in ('100000', '600000') and self.tx_frequency.get() != self.last_probe:
            self.select_probe()

    def select_probe(self, event=None):
        self.rx_mode.current(0 if self.tx_frequency.get() == '100000' else 1)
        self.select_filter()

    def select_filter(self, event=None):
        self.last_probe = self.tx_frequency.get()
        high = self.rx_mode.current() == 1
        self.rx_label.configure(text='高通档位 (kHz)' if high else '带通中心 (Hz)')
        self.rx_frequency.configure(values=[str(f//1000) for f in HPF_BANDS] if high else (),
                                    state='readonly' if high else 'normal')
        tx = self.tx_frequency.get()
        self.rx_frequency.set(('50' if tx == '100000' else '400') if high else tx)

    def apply_device_config(self):
        try:
            tx = int(self.tx_frequency.get())
            mode = self.rx_mode.current()
            rx = int(self.rx_frequency.get()) * (1000 if mode == 1 else 1)
            packet = set_profile(self.control_sequence, tx, mode, rx)
        except ValueError as error:
            messagebox.showerror('参数无效', str(error), parent=self.window)
            return
        self.send_control(SET_PROFILE, packet)

    def read_device_config(self):
        self.send_control(GET_CONFIG, get_config(self.control_sequence))

    def accept_control_reply(self, frame):
        try:
            request, status, tx_hz, mode, rx_hz = decode_reply(frame)
        except ValueError:
            return
        pending = self.control_pending
        if frame.kind != REPLY or pending is None or frame.sequence != pending[0] or request != pending[1]:
            return
        self.control_pending = None
        if request == SET_TRIGGER:
            if status:
                self.status.set('设备不支持触发切换，请升级 sonar_ui2 固件' if status==5 else f'切换触发失败，状态码 {status}')
                self.refresh_buttons()
                return
            self.history = Waterfall()
            self.show_frame(None)
            self.trigger_status.set('已应答，等待带频率标记的帧')
        if request == SET_MODE:
            self.mode_request = None
            self.mode_flag.set(self.active_mode)
            if status == 0:
                self.auto_detect.set(True)
                self.history = Waterfall()
                self.show_frame(None)
        if request == SET_RATE:
            if status:
                self.auto_range.set(False)
            self.status.set('采样率设置成功，以后续帧头为准' if status == 0 else f'切换量程失败，状态码 {status}')
            self.refresh_buttons()
            return
        if status == 0 and mode in (0, 1):
            self.tx_frequency.set(str(tx_hz))
            self.rx_mode.current(mode)
            self.select_filter()
            self.rx_frequency.set(str(rx_hz//1000 if mode else rx_hz))
            profile = (tx_hz, mode, rx_hz)
            if profile != self.profile:
                if request == SET_PROFILE or (request != SET_MODE and self.profile is not None):
                    self.settings = replace(self.settings, delay_us=0)
                self.history = Waterfall()
                self.profile = profile
                self.show_frame(None)
            rx_text = f'高通 {rx_hz//1000} kHz 档' if mode else f'带通中心 {rx_hz} Hz'
            self.status.set(f'配置快照 · 激发 {tx_hz} Hz · {rx_text}')
        else:
            hint = '，请升级 sonar_ui2 固件' if request in (SET_MODE, SET_PROFILE) and status == 5 else ''
            self.status.set(f'设备配置失败，状态码 {status}{hint}')
        self.refresh_buttons()

    def open_capture(self):
        if self.capture is None:
            self.capture = CaptureWindow(self)
        else:
            self.capture.deiconify()
            self.capture.lift()

    def reset_size(self):
        self.last_size = ''
        self.size_tracker = None
        if not self.size_enabled.get():
            self.size_text.set('仅限原采集参数 · 鱼距 30–40 cm')
            return
        try:
            self.size_tracker = SizeTracker()
        except (OSError, ValueError, KeyError, TypeError):
            self.size_text.set('体长模板不可用，请检查 fish_20_25.json')
            return
        self.size_text.set('等待连续 5 帧 · 仅作相似度参考')

    def update_size(self, frame):
        if self.size_tracker is None:
            return
        if self.simulated or not (supported(frame) or low_pool(frame)):
            self.size_tracker.rows.clear()
            self.last_size = ''
            self.size_text.set('不适用 · 需要浅水单频标定配置')
            return
        row, hit = self.size_tracker.update(frame)
        if low_pool(frame):
            self.last_size = ''
            state = (f'双峰候选 {row.depth_cm:.1f} cm' if row else
                     f'连续双峰 {len(self.size_tracker.rows)}/5')
            self.size_text.set(f'100 kHz · {state} · 体长未标定')
            return
        if hit:
            self.last_size = f'上次匹配 #{frame.frame_id} · 疑似 20–25 cm'
            self.size_text.set(f'疑似 20–25 cm · 距 {row.depth_cm:.1f} cm · 峰 {row.peak_adc:.0f} ADC'
                               f' · 半高宽 {row.width_cm:.2f} cm · 积分 {row.energy/1e6:.2f} M')
        else:
            self.size_text.set('体长未定  ' + self.last_size)

    def accept_frame(self, frame, redraw=True):
        if self.port is not None and self.capture is not None:
            self.capture.feed(frame)
        self.update_size(frame)
        if self.port is not None:
            self.arrivals.append(monotonic())
            if redraw:
                self.draws.append(monotonic())
        self.waveform_cleared = False
        self.show_frame(frame, redraw)

    def refresh_stats(self):
        stream = self.stream
        p = stream.parser
        rate = ''
        if self.port is not None:
            now = monotonic()
            def fps(times):
                if len(times) < 2 or now-times[-1] > 1:
                    return 0.0
                return (len(times)-1) / max(.1, times[-1]-times[0])
            rate = f'有效 {fps(self.arrivals):.1f} · 绘图 {fps(self.draws):.1f} 帧/秒   '
        self.stats.set(rate + f'输入 {stream.total:,} B   有效帧 {stream.valid}   缺失帧号 {stream.gaps}   '
                       f'CRC 错误 {p.bad_crc}   无效头 {p.bad_header}   跳过 {p.skipped} B   待解析 {len(p.buffer)} B')

    def calibrate(self):
        if len(self.history.times) < 21 or self.simulated:
            self.status.set('请使用实测或录波，固定探头并等待连续 21 帧有效测深')
            return
        # 输入参考值时串口仍可能更新，保留点击时的测量窗口。
        from copy import copy
        snapshot = copy(self.history)
        snapshot.times = self.history.times.copy()
        cm = simpledialog.askfloat('自动标定', '请输入探头发射面到反射面的实测距离（厘米）',
                                   parent=self.window, minvalue=0.01)
        if cm is None:
            return
        if snapshot.scale != self.history.scale:
            self.status.set('量程或参数已改变，请重新标定')
            return
        try:
            delay = snapshot.calibrated_delay(cm / 100)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.settings = replace(self.settings, delay_us=delay)
        self.recalculate()
        self.status.set(f'已用 21 帧标定等效延迟 {delay:.2f} µs，本次运行有效；请用另一距离复核')

    def recalculate(self):
        self.history = Waterfall()
        self.show_frame(self.frame)

    def show_frame(self, frame, redraw=True):
        self.frame = frame
        if frame is None:
            self.reset_size()
        envelope = []
        settings = DepthSettings() if self.demo_defaults else self.settings
        if frame:
            mode = frame_mode(frame)
            if mode != self.active_mode:
                self.mode_settings[self.active_mode] = self.settings
                self.settings = self.mode_settings.get(mode) or mode_settings(
                    mode, replace(AUTO_SETTINGS, sound_speed=settings.sound_speed))
                self.active_mode = mode
                if mode != CUSTOM:
                    self.auto_range.set(False)
                    self.auto_detect.set(True)
                    self.rate_choice.set(f'{frame.rate//1000}k · {len(frame.samples)} 点')
                    if self.port and (self.profile is None or self.profile[0] != 600000):
                        self.tx_frequency.set('600000')
                        self.select_probe()
                elif len(frame.samples) == 1024:
                    self.rate_choice.set('旧版 1024 点')
                elif frame.rate in RATES:
                    self.rate_choice.current(RATES.index(frame.rate))
                settings = self.settings
                self.history = Waterfall()
            base_settings = settings
            settings = compensate(settings, frame)
            if self.mode_request is None and self.mode_flag.get() != mode:
                self.mode_flag.set(mode)
            if mode != CUSTOM:
                # 窗口上界按实时标定换算，留半个采样间隔给边界量化。
                end = settings.delay_us + 2e6*BOTTOM_BANDS[mode][1]/settings.sound_speed
                settings = replace(settings, search_end_us=max(settings.search_start_us+1,
                                   settings.blanking_us+1, end + .5e6/frame.rate + 1e-6))
        self.scan = find_echoes(frame, settings, envelope=envelope, skip_initial=True, adaptive=self.auto_detect.get()) if frame else None
        summary = self.history.add(frame, settings, self.scan, envelope, self.adaptive.get(), base_settings) if frame else ''
        self.result = self.history.result if frame else None
        self.depth.set(f'{self.result.depth_m:.3f} m' if self.result and self.result.depth_m is not None else '—')
        status = self.result.status if self.result else '等待有效帧'
        if self.result and self.result.confidence:
            status += f' · 置信度{self.result.confidence}'
        self.detection.set(status)
        name = ('调试', '浅水', '深水')[self.active_mode]
        info = f'{name} · 帧 {frame.frame_id} · {frame.rate:,} S/s · {len(frame.samples)} 点' if frame else ''
        if frame and len(frame.samples) == 1024:
            info += ' · 旧版数据，请切换浅水或深水' if self.port else ' · 旧版录波'
        if frame and self.active_mode in (SHALLOW, DEEP):
            # 只统计真实测底结果，地形补画不计入。
            recent = list(self.history.bottoms)[-25:]
            valid = sum(d is not None for d in recent)
            info += f' · 测底 {valid}/{len(recent)}'
            if len(recent) >= 10 and valid < .7*len(recent):
                info += ' · 建议减速或检查量程'
        if frame and frame.raw:
            version = frame.raw[2]
            label = {3:'双频交替',4:'双频交替',6:'双频交替',7:'双频交替',
                     8:'100 kHz 单频',9:'600 kHz 单频'}.get(version)
            if frame.carrier_hz:
                label += f' · {frame.carrier_hz//1000} kHz'
            if label:
                self.trigger_status.set('当前 · '+label)
                info += ' · '+label
            else:
                self.trigger_status.set('当前帧无载频标记')
            if label and self.port:
                hz = frame.carrier_hz or (100000 if version==8 else 600000)
                if self.tx_frequency.get()!=str(hz):
                    self.tx_frequency.set(str(hz))
                    self.select_probe()
                    if hz==100000:self.rx_frequency.set('97490')
                    self.refresh_buttons()
        if self.result and self.result.front is not None:
            info += f'\n回波前沿：{frame.time_us(self.result.front):.2f} µs（未扣等效延迟）'
        if frame:
            info += '\n' + summary
            self.follow_range(frame)
            if frame.tx < len(frame.samples):
                reach = max(0, frame.time_us(len(frame.samples)-1) - settings.delay_us) * settings.sound_speed / 2e6
                start = max(settings.search_start_us, settings.blanking_us, self.scan.start_us,
                            frame.time_us(settings.first_unmasked(frame)))
                lo, hi = (max(0, (t - settings.delay_us) * settings.sound_speed / 2e6)
                          for t in (start, settings.search_end_us))
                low, high = BOTTOM_BANDS[self.active_mode]
                lo, hi = max(low, lo), min(high, hi)
                if min(hi, reach) > lo:
                    info += f' · 搜索 {lo:.3f}–{min(hi, reach):.3f} m'
                else:
                    info += ' · 无可用测深范围'
        else:
            self.history = Waterfall()
        if not redraw:
            return
        self.history.draw(self.water, self.terrain.get())
        self.frame_info.set(info)
        self.draw()
        self.refresh_buttons()

    def clear_waveform(self):
        self.waveform_cleared = True
        self.draw()

    def draw(self, _event=None):
        if self.waveform_cleared:
            self.canvas.delete('all')
            return
        markers = ((self.result.front, '#b74922', '回波前沿'),) if self.result else ()
        if self.history.front is not None and self.history.front != self.result.front:
            markers += ((self.history.front, '#008d92', '首回波'),)
        mask_end = None
        if self.frame and self.history.scale:
            cfg = self.history.scale[1]
            if cfg.mask_cm > 0:
                mask_end = cfg.first_unmasked(self.frame)
        draw_waveform(self.canvas, self.frame, markers, mask_end=mask_end)

    def demo(self):
        demo_settings = DepthSettings()
        self.reset_stream('模拟 ADC · 非实测', simulated=True)
        for packet in waterfall_demo(COLS):
            frame, = self.stream.feed(packet)
            if frame.frame_id == COLS:
                self.accept_frame(frame)
            else:
                envelope = []
                scan = find_echoes(frame, demo_settings, envelope=envelope)
                self.history.add(frame, demo_settings, scan, envelope, self.adaptive.get())
        self.refresh_stats()
        self.status.set('模拟地形与浅层回波 · 可保存最后一帧，非实测数据')

    def edit_settings(self):
        dialog = tk.Toplevel(self.window)
        dialog.title('测深参数')
        dialog.transient(self.window)
        dialog.grab_set()
        auto = tk.BooleanVar(dialog, self.auto_detect.get())
        entries = {}
        for row, (key, label) in enumerate(SETTINGS.items()):
            ttk.Label(dialog, text=label).grid(row=row, column=0, sticky='w', padx=12, pady=4)
            entry = ttk.Entry(dialog, width=16)
            entry.insert(0, str(getattr(self.settings, key)))
            entry.grid(row=row, column=1, padx=12, pady=4)
            if self.active_mode and key == 'search_end_us':
                entry.configure(state='readonly')
            entries[key] = entry

        def apply():
            try:
                self.settings = DepthSettings(mode=self.active_mode, **{key: float(entry.get()) for key, entry in entries.items()})
            except ValueError as error:
                messagebox.showerror('参数无效', str(error), parent=dialog)
                return
            self.auto_detect.set(auto.get())
            self.demo_defaults = False
            self.recalculate()
            dialog.destroy()

        def preset(settings):
            auto.set(settings is AUTO_SETTINGS or bool(settings.mode))
            for key, entry in entries.items():
                if key not in ('sound_speed', 'delay_us'):
                    entry.delete(0, 'end')
                    entry.insert(0, str(getattr(settings, key)))

        if self.active_mode:
            ttk.Button(dialog, text='恢复当前水深模式参数', command=lambda: preset(
                mode_settings(self.active_mode, self.settings))).grid(row=len(entries), columnspan=2)
        else:
            ttk.Button(dialog, text='近距多反射', command=lambda: preset(NEAR_SETTINGS)).grid(row=len(entries), column=0)
            ttk.Button(dialog, text='全量程固定门限', command=lambda: preset(DepthSettings())).grid(row=len(entries), column=1)
            ttk.Button(dialog, text='水桶（320–900 μs）', command=lambda: preset(BUCKET_SETTINGS)).grid(
                row=len(entries)+1, columnspan=2, sticky='ew', padx=12, pady=4)
            ttk.Button(dialog, text='自适应全窗', command=lambda: preset(AUTO_SETTINGS)).grid(row=len(entries)+2, column=0)
        ttk.Checkbutton(dialog, text='噪声自适应门限', variable=auto).grid(row=len(entries)+2, column=1)
        ttk.Button(dialog, text='应用并重算当前帧', command=apply).grid(row=len(entries)+3, columnspan=2, pady=10)
        dialog.bind('<Return>', lambda _event: apply())
        dialog.bind('<Escape>', lambda _event: dialog.destroy())
        next(iter(entries.values())).focus_set()

    def close(self):
        self.window.after_cancel(self.timer)
        self.close_port()
        self.window.destroy()


def main():
    window = tk.Tk()
    SerialAssistant(window)
    window.mainloop()


if __name__ == '__main__':
    main()
