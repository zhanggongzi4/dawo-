"""串口设备与后台字节接收。"""
from queue import Queue, Empty, Full
from threading import Thread, Event
from serial import Serial
from serial.tools.list_ports import comports

from communication.protocol import FrameStream
from model.frame import Frame


def serial_ports():
    return [port.device for port in sorted(comports())]


def open_serial(name, baud=115200):
    port = Serial(name, baud, timeout=0)
    if hasattr(port, 'set_buffer_size'):
        try:
            port.set_buffer_size(rx_size=65536)
        except (OSError, NotImplementedError):
            pass
    return port


def read_serial(port, stream: FrameStream) -> list[Frame]:
    return stream.feed(port.read(min(65536, port.in_waiting)))


class SerialReader:
    """后台仅收字节，Tk 主线程保持分包、录制和显示顺序。"""
    def __init__(self, port):
        self.port = port
        self.stop = Event()
        self.pending = Queue(maxsize=256)
        self.error = None
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while not self.stop.is_set():
                size = min(65536, self.port.in_waiting)
                if not size:
                    self.stop.wait(.003)
                    continue
                data = self.port.read(size)
                if data:
                    self.pending.put_nowait(data)
        except Full:
            self.error = OSError('接收队列已满，请检查界面或磁盘阻塞')
        except OSError as error:
            self.error = error

    def drain(self, stream):
        data = bytearray()
        while len(data) < 65536:
            try:
                data.extend(self.pending.get_nowait())
            except Empty:
                break
        if not data and self.error:
            raise self.error
        return stream.feed(data) if data else []

    def close(self):
        self.stop.set()
        self.thread.join()
