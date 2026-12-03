# -*- coding: utf-8 -*-
"""两个对象“像不像”的打分（开发方案第 6.2 节 L3）。只用提取时算好的形状描述（包围盒、质心）和名称，不读几何。

面积和主轴目前用包围盒来代替：面积比 → 包围盒对角线之比的平方；主轴 → 包围盒三个方向尺寸的夹角余弦。
粗采样偏差：两边各有一小批“可见区域里的采样点”（节点的 coarse_pts，由比较流程在 L3 之前填好）时，
算两批点互相到对方最近点的平均距离。一张面被切成几块后，每块的控制点完全一样，只有靠可见区域才能分清。
没有采样点时这一项不计入（总分按实际用到的权重归一化）。
"""
from __future__ import annotations

import difflib
import math
import re

import numpy as np
from scipy.spatial import cKDTree

DEFAULT_WEIGHTS = {"bbox_iou": 0.30, "centroid": 0.25, "area": 0.20, "axes": 0.10, "name": 0.05, "coarse_dev": 0.10}
COARSE_SCALE = 0.05          # 粗偏差达到 5% × 包围盒对角线时，这一项得 0 分
COARSE_REJECT = 0.25         # 粗偏差超过 25% × 对角线：肯定不是同一个对象，不配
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


_NUM = re.compile(r"#\d+")


def base_name(name):
    return _NUM.sub("", name or "")


def name_similarity(old, new):
    if old.name == new.name:
        return 1.0 if old.names == new.names else 0.9
    a, b = base_name(old.name), base_name(new.name)
    if a == b:
        return 0.7                                   # 只有自动编号不同
    return 0.6 * difflib.SequenceMatcher(None, a, b).ratio()


def coarse_deviation(old, new):
    """两批可见采样点互相到对方的平均最近距离（毫米）。任何一边没有采样点时返回 None。"""
    pa, pb = getattr(old, "coarse_pts", None), getattr(new, "coarse_pts", None)
    if pa is None or pb is None or len(pa) == 0 or len(pb) == 0:
        return None
    ta = getattr(old, "coarse_tree", None) or cKDTree(pa)
    tb = getattr(new, "coarse_tree", None) or cKDTree(pb)
    old.coarse_tree, new.coarse_tree = ta, tb
    return 0.5 * (float(np.mean(tb.query(pa)[0])) + float(np.mean(ta.query(pb)[0])))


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
    cd = coarse_deviation(old, new)
    if cd is not None:
        if cd > COARSE_REJECT * big:
            return 0.0
        parts["coarse_dev"] = 1.0 - min(1.0, cd / (COARSE_SCALE * big))
    total = sum(w.get(k, 0.0) for k in parts)
    return sum(w.get(k, 0.0) * v for k, v in parts.items()) / total if total > 0 else 0.0
