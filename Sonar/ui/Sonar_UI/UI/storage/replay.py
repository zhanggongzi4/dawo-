"""离线录波与模拟帧。"""
from communication.protocol import COUNT, FrameStream, pack_frame
from model.frame import NO_TX


def iter_frames(recording):
    """顺序读取已打开的二进制文件，不一次加载整份录波。"""
    stream = FrameStream()
    while (frame := stream.read_next(recording)) is not None:
        yield frame


def demo_packet(frame_id=1, rate=600_000, tx=120):
    samples = [500 - i // 15 + i % 5 for i in range(COUNT)]
    if tx != NO_TX:
        front = tx + round(rate / 600)
        samples[tx:tx + 18] = [1500] * 18
        for i in range(front, min(COUNT, front + 24)):
            samples[i] += 650 - 19 * (i - front)
    return pack_frame(frame_id, rate, tx, samples)


def waterfall_demo(count):
    """生成可回放的模拟地形和短时浅层回波，不访问串口。"""
    from math import sin
    base = [500 - i // 15 + i % 5 for i in range(COUNT)]
    for k in range(count):
        samples = base.copy()
        samples[120:138] = [1500] * 18
        bottom = 2700 + round(230*sin(k/18) + 65*sin(k/7))
        for j in range(90):
            samples[bottom+j] += round((900+90*sin(k/4)) * (1-j/90)**2)
        # 三条模拟轨迹分别演示弱、中、强回波，首次距离为 0.23、0.26、1.60 m。
        for center, offset, peak in ((38, 184, 165), (93, 208, 400), (count-3, 1280, 640)):
            if abs(k-center) <= 1:
                front = 120 + offset - 35 + 35*(k-center)**2
                for j in range(20):
                    samples[front+j] += peak * (30-j) // 30
        yield pack_frame(k+1, 600_000, 120, samples)
