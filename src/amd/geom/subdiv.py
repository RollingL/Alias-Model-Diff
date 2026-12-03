# -*- coding: utf-8 -*-
"""细分曲面的比较（开发方案第 6.8 节）。

拓扑和折痕都相同时，Catmull-Clark 的细分规则和极限点公式都是控制顶点的非负加权平均，所以
极限曲面上任意一点的偏移 ≤ 控制笼顶点的最大位移 Δ（严格上界）。其他情况靠极限曲面采样；
取不到极限曲面时只能给控制笼之间的近似距离。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from amd.geom import bound, meshdist
from amd.geom.deviation import DevConfig, Metrics, deviation_surfaces
from amd.model.snapshot import IDENTITY

IDENTICAL, MOVED, CREASE, TOPOLOGY = "identical", "moved", "crease", "topology"


@dataclass
class SubdivResult:
    case: str
    vertex_max: Optional[float] = None      # 控制笼顶点最大位移 Δ（拓扑相同时才有）
    proven: bool = False                    # max_dev 是严格证明的上界
    max_dev: Optional[float] = None         # 采用的偏差值
    approx: bool = False                    # max_dev 只是近似值
    metrics: Optional[Metrics] = None       # 极限曲面采样的结果
    notes: List[str] = field(default_factory=list)


def _world(points, matrix):
    P = np.asarray(points, dtype=float).reshape(-1, 3)
    M = np.asarray(matrix, dtype=float).reshape(4, 4)
    return P @ M[:3, :3] + M[3, :3]


def limit_matrix(node):
    """极限曲面的控制点是在哪个坐标系里记录的，Alias 文档没有说。极限曲面一定贴着控制笼，
    所以两种假设各试一下：看哪一种让极限曲面的控制点落在控制笼的世界包围盒里更多。
    返回应该乘到极限曲面上的矩阵（已经是世界坐标就返回单位矩阵）。"""
    sd = node.subdiv
    if not sd.limit_surfaces or tuple(node.global_matrix) == tuple(IDENTITY):
        return IDENTITY
    cage = _world(sd.verts, node.global_matrix)
    lo, hi = cage.min(axis=0), cage.max(axis=0)
    pad = 0.01 * float(np.linalg.norm(hi - lo)) + 1e-9
    raw = np.concatenate([np.asarray(s.cvs, dtype=float).reshape(-1, 4)[:, :3] for s in sd.limit_surfaces])

    def inside(P):
        return float(np.mean(np.all((P >= lo - pad) & (P <= hi + pad), axis=1)))
    return node.global_matrix if inside(_world(raw, node.global_matrix)) > inside(raw) else IDENTITY


def _crease_same(a, b):
    ca, cb = sorted(a.creases), sorted(b.creases)
    if len(ca) != len(cb) or any(x[:2] != y[:2] or abs(x[2] - y[2]) > 1e-12 for x, y in zip(ca, cb)):
        return False
    wa, wb = a.crease_weight_bag, b.crease_weight_bag
    return len(wa) == len(wb) and all(abs(x - y) <= 1e-12 for x, y in zip(wa, wb))


def compare_subdiv(old, new, cfg=None):
    """比较两个细分曲面节点，返回 SubdivResult。"""
    cfg = cfg or DevConfig()
    a, b = old.subdiv, new.subdiv
    topo = len(a.verts) == len(b.verts) and a.face_counts == b.face_counts and a.face_indices == b.face_indices
    crease = _crease_same(a, b)
    r = SubdivResult(TOPOLOGY)
    if topo:
        r.vertex_max = bound.max_vertex_displacement_world(old, new)
        if crease:
            r.case = IDENTICAL if r.vertex_max == 0.0 else MOVED
            r.proven, r.max_dev = True, r.vertex_max
            if r.vertex_max <= cfg.dist_tol:
                return r
        else:
            r.case = CREASE
            r.notes.append("折痕变化")
    else:
        r.notes.append("拓扑变化")
    if a.limit_surfaces and b.limit_surfaces:
        r.metrics = deviation_surfaces(a.limit_surfaces, limit_matrix(old), b.limit_surfaces, limit_matrix(new), cfg)
        r.max_dev, r.proven = r.metrics.base_max, False       # 采样得到的实际偏差，比上界 Δ 更准
        if r.case == MOVED and r.max_dev > r.vertex_max:
            r.notes.append("采样偏差超过了顶点位移上界，请复核")
        return r
    if r.case == MOVED:
        return r                                               # 只有上界 Δ
    if r.case == CREASE:
        r.notes.append("取不到极限曲面，无法计算实际偏差")
        return r
    ta, tb = meshdist.fan_triangles(a.face_counts, a.face_indices), meshdist.fan_triangles(b.face_counts, b.face_indices)
    r.max_dev = meshdist.mesh_distance(_world(a.verts, old.global_matrix), ta, _world(b.verts, new.global_matrix), tb)[0]
    r.approx = True
    r.notes.append("取不到极限曲面，偏差是控制笼之间的近似距离")
    return r
