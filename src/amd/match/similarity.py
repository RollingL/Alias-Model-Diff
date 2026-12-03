# -*- coding: utf-8 -*-
"""两个对象“像不像”的打分（开发方案第 6.2 节 L3）。只用提取时算好的形状描述（包围盒、质心）和名称，不读几何。

面积和主轴目前用包围盒来代替：面积比 → 包围盒对角线之比的平方；主轴 → 包围盒三个方向尺寸的夹角余弦。
粗采样偏差一项暂时没有算，它的权重不计入（总分按实际用到的权重归一化）。
"""
from __future__ import annotations

import difflib
import math
import re

DEFAULT_WEIGHTS = {"bbox_iou": 0.30, "centroid": 0.25, "area": 0.20, "axes": 0.10, "name": 0.05}
DEFAULT_AUTO_NAME = r"^(surface|curve|shell|subdiv|node|group)#?\d+$"


def diag(n):
    b = n.bbox_world
    return math.sqrt(sum((b[i + 3] - b[i]) ** 2 for i in range(3))) if b else 0.0


def is_auto_name(name, pattern=DEFAULT_AUTO_NAME):
    return re.match(pattern, name or "", re.I) is not None


def _iou(a, b, pad):
    inter, va, vb = 1.0, 1.0, 1.0
    for i in range(3):
        lo, hi = max(a[i], b[i]) - pad, min(a[i + 3], b[i + 3]) + pad
        inter *= max(0.0, hi - lo)
        va *= a[i + 3] - a[i] + 2 * pad
        vb *= b[i + 3] - b[i] + 2 * pad
    union = va + vb - inter
    return inter / union if union > 0 else 0.0


def name_similarity(old, new):
    if old.name == new.name:
        return 1.0 if old.names == new.names else 0.9
    return 0.8 * difflib.SequenceMatcher(None, old.name, new.name).ratio()


def score(old, new, weights=None):
    """0..1，越大越像。两边都必须有包围盒。"""
    w = weights or DEFAULT_WEIGHTS
    a, b = old.bbox_world, new.bbox_world
    da, db = diag(old), diag(new)
    big = max(da, db, 1e-9)
    parts = {
        "bbox_iou": _iou(a, b, 0.01 * big + 1e-9),
        "centroid": 1.0 - min(1.0, math.dist(old.centroid_world, new.centroid_world) / big),
        "area": (min(da, db) / big) ** 2,
        "name": name_similarity(old, new),
    }
    ea, eb = [a[i + 3] - a[i] for i in range(3)], [b[i + 3] - b[i] for i in range(3)]
    na, nb = math.sqrt(sum(x * x for x in ea)), math.sqrt(sum(x * x for x in eb))
    parts["axes"] = sum(x * y for x, y in zip(ea, eb)) / (na * nb) if na > 0 and nb > 0 else 1.0
    total = sum(w.get(k, 0.0) for k in parts)
    return sum(w.get(k, 0.0) * v for k, v in parts.items()) / total if total > 0 else 0.0
