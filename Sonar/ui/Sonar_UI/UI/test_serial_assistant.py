from sonar_capture import Capture
"""按 V1 协议检查帧恢复与测深；可选连接一对虚拟串口。"""
import argparse
from binascii import crc_hqx
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

from sonar_depth import DepthSettings, detect_depth, echo_distance_m, select_bottom
from sonar_echo import find_echoes
from sonar_control import ControlParser, GET_CONFIG, SET_RX, SET_TX, decode_reply, get_config, set_rx, set_tx
from sonar_stream import FrameStream
from sonar_v1 import COUNT, FRAME_SIZE, NO_TX, FrameParser, demo_packet, pack_frame


def check_protocol_and_depth():
    assert FRAME_SIZE == 8209 and crc_hqx(b'123456789', 0xFFFF) == 0x29B1
    # 独立构造帧头，校验字段偏移、小端序和 CRC 覆盖范围。
    raw = (b'\xaa\x55\x01\x78\x56\x34\x12\x00\x10\xc0\x27\x09\x00\xff\xff'
           + b'\x23\x01' * COUNT)
    raw += pack('<H', crc_hqx(raw[2:], 0xFFFF))
    bad = bytearray(raw)
    bad[1024] ^= 1
    malformed = bytearray(raw[:15])
    malformed[7] = 1
    parser = FrameParser()
    stream = b'extra\xaa' + malformed + bad + raw[:3100] + raw
    frames = []
    for offset in range(0, len(stream), 31):
        frames.extend(parser.feed(stream[offset:offset + 31]))
    frame, = frames
    assert frame.raw == raw and frame.rate == 600_000 and frame.frame_id == 0x12345678
    assert frame.tx == NO_TX and frame.samples == (0x123,) * COUNT and frame.time_us(0) == 0
    assert parser.bad_crc == 2 and parser.bad_header == 1 and not parser.buffer

    settings = DepthSettings()
    assert detect_depth(frame, settings).status == '未发射'
    for rate in (300_000, 600_000):
        frame, = FrameParser().feed(demo_packet(rate=rate))
        assert frame.time_us(frame.tx) == 0 and frame.time_us(0) < 0
        assert detect_depth(frame, settings).depth_m == 1.25
        adjusted = detect_depth(frame, replace(settings, delay_us=120))
        assert adjusted.front == frame.tx + rate // 600 and abs(adjusted.depth_m - 1.16) < 1e-9

    def status(*pulses):
        samples = [500 - i // 15 + i % 5 for i in range(COUNT)]
        for index, width, level in pulses:
            samples[index:index + width] = [level] * width
        frame, = FrameParser().feed(pack_frame(2, 600_000, 120, samples))
        result = detect_depth(frame, settings)
        assert result.depth_m is None, result
        return result.status

    assert status((130, 30, 1600)) == '未检出可信回波'
    assert '多个' in status((900, 28, 1050), (1600, 28, 1050))
    assert '削顶' in status((900, 30, 4095))
    assert '截断' in status((COUNT - 16, 16, 1200))


def check_component_reuse():
    settings = DepthSettings()
    samples = [500 - i // 15 for i in range(COUNT)]
    samples[520:543] = [750] * 23
    samples[1120:1150] = [1200] * 30
    framed = pack_frame(5, 600_000, 120, samples)
    stream = FrameStream()
    with BytesIO(framed[:3700] + framed + demo_packet(frame_id=7, tx=NO_TX)) as recording:
        frame = stream.read_next(recording)
        assert stream.parser.bad_crc == 1 and frame.raw == framed
        scan = find_echoes(frame, settings)
        assert not scan.issue and [(echo.front, echo.end) for echo in scan.candidates] == [(520, 543), (1120, 1150)]
        nearer, bottom_echo = scan.candidates
        bottom = select_bottom(frame, scan, settings)
        assert bottom.front == bottom_echo.front and bottom.depth_m == 1.25
        assert echo_distance_m(frame, nearer.front, settings.sound_speed, settings.delay_us) == 0.5
        assert frame.samples == tuple(samples)  # 波包分析不改原始样本和录波。
        assert stream.read_next(recording).frame_id == 7
        assert stream.read_next(recording) is None and stream.valid == 2 and stream.gaps == 1


def check_control_protocol():
    vectors = json.loads((Path(__file__).with_name('vectors.json')).read_text(encoding='utf-8'))
    parser = ControlParser()
    rx = set_rx(0x1234, 1, 400000)
    tx = set_tx(0x1235, 600000)
    query = get_config(0x1236)
    assert tx.hex() == vectors['set_tx_600khz']
    assert rx.hex() == vectors['set_rx_hpf_400khz']
    assert query.hex() == vectors['get_config']
    corrupted = bytearray(rx)
    corrupted[-1] ^= 0x80
    messages = []
    stream = b'noise' + bytes(corrupted) + rx + tx + query
    for start in range(0, len(stream), 3):
        messages.extend(parser.feed(stream[start:start + 3]))
    assert [(m.kind, m.sequence) for m in messages] == [(SET_RX, 0x1234), (SET_TX, 0x1235), (GET_CONFIG, 0x1236)]
    assert messages[0].payload == b'\x01\x80\x1a\x06\x00'
    assert parser.bad_crc == 1
    reply = type(messages[0])(0x81, 0x1234, b'\x02\x00' + pack('<I', 600000) + b'\x01' + pack('<I', 400000))
    from sonar_control import encode
    response = ControlParser().feed(encode(reply.kind, reply.sequence, reply.payload))[0]
    assert encode(reply.kind, reply.sequence, reply.payload).hex() == vectors['reply_config']
    assert decode_reply(response) == (SET_RX, 0, 600000, 1, 400000)
    frame = demo_packet(frame_id=8)
    mixed = FrameStream()
    frames = mixed.feed(rx + frame + query)
    assert len(frames) == 1 and frames[0].frame_id == 8
    assert [message.sequence for message in mixed.control_frames] == [0x1234, 0x1236]

    # A truncated control candidate must not consume the valid frame after it.
    overlap = FrameStream()
    false_header = b'\xa5\x5a\x01\x02\x22\x22\x05\x00\x01\x02'
    assert not overlap.feed(false_header + query)
    assert [message.sequence for message in overlap.control_frames] == [0x1236]
    assert overlap.control_parser.bad_crc == 1


def check_loopback(rx_port, tx_port):
    import tkinter as tk
    from serial import Serial
    from serial_assistant import SerialAssistant

    window = tk.Tk()
    app = SerialAssistant(window)
    first = demo_packet(frame_id=5)
    second = demo_packet(frame_id=7, rate=300_000, tx=NO_TX)

    def wait_bytes(expected):
        started = monotonic()
        while app.stream.total < expected and monotonic() - started < 5:
            window.update()
            sleep(0.01)
        assert app.stream.total == expected, (app.stream.total, expected, app.status.get())

    temporary = TemporaryDirectory()
    try:
        with Serial(tx_port, 115200, write_timeout=2) as sender:
            folder = Path(temporary.name)
            app.port_box.set(rx_port)
            app.open_port()
            assert app.port is not None, app.status.get()
            with patch('sonar_capture.Capture', side_effect=lambda: Capture(folder)):
                app.open_capture()
            recording = app.capture.session.path/'raw.bin'
            sender.write(first[:2048])
            wait_bytes(2048)
            assert app.frame is None
            # 虚拟串口可能瞬间写满驱动 FIFO，分块等待以模拟持续到达。
            for start in range(2048, len(first), 1024):
                end = min(start + 1024, len(first))
                sender.write(first[start:end])
                wait_bytes(end)
            assert app.depth.get() == '1.250 m' and app.result.front is not None
            assert len(app.canvas.coords(app.canvas.find_withtag('adc')[0])) == 2 * COUNT
            for start in range(0, len(second), 1024):
                end = min(start + 1024, len(second))
                sender.write(second[start:end])
                wait_bytes(len(first) + end)
            assert app.depth.get() == '—' and app.detection.get() == '未发射' and app.stream.gaps == 1
            app.close_port()
            assert recording.read_bytes() == first + second
    finally:
        app.close()
        temporary.cleanup()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('ports', nargs='*', metavar='COM')
    args = cli.parse_args()
    if len(args.ports) not in (0, 2):
        cli.error('提供两个已配对的端口，或不提供端口')
    check_protocol_and_depth()
    check_component_reuse()
    check_control_protocol()
    if args.ports:
        check_loopback(*args.ports)
    print('V1 协议、测深及所选联调检查通过。')
