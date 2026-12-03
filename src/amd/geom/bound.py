# -*- coding: utf-8 -*-
"""控制点位移上界（开发方案第 6.5、6.8 节）：不用采样就能严格判定“偏差不超过容差”。

如果新旧曲面的阶数、form、节点向量、权重都相同，那么
    S1(u,v) − S2(u,v) = Σ R_i(u,v) · (P1_i − P2_i)，R_i ≥ 0 且 Σ R_i = 1（权重为正）
所以曲面上任意一点的偏移 ≤ 世界坐标下控制点的最大位移。细分曲面在拓扑和折痕相同时同理。

注意这只是**上界**：位移大于容差不代表曲面偏差一定大于容差，那种情况要靠采样计算。
"""
from __future__ import annotations

import math

from amd.model.snapshot import transform_point

KNOT_REL_TOL = 1e-12
MASK_BOUNDARY_TOL = 1e-7        # 边界点（归一化参数）视为相同的容差
WEIGHT_REL_TOL = 1e-12


def _close_seq(a, b, rel):
    if len(a) != len(b):
        return False
    scale = max([abs(x) for x in a] + [abs(x) for x in b] + [1.0])
    return all(abs(x - y) <= rel * scale for x, y in zip(a, b))


def same_structure_surface(a, b):
    """两张曲面的阶数、form、控制点数、节点向量、权重是否都相同。"""
    if (a.u_degree, a.v_degree, a.nu, a.nv, a.u_form, a.v_form) != (b.u_degree, b.v_degree, b.nu, b.nv, b.u_form, b.v_form):
        return False
    if not _close_seq(a.u_knots, b.u_knots, KNOT_REL_TOL) or not _close_seq(a.v_knots, b.v_knots, KNOT_REL_TOL):
        return False
    return _close_seq(a.cvs[3::4], b.cvs[3::4], WEIGHT_REL_TOL)


def same_trims_surface(a, b):
    """裁剪数据是否完全相同（曲线条数、阶数、节点、控制点都相同）。"""
    if a.trimmed != b.trimmed or len(a.trim_curves) != len(b.trim_curves):
        return False
    for s, t in zip(a.trim_curves, b.trim_curves):
        if s.degree != t.degree or not _close_seq(s.knots, t.knots, KNOT_REL_TOL):
            return False
        if not _close_seq([x for c in s.cps for x in c], [x for c in t.cps for x in c], 1e-12):
            return False
    ma, mb = a.trim_mask, b.trim_mask
    if (ma is None) != (mb is None):
        return False
    if ma is not None:
        if ma.grid != mb.grid or bytes(ma.mask) != bytes(mb.mask) or len(ma.boundary) != len(mb.boundary):
            return False
        if any(abs(x - y) > MASK_BOUNDARY_TOL for x, y in zip(ma.boundary, mb.boundary)):
            return False
    return True


def same_structure(old, new):
    """两个节点（曲面、平面或壳）的结构是否相同：曲面张数相同，而且逐张结构相同。"""
    if old.kind != new.kind or len(old.surfaces) != len(new.surfaces) or not old.surfaces:
        return False
    return all(same_structure_surface(a, b) for a, b in zip(old.surfaces, new.surfaces))


def same_trims(old, new):
    return len(old.surfaces) == len(new.surfaces) and all(same_trims_surface(a, b) for a, b in zip(old.surfaces, new.surfaces))


def _max_disp(pa, ma, pb, mb):
    worst = 0.0
    for p, q in zip(pa, pb):
        a, b = transform_point(p, ma), transform_point(q, mb)
        d = math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)
        if d > worst:
            worst = d
    return worst


def max_cv_displacement_world(old, new):
    """世界坐标下对应控制点的最大位移（毫米）。调用前必须先确认 same_structure。"""
    if len(old.surfaces) != len(new.surfaces):
        raise ValueError("曲面张数不同，不能逐点比较")
    worst = 0.0
    for a, b in zip(old.surfaces, new.surfaces):
        if len(a.cvs) != len(b.cvs):
            raise ValueError("控制点数不同，不能逐点比较")
        worst = max(worst, _max_disp(a.points(), old.global_matrix, b.points(), new.global_matrix))
    return worst


def max_cv_displacement_world_surfaces(surfs_a, matrix_a, surfs_b, matrix_b):
    """同上，直接给曲面列表和矩阵。结构不同（控制点数不同）时返回 None。"""
    if len(surfs_a) != len(surfs_b) or any(len(x.cvs) != len(y.cvs) for x, y in zip(surfs_a, surfs_b)):
        return None
    worst = 0.0
    for x, y in zip(surfs_a, surfs_b):
        worst = max(worst, _max_disp(x.points(), matrix_a, y.points(), matrix_b))
    return worst


def same_subdiv_topology(a, b):
    """细分曲面的拓扑（顶点数、面列表）和折痕是否都相同。"""
    if len(a.verts) != len(b.verts) or a.face_counts != b.face_counts or a.face_indices != b.face_indices:
        return False
    ca, cb = sorted(a.creases), sorted(b.creases)
    return len(ca) == len(cb) and all(x[:2] == y[:2] and abs(x[2] - y[2]) <= 1e-12 for x, y in zip(ca, cb))


def max_vertex_displacement_world(old, new):
    """细分曲面控制笼顶点的最大位移（毫米）。拓扑和折痕相同时，它是极限曲面偏差的上界。"""
    if len(old.subdiv.verts) != len(new.subdiv.verts):
        raise ValueError("顶点数不同，不能逐点比较")
    return _max_disp(old.subdiv.points(), old.global_matrix, new.subdiv.points(), new.global_matrix)
