"""Поиск повторяющихся групп «модуль / канал / назначение» по печатной сетке."""
from __future__ import annotations

from dataclasses import dataclass
import math
from statistics import median

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage
from .photo_import import read_channel


@dataclass
class Block:
    quad: np.ndarray
    rows: int
    channel_fraction: float

    def rect(self):
        x, y, w, h = cv2.boundingRect(self.quad)
        return QRect(x, y, w, h)


def pixels(image):
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    return np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3).copy()


def deslant(image):
    """Компенсирует правый наклон букв, сохраняя поля и крайние штрихи."""
    rgb = pixels(image)
    h, w = rgb.shape[:2]
    slope = math.tan(math.radians(12))
    transform = np.float32([[1, slope, 0], [0, 1, 0]])
    out = cv2.warpAffine(rgb, transform, (w+math.ceil(slope*h), h), borderValue=(255, 255, 255))
    return QImage(out.data, out.shape[1], h, out.strides[0], QImage.Format.Format_RGB888).copy()


def corners(poly):
    points = poly.reshape(4, 2)
    top, bottom = np.split(points[np.argsort(points[:, 1])], 2)
    return np.float32([*top[np.argsort(top[:, 0])], *bottom[np.argsort(-bottom[:, 0])]])


def blocks_from_rows(cells, ink, scale):
    """Граница группы продолжается влево через колонку с названием модуля."""
    channels = [cell for cell in cells if 55 < cell[2] < 155 and 15 < cell[3] < 53]
    labels = [cell for cell in cells if 100 < cell[2] and 15 < cell[3] < 65]

    def boundary(left, right):
        x, y = left
        if x < 85 or right[0] <= x:
            return False
        offsets = np.arange(6, 84)
        xs = np.rint(x-offsets).astype(int)
        ys = np.rint(y-offsets*(right[1]-y)/(right[0]-x)).astype(int)
        if ys.min() < 6 or ys.max()+6 >= ink.shape[0]:
            return False
        strip = ink[ys[None, :] + np.arange(-5, 6)[:, None], xs]
        coverage = np.maximum.reduce([strip[:-2], strip[1:-1], strip[2:]])
        return (coverage > 0).mean(axis=1).max() > .91

    rows = []
    for x, y, w, h, quad in channels:
        adjacent = [lq for lx, ly, lw, lh, lq in labels if 1.65*w < lw < 4*w
                    and abs(ly-y) < 14 and abs(lh-h) < 12 and abs(lx-x-w) < 12]
        rows.append((quad, adjacent[0] if adjacent else None))
    result = []
    for first in rows:
        top = first[0]
        if not boundary(top[0], top[1]):
            continue
        entry = first
        group = []
        for _ in range(32):
            current = entry[0]
            group.append(entry)
            if boundary(current[3], current[2]):
                break
            neighbors = [(np.linalg.norm(q[0]-current[3]) + np.linalg.norm(q[1]-current[2]), (q, label))
                         for q, label in rows if q[0, 1] > current[0, 1]+10
                         and np.linalg.norm(q[0]-current[3]) < 10 and np.linalg.norm(q[1]-current[2]) < 10]
            if not neighbors:
                break
            entry = min(neighbors, key=lambda pair: pair[0])[1]
        paired = [(q, label) for q, label in group if label is not None]
        if len(group) < 2 or not paired or not boundary(current[3], current[2]):
            continue
        ratio = median((label[1, 0]-q[0, 0])/(q[1, 0]-q[0, 0]) for q, label in paired)
        outer = np.float32([top[0], top[0]+ratio*(top[1]-top[0]),
                            current[3]+ratio*(current[2]-current[3]), current[3]])
        result.append(Block(outer * scale, len(group), 1/ratio))
    return result


def find_blocks(image):
    if cv2 is None:
        return []
    small = image.scaledToWidth(1700, Qt.TransformationMode.SmoothTransformation)
    blue = pixels(small)[:, :, 2]
    ink = cv2.adaptiveThreshold(blue, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 9)
    cells = []
    for curve in cv2.findContours(ink, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        quad = cv2.approxPolyDP(curve, .02 * cv2.arcLength(curve, True), True)
        x, y, w, h = cv2.boundingRect(quad)
        if len(quad) == 4 and 20 < w < 590 and 10 < h < 850 and cv2.contourArea(quad) > .73*w*h:
            cells.append((x, y, w, h, corners(quad)))
    blocks = []
    for x, y, w, h, quad in cells:
        if not (65 < w < 155 and 30 < h < 825):
            continue
        top_r, bot_r = quad[1], quad[2]
        def right_edge(yy):
            return top_r[0] + (bot_r[0]-top_r[0]) * (yy-top_r[1])/(bot_r[1]-top_r[1])
        channels = [(cx, cy, cw, ch) for cx, cy, cw, ch, _ in cells
                    if y < cy + ch/2 < y+h and 55 < cw < 155 and 15 < ch < 53
                    and abs(cx - right_edge(cy+ch/2)) < 10]
        if len(channels) < 2:
            continue
        widths = []
        for cx, cy, cw, ch in channels:
            for dx, dy, dw, dh, _ in cells:
                if 1.65*cw < dw < 4*cw and abs(dh-ch) < 12 and abs(dy-cy) < 14 and abs(dx-cx-cw) < 12:
                    widths.append(dw)
        if not widths:
            continue
        chan_w = median(cw for _, _, cw, _ in channels)
        total_w = chan_w + median(widths)
        centers = sorted(cy + ch/2 for _, cy, _, ch in channels)
        pitch = median(b-a for a, b in zip(centers, centers[1:]) if b > a) if len(set(centers)) > 1 else h
        count = round((bot_r[1]-top_r[1])/pitch)
        if count < 2 or count > 32 or abs((bot_r[1]-top_r[1])/pitch-count) > .32:
            continue
        top_delta = (top_r-quad[0]) * (total_w / (top_r[0]-quad[0][0]))
        bot_delta = (bot_r-quad[3]) * (total_w / (bot_r[0]-quad[3][0]))
        region = np.float32([top_r, top_r+top_delta, bot_r+bot_delta, bot_r]) * (image.width()/small.width())
        blocks.append(Block(region, count, chan_w/total_w))
    for candidate in blocks_from_rows(cells, ink, image.width()/small.width()):
        rect = candidate.rect()
        if any(other.rect().contains(rect.center()) or rect.contains(other.rect().center()) for other in blocks):
            continue
        blocks.append(candidate)
    return sorted(blocks, key=lambda b: (b.quad[0, 0] > image.width()/2, b.quad[0, 1]))


def block_atlas(image, block):
    """Выпрямляет область и раскладывает ячейки отдельно от линий сетки, сохраняя пустые строки."""
    row_h = 64
    width = 1150
    height = block.rows*row_h
    dest = np.float32([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]])
    transform = cv2.getPerspectiveTransform(block.quad, dest)
    straight = cv2.warpPerspective(pixels(image), transform, (width, height), borderValue=(255, 255, 255))
    split = round(width*block.channel_fraction)
    atlas = np.full((height, width, 3), 255, np.uint8)
    for row in range(block.rows):
        top, bottom = row*row_h+4, (row+1)*row_h-3
        for x1, x2 in [(12, split-8), (split+9, width-7)]:
            atlas[top:bottom, x1:x2] = straight[top:bottom, x1:x2]
    return QImage(atlas.data, width, height, atlas.strides[0], QImage.Format.Format_RGB888).copy()


def column_rows(lines, rows):
    slots = [[] for _ in range(rows)]
    for line in lines:
        for word in line:
            row = int((word["y"]+word["h"]/2)//64)
            if 0 <= row < len(slots):
                slots[row].append(word)
    return [" ".join(w["text"] for w in sorted(words, key=lambda w: w["x"])) for words in slots]


def read_block(atlas, block, ocr):
    split = round(atlas.width() * block.channel_fraction)
    def read_column(x, width):
        return column_rows(ocr(atlas.copy(x, 0, width, atlas.height())), block.rows)
    channels = read_column(0, split)
    labels = read_column(split, atlas.width()-split)
    return [(read_channel(channel) or channel, label) for channel, label in zip(channels, labels)]
