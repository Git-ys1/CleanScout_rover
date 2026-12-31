"""C605 v2 real scan replay, pure wheel odometry with the same initial map pose."""
import base64
import gzip
import json
from pathlib import Path
import sys
import zlib
import numpy as np
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
pgm = root / 'src/clbrobot_project/clbrobot/maps/407-5.22-2120.pgm'
out = root.parent / 'docs'
with gzip.open(sys.argv[1], 'rt') as f:
    data = json.load(f)
font = sys.argv[2] if len(sys.argv) > 2 else 'C:/Windows/Fonts/msyh.ttc'
small, body, title = [ImageFont.truetype(font, n) for n in (15, 19, 24)]
ot, od = map(np.asarray, zip(*data['/odom']))
od[:, 2] = np.unwrap(od[:, 2])
grid = np.array(Image.open(pgm))[::-1]
# 407 map: axis aligned, 5 cm cells, origin -10,-21.2.
scale = 80
xx, yy = np.meshgrid(np.arange(460), np.arange(408))
center = np.array([1.0, -.95])
def pixel(xy):
    return np.rint((xy-center)*[scale, -scale]+[230, 204]).astype(int)


background = grid[np.floor(((204-yy)/scale+center[1]+21.2)/.05).astype(int),
                  np.floor(((xx-230)/scale+center[0]+10)/.05).astype(int)]
panel = Image.fromarray(np.select([(background < 90)[:, :, None], (background > 220)[:, :, None]],
                                  [[36, 49, 68], [247, 249, 252]], [208, 217, 227]).astype('uint8'))


def rot(a):
    return np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])


def replay(start, seed, name, ref):
    end = max(t for t, u in data['/cmd_vel'] if start <= t < start+8 and np.linalg.norm(u) > .001)
    scans = [(t, packet) for t, packet in data['/scan'] if start-.32 <= t <= end+.85]
    i0 = ot.searchsorted(start-.32)
    frames = []
    for t, packet in scans:
        r = np.frombuffer(zlib.decompress(base64.b64decode(packet)), '<f4')
        a = -3.1241390705108643 + .004354226402938366*np.arange(len(r))
        k = (r > .16) & (r < 6.)
        laser = np.c_[np.cos(a[k])*r[k]+.0745, np.sin(a[k])*r[k]+.0065]
        img = Image.new('RGB', (968, 600), '#101c31')
        draw = ImageDraw.Draw(img)
        draw.text((20, 12), 'C-6.0.5    /    斜向%s转    ·    同一段实车数据' % name, font=title)
        draw.text((930, 18), '%.2f s' % (t-scans[0][0]), font=body, anchor='ra')
        for left, km, accent, label in [(16, .342587, '#ffad85', '旧'), (492, .239, '#6ee7cf', '新')]:
            rows = od[i0:max(i0, ot.searchsorted(t))+1]
            diff = np.diff(rows[:, :2], axis=0)
            da = rows[:, 2]-rows[0, 2]
            yaw = seed[2]+da*.239/km
            xy = seed[:2]+sum((d @ rot(h-o[2]) for d, h, o in zip(diff, yaw, rows)), np.zeros(2))
            draw.text((left, 56), '%s   k_m = %g' % (label, km), font=body, fill=accent)
            draw.text((left+458, 56), '轮算转角  %+.1f°' % np.degrees(yaw[-1]-seed[2]),
                      font=body, anchor='ra', fill=accent)
            p = panel.copy()
            painter = ImageDraw.Draw(p)
            for x, y in pixel(laser @ rot(yaw[-1])+xy):
                painter.rectangle((x-1, y-1, x+1, y+1), fill='#e23939')
            painter.polygon([tuple(v) for v in pixel(np.array([[.24, 0], [-.13, .14], [-.07, 0],
                                                                [-.13, -.14]]) @ rot(yaw[-1])+xy)],
                            fill='#1682ff', outline='#132b5a')
            img.paste(p, (left, 94))
        draw.text((20, 518), '深色：地图墙体      红色：激光回波      蓝色：估计车头      |      起终扫描配准转角  %+.2f°' % ref,
                  font=body)
        draw.text((20, 561), '两侧共用初始位姿和轮速记录，仅重算里程计，不叠加 AMCL 纠偏。不是两次独立实跑。', font=small, fill='#acc1db')
        frames.append(img)
    path = out / ('C-6.0.5_' + ('right' if ref < 0 else 'left') + '.gif')
    durations = [round((b[0]-a[0])*100)*10 for a, b in zip(scans, scans[1:])]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations+[1900], loop=0)
    print(path, len(frames), path.stat().st_size)


replay(1798606288.55, np.array([1.32662, -.04234, -1.68774]), '右', -39.285)
replay(1798606306.90, np.array([1.04234, -.25279, -2.37804]), '左', 44.848)
