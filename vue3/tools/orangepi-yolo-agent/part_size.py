"""Estimate the visible long/short side of one flat, centred part on a plain surface."""
import cv2
import numpy as np


def estimate(frame):
    image = frame.color_bgr
    depth = frame.depth_m
    if not frame.depth_aligned_to_color or depth.shape != image.shape[:2]:
        raise ValueError('彩色图与深度未对齐。')
    intr = frame.intrinsics_for_detection
    fx, fy = float(intr.fx), float(intr.fy)
    if not np.isfinite([fx, fy]).all() or min(fx, fy) <= 0:
        raise ValueError('相机内参不可用。')
    h, w = depth.shape
    # Border samples define the background. Avoid the D435's outermost invalid depth strip.
    dx, dy = w // 10, h // 10
    crop = image[dy:-dy, dx:-dx]
    # Avoid spreading high-contrast edges into the background before thresholding.
    lab = cv2.cvtColor(cv2.medianBlur(crop, 3), cv2.COLOR_BGR2LAB)
    rim = np.concatenate((lab[:10].reshape(-1, 3), lab[-10:].reshape(-1, 3),
                          lab[:, :10].reshape(-1, 3), lab[:, -10:].reshape(-1, 3)))
    bg = np.median(rim, axis=0)
    noise = np.percentile(np.linalg.norm(rim - bg, axis=1), 95)
    if noise > 32:
        raise ValueError('请把一个零件放在纯色背景中央。')
    difference = np.linalg.norm(lab.astype(np.float32) - bg.astype(np.float32), axis=2)
    mask = (difference > max(32, noise * 1.8)).astype('uint8')
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[-2]
    candidates = [c for c in contours if cv2.contourArea(c) >= 250]
    if len(candidates) != 1:
        raise ValueError('请让一个零件单独居中，背景和零件颜色要有明显区别。')
    contour = candidates[0]
    x, y, bw, bh = cv2.boundingRect(contour)
    if min(x, y, crop.shape[1]-x-bw, crop.shape[0]-y-bh) < 10:
        raise ValueError('请让整个零件入镜，四周留出空白。')
    if abs(x+bw/2-crop.shape[1]/2) > .13*w or abs(y+bh/2-crop.shape[0]/2) > .13*h:
        raise ValueError('请把零件移到画面中央。')
    interior = np.zeros_like(mask)
    cv2.drawContours(interior, candidates, 0, 1, -1)
    interior &= mask
    ys, xs = np.nonzero(cv2.erode(interior, kernel, iterations=2))
    if len(ys) < 450:
        raise ValueError('零件轮廓太小，请靠近一些。')
    z = depth[ys + dy, xs + dx]
    good = np.isfinite(z) & (z >= .20) & (z <= 1.2)
    if good.mean() < .8:
        raise ValueError('有效深度不足，请避开反光，保持二十厘米到一米二的距离。')
    z = z[good]
    distance = np.median(z)
    if np.ptp(np.percentile(z, [5, 95])) > max(.008, .025*distance):
        raise ValueError('表面深度不一致，请正对零件平面。')
    # Project the outline to the median object plane, correcting fx and fy separately.
    scale = np.array([distance*1000/fx, distance*1000/fy], dtype=np.float32)
    points = contour.reshape(-1, 2).astype(np.float32) + (dx, dy)
    rect = cv2.minAreaRect((points * scale).astype(np.float32))
    long_side, short_side = sorted(rect[1], reverse=True)
    if short_side < 22 * max(scale) or cv2.contourArea(contour)*np.prod(scale) < .35*long_side*short_side:
        raise ValueError('边缘太细或不完整，请靠近再测。')
    return np.array([long_side, short_side, distance*1000, *rect[0]]), cv2.boxPoints(rect) / scale


def annotate(image, samples):
    values = np.stack([row[0] for row in samples])
    length, width, depth, _, _ = np.median(values, axis=0)
    if np.any(np.ptp(values, axis=0) > [max(2., .04*length), max(2., .04*width), 8., 4., 4.]):
        raise ValueError('连续三帧结果不稳定，请保持静止再测。')
    result = image.copy()
    corners = np.rint(samples[-1][1]).astype(np.int32)
    cv2.polylines(result, [corners], True, (30, 215, 250), 2, cv2.LINE_AA)
    caption = 'EST. {:.0f} x {:.0f} mm   |   Z {:.0f} mm'.format(length, width, depth)
    cv2.rectangle(result, (9, 8), (346, 41), (40, 36, 24), -1)
    cv2.putText(result, caption, (18, 31), cv2.FONT_HERSHEY_SIMPLEX, .61, (255, 255, 245), 1, cv2.LINE_AA)
    return result, '可见轮廓长约{:.0f}毫米，宽约{:.0f}毫米。'.format(length, width)
