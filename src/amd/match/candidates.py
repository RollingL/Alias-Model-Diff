# -*- coding: utf-8 -*-
"""L3 的空间候选（开发方案第 6.2 节）：用质心的 KD 树找附近的同类对象。"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from amd.match.similarity import diag


def spatial_candidates(olds, news, factor=0.5):
    """返回排好序的 (旧下标, 新下标) 列表。只保留类型相同、质心距离不超过 factor × 较大包围盒对角线 的组合。"""
    out = set()
    for kind in sorted(set(n.kind for n in olds) & set(n.kind for n in news)):
        io = [i for i, n in enumerate(olds) if n.kind == kind and n.bbox_world]
        jn = [j for j, n in enumerate(news) if n.kind == kind and n.bbox_world]
        if not io or not jn:
            continue
        co = np.array([olds[i].centroid_world for i in io])
        cn = np.array([news[j].centroid_world for j in jn])
        do = np.array([diag(olds[i]) for i in io])
        dn = np.array([diag(news[j]) for j in jn])
        tn, to = cKDTree(cn), cKDTree(co)
        for a, hits in enumerate(tn.query_ball_point(co, factor * do + 1e-9)):
            out.update((io[a], jn[b]) for b in hits)
        for b, hits in enumerate(to.query_ball_point(cn, factor * dn + 1e-9)):
            out.update((io[a], jn[b]) for a in hits)
    return sorted(out)
