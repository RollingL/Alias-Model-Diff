# -*- coding: utf-8 -*-
"""指纹和形状描述（开发方案第 6.1、6.8 节）。只用标准库（hashlib、struct），提取时就能算。

- fp_world：类型、阶数、form、归一化节点向量（12 位有效数字）、**世界坐标**控制点（按
  quantum 取整，默认 1e-6 mm）、权重、裁剪曲线的 UV 数据，整体做 SHA-1。
  两个对象 fp_world 相同 = 完全没变；不同**不代表**有变化（可能只是重新参数化）。
- fp_local：同上，但控制点用局部坐标。fp_local 相同而 fp_world 不同 = 只是被移动了。
- 细分曲面：拓扑 + 顶点坐标 + 折痕。
- 壳、平面：Alias 整体网格化得到的三角网格（顶点坐标 + 三角形）。同一份数据两次网格化结果相同。

名称、图层、材质都不进指纹：它们的变化由附加标记（RENAMED 等）表达。
"""
from __future__ import annotations

import hashlib
import struct

from amd.model.snapshot import IDENTITY, transform_point

DEFAULT_QUANTUM_MM = 1e-6
FP_VERSION = 1


def _sig(x, digits=12):
    return float("%.*g" % (digits, x)) + 0.0          # +0.0 把 -0.0 变成 0.0


def canon_knots(knots):
    """节点向量归一化到 [0, 1]，保留 12 位有效数字。整体平移或缩放参数区间不改变指纹。"""
    lo, span = knots[0], (knots[-1] - knots[0]) or 1.0
    return [_sig((k - lo) / span) for k in knots]


def _q(x, quantum):
    return int(round(x / quantum))


def _put_floats(h, xs):
    h.update(struct.pack("<%dd" % len(xs), *xs))


def _put_ints(h, xs):
    h.update(struct.pack("<%dq" % len(xs), *xs))


def _hash_surface(h, s, matrix, quantum):
    h.update(("S|%d|%d|%d|%d|%s|%s|%d|" % (s.u_degree, s.v_degree, s.nu, s.nv, s.u_form, s.v_form, int(s.trimmed))).encode())
    _put_floats(h, canon_knots(s.u_knots))
    _put_floats(h, canon_knots(s.v_knots))
    ints, ws = [], []
    c = s.cvs
    for i in range(0, len(c), 4):
        p = transform_point((c[i], c[i + 1], c[i + 2]), matrix)
        ints.extend((_q(p[0], quantum), _q(p[1], quantum), _q(p[2], quantum)))
        ws.append(_sig(c[i + 3]))
    _put_ints(h, ints)
    _put_floats(h, ws)
    u0, us = s.u_knots[0], (s.u_knots[-1] - s.u_knots[0]) or 1.0
    v0, vs = s.v_knots[0], (s.v_knots[-1] - s.v_knots[0]) or 1.0
    for t in s.trim_curves:
        h.update(("T|%d|%d|" % (t.degree, len(t.cps))).encode())
        _put_floats(h, canon_knots(t.knots))
        flat = []
        for (u, v, w) in t.cps:
            flat.extend((_sig((u - u0) / us, 9), _sig((v - v0) / vs, 9), _sig(w)))
        _put_floats(h, flat)
    m = s.trim_mask
    if m is not None:        # 网格面积不进指纹：它只是兜底检查用的近似值
        h.update(("M|%d|%d|" % (m.grid, len(m.boundary) // 2)).encode())
        h.update(bytes(m.mask))
        _put_floats(h, [round(x, 7) for x in m.boundary])


def _hash_subdiv(h, sd, matrix, quantum):
    h.update(("D|%d|%d|%d|" % (len(sd.verts) // 3, len(sd.face_counts), len(sd.creases))).encode())
    _put_ints(h, list(sd.face_counts))
    _put_ints(h, list(sd.face_indices))
    ints = []
    for p in sd.points():
        w = transform_point(p, matrix)
        ints.extend((_q(w[0], quantum), _q(w[1], quantum), _q(w[2], quantum)))
    _put_ints(h, ints)
    for a, b, wt in sorted(sd.creases):
        h.update(struct.pack("<qqd", a, b, _sig(wt)))
    if sd.crease_weight_bag:
        _put_floats(h, [_sig(w) for w in sorted(sd.crease_weight_bag)])


def _hash_mesh(h, me, matrix, quantum):
    h.update(("G|%d|%d|" % (len(me.verts) // 3, len(me.tris) // 3)).encode())
    ints = []
    for p in me.points():
        w = transform_point(p, matrix)
        ints.extend((_q(w[0], quantum), _q(w[1], quantum), _q(w[2], quantum)))
    _put_ints(h, ints)
    _put_ints(h, list(me.tris))


def fingerprint(node, world=True, quantum=DEFAULT_QUANTUM_MM):
    """节点的指纹（40 位十六进制）。没有几何数据的节点返回 None。"""
    if not node.has_geometry():
        return None
    m = node.global_matrix if world else IDENTITY
    h = hashlib.sha1()
    h.update(("amd-fp%d|%s|%d|" % (FP_VERSION, node.kind, len(node.surfaces))).encode())
    for s in node.surfaces:
        _hash_surface(h, s, m, quantum)
    if node.subdiv is not None:
        _hash_subdiv(h, node.subdiv, m, quantum)
    if node.mesh is not None:
        _hash_mesh(h, node.mesh, m, quantum)
    return h.hexdigest()


def topology_fingerprint(sd):
    """细分曲面只看拓扑（面列表）的指纹：用来区分“只有顶点移动”和“拓扑变了”。"""
    h = hashlib.sha1()
    _put_ints(h, [len(sd.verts) // 3] + list(sd.face_counts) + list(sd.face_indices))
    return h.hexdigest()


def bbox_and_centroid(points):
    """控制点的包围盒和平均值。NURBS 曲面一定落在控制点的凸包里，所以这是一个偏大但安全的包围盒。"""
    if not points:
        return None, None
    xs, ys, zs = [p[0] for p in points], [p[1] for p in points], [p[2] for p in points]
    n = float(len(points))
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)), (sum(xs) / n, sum(ys) / n, sum(zs) / n)


def compute_derived(node, quantum=DEFAULT_QUANTUM_MM):
    """提取时调用：把指纹和形状描述填进节点记录。返回同一个节点。"""
    node.fp_world = fingerprint(node, True, quantum)
    node.fp_local = fingerprint(node, False, quantum)
    node.bbox_world, node.centroid_world = bbox_and_centroid(node.world_points()) if node.has_geometry() else (None, None)
    return node
