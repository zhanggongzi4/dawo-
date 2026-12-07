"""用一对已连接的串口检查界面接收。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import argparse
import tkinter as tk
from unittest.mock import patch

from serial import Serial

from serial_assistant import SerialAssistant


def check_loopback(rx_port, tx_port):
    window = tk.Tk()
    assistant = SerialAssistant(window)

    def wait_for(count):
        deadline = monotonic() + 5
        while assistant.total < count and monotonic() < deadline:
            window.update()
            sleep(0.01)
        assert assistant.total == count, assistant.status.get()
        return assistant.receive_box.get('1.0', 'end-1c')

    try:
        assert rx_port in assistant.port_box['values'], '找不到待测串口'
        assistant.port_box.set(rx_port)
        with Serial(tx_port, 115200, write_timeout=2) as sender:
            assistant.connect_button.invoke()
            assert assistant.status.get().startswith(f'已连接 {rx_port}'), assistant.status.get()
            sender.write(b'A\xe4')
            assert wait_for(2) == 'A'
            sender.write(b'\xb8\xad\r')
            assert wait_for(5) == 'A中\n'
            sender.write(b'\nB')
            assert wait_for(7) == 'A中\nB'
            assistant.hex_view.set(True)
            assistant.render()
            assert wait_for(7) == '41 E4 B8 AD 0D 0A 42'
            with TemporaryDirectory() as folder:
                saved = Path(folder) / 'received.bin'
                with patch('serial_assistant.filedialog.asksaveasfilename', return_value=str(saved)):
                    assistant.save_button.invoke()
                assert saved.read_bytes() == b'A\xe4\xb8\xad\r\nB'
            assistant.clear_capture()
            assert assistant.counter.get() == '已收 0 B' and wait_for(0) == ''

            assistant.inject_waveform()
            window.update()
            assert assistant.metrics[1].get() == '18' and assistant.canvas.find_withtag('echo')
            lines = ('【分析】帧=12，状态=检出候选回波，候选数=2\r\n'
                     '【候选回波】帧=12，序号=1，采样点=840，距离=1000毫米，峰值=450，宽度=9点\r\n'
                     '【候选回波】帧=12，序号=2，采样点=920，距离=1100毫米，峰值=730，宽度=10点\r\n').encode('utf-8')
            sender.write(lines[:47])
            wait_for(47)
            sender.write(lines[47:])
            wait_for(len(lines))
            assert [metric.get() for metric in assistant.metrics] == ['1.100', '——', '730']
            assert not assistant.canvas.find_withtag('echo')
            empty = '【分析】帧=13，状态=未检出回波，候选数=0\r\n'.encode('utf-8')
            sender.write(empty)
            wait_for(len(lines) + len(empty))
            assert all(metric.get() == '——' for metric in assistant.metrics)
            assistant.close_button.invoke()
            assert assistant.status.get() == '已断开'
            with Serial(rx_port, 115200):
                pass
            assistant.connect_button.invoke()
            assert assistant.port is not None
    finally:
        assistant.close()
    with Serial(rx_port, 115200):
        pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rx_port')
    parser.add_argument('tx_port')
    args = parser.parse_args()
    check_loopback(args.rx_port, args.tx_port)
    print('串口回环测试通过。')
