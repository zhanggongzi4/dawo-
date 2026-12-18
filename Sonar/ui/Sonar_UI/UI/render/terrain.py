"""绘图时的短缺口插值、地形平滑和填色。"""
from algorithm.processor import COLS


# 仅用于绘图。浅水约 10 帧/秒，最多延续约 0.8 秒。
TERRAIN_HOLD = 8


def terrain_profile(bottoms, breaks, limit, width):
    """短时失锁先保持，恢复后回填坡面。帧号跳变或长时间失锁时断开。"""
    depths = []
    last = None
    for i, depth in enumerate(bottoms):
        if breaks[i]:
            last = None
        if depth is not None and 0 < depth <= limit:
            if last is not None and i > last + 1:
                step = (depth - depths[last]) / (i - last)
                for j in range(last + 1, i):
                    depths[j] = depths[last] + step * (j - last)
            last = i
            depths.append(depth)
        elif last is not None and i - last <= TERRAIN_HOLD:
            depths.append(depths[last])
        else:
            depths.append(None)
            last = None

    profile = [None] * width
    start = 0
    while start < len(depths):
        if depths[start] is None:
            start += 1
            continue
        stop = start + 1
        while stop < len(depths) and not breaks[stop] and depths[stop] is not None:
            stop += 1
        # 对称九点三角窗，坡面两端用边界值补齐，避免整条轮廓向右偏移。
        segment = depths[start:stop]
        padded = [segment[0]]*4 + segment + [segment[-1]]*4
        weights = (1, 2, 3, 4, 5, 4, 3, 2, 1)
        smooth = [sum(w*d for w,d in zip(weights, padded[i:i+9])) / 25
                  for i in range(len(segment))]
        first = COLS - len(depths) + start
        for x in range(first*width//COLS, (first+len(segment))*width//COLS):
            pos = max(0, min(len(segment)-1, (x+.5)*COLS/width - first - .5))
            j = int(pos)
            profile[x] = smooth[j] + (pos-j)*(smooth[min(j+1,len(segment)-1)]-smooth[j])
        start = stop
    return profile


def paint_terrain(pixels, width, height, profile, limit):
    """青色边缘中心对应水底。下方渐变仅为示意，不代表底质。"""
    edge = [(10, 89, 217), (0, 187, 255), (91, 234, 255), (214, 183, 108)]
    gradient = edge + [tuple(round(a+(b-a)*min(1, i/max(1, height*.22)))
                             for a,b in zip((130, 77, 36), (236, 201, 140)))
                       for i in range(height)]
    channels = [bytes(channel) for channel in zip(*gradient)]
    for x, depth in enumerate(profile):
        if depth is None:
            continue
        y = round(depth*(height-1)/limit) - 2
        offset = 3*(max(0,y)*width+x)
        for k, channel in enumerate(channels):
            pixels[offset+k::3*width] = channel[max(0,-y):height-y]
