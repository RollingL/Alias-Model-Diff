#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在开发机上生成合成快照（不需要 Alias），覆盖开发方案第 14.1 节的场景 S01–S23。

每个场景生成一对快照（旧版本、新版本）和一份标准答案 expected.json，用来测试
配对、分类、报告这些不依赖 Alias 的模块。

    python tools/synth_snapshot.py --out synth_out               # 全部场景
    python tools/synth_snapshot.py --out synth_out --scenario S05
    python tools/synth_snapshot.py --out synth_out --scenario S18 --scale 2000

说明:
- 这里直接构造“统一约定”下的快照（见 src/amd/model/snapshot.py），所以**不验证** Alias 的
  读取约定；那部分由部署机上的探针和 synth_wire.py 负责。
- S22（细分曲面倒角）在这里用“把一个四边面拆成两个三角面”代替，只代表“拓扑变了”。
- S23（对称图层）在快照层面的含义是：镜像出来的几何不进快照，所以新旧完全相同。
- S17（零件标记迁移）只给出改名并换了父组的那个组，零件定义的格式等零件模块实现时再补。
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from amd.alias_io import extract                                    # noqa: E402
from amd.geom.fingerprint import compute_derived                     # noqa: E402
from amd.model import store                                          # noqa: E402
from amd.model.snapshot import (IDENTITY, NodeRecord, Snapshot, SubdivData, SurfaceData, TrimCurve,  # noqa: E402
                                matmul, translation)

TOL_MM = 0.01
_SQ = math.sqrt(0.5)
_CIRCLE = [(1, 0, 1), (1, 1, _SQ), (0, 1, 1), (-1, 1, _SQ), (-1, 0, 1), (-1, -1, _SQ), (0, -1, 1), (1, -1, _SQ), (1, 0, 1)]
_CIRCLE_KNOTS = [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4]


# ----------------------------------------------------------------------
# 场景树（可变），最后压平成快照
# ----------------------------------------------------------------------
class N(object):
    """场景树里的一个节点。"""

    def __init__(self, name, kind="group", local=IDENTITY, surfaces=None, subdiv=None, layer="DefaultLayer",
                 layer_number=0, shader=None, children=None, has_history=False):
        self.name, self.kind, self.local = name, kind, tuple(local)
        self.surfaces, self.subdiv = surfaces or [], subdiv
        self.layer, self.layer_number, self.shader = layer, layer_number, shader
        self.children, self.has_history = children or [], has_history

    def find(self, name):
        """按名称找第一个节点（深度优先）。返回 (节点, 上级)；根的上级是 None。"""
        stack = [(self, None)]
        while stack:
            n, p = stack.pop()
            if n.name == name:
                return n, p
            stack.extend((c, n) for c in reversed(n.children))
        raise KeyError(name)

    def walk(self):
        yield self
        for c in self.children:
            for x in c.walk():
                yield x


def flatten(roots, meta=None):
    """场景树 → 快照。NodeKey 按深度优先的兄弟序号生成，全局矩阵 = 局部矩阵 × 上级的全局矩阵。"""
    nodes = []

    def rec(n, key, names, parent_global):
        g = matmul(n.local, parent_global)
        rec_ = NodeRecord(key=key, names=names + (n.name,), kind=n.kind, type_name="Synth" + n.kind.capitalize(),
                          local_matrix=n.local, global_matrix=g, layer=n.layer, layer_number=n.layer_number,
                          shader=n.shader, has_history=n.has_history,
                          surfaces=copy.deepcopy(n.surfaces), subdiv=copy.deepcopy(n.subdiv))
        nodes.append(compute_derived(rec_))
        for i, c in enumerate(n.children):
            rec(c, key + (i,), names + (n.name,), g)

    for i, r in enumerate(roots):
        rec(r, (i,), (), IDENTITY)
    snap = Snapshot(nodes, dict(meta or {}, generator="synth_snapshot", units="mm"))
    snap.validate()
    return snap


# ----------------------------------------------------------------------
# 几何
# ----------------------------------------------------------------------
def clamped_knots(n, p):
    """n 个控制点、p 阶的均匀夹紧节点向量（长度 n+p+1）。"""
    inner = n - p - 1
    return [0.0] * (p + 1) + [float(i + 1) for i in range(inner)] + [float(inner + 1)] * (p + 1)


def rand_surface(rng, nu=5, nv=4, pu=3, pv=3, size=100.0, rational=False):
    """一张起伏的随机曲面，大约 size × size 毫米。"""
    cvs = []
    a, b, ph = rng.uniform(3, 12), rng.uniform(3, 12), rng.uniform(0, 6.28)
    for i in range(nu):
        for j in range(nv):
            x, y = size * i / (nu - 1), size * j / (nv - 1)
            z = a * math.sin(0.03 * x + ph) + b * math.cos(0.025 * y + ph) + rng.uniform(-1, 1)
            w = rng.uniform(0.6, 1.6) if rational and 0 < i < nu - 1 and 0 < j < nv - 1 else 1.0
            cvs.extend((x, y, z, w))
    return SurfaceData(pu, pv, nu, nv, clamped_knots(nu, pu), clamped_knots(nv, pv), cvs)


def add_circle_trim(s, cu=0.5, cv=0.5, r=0.3):
    """加一条圆形裁剪曲线（圆心和半径是参数区间的比例）。"""
    u0, u1, v0, v1 = s.u_knots[0], s.u_knots[-1], s.v_knots[0], s.v_knots[-1]
    cps = [(u0 + (u1 - u0) * (cu + r * x), v0 + (v1 - v0) * (cv + r * y), w) for (x, y, w) in _CIRCLE]
    s.trim_curves.append(TrimCurve(2, [float(k) for k in _CIRCLE_KNOTS], cps))
    s.trimmed = True
    # 和真实提取一样，再给一份“可见区域图”（圆内可见），用的是提取程序的同一个撒点算法

    class _Shim(object):
        @staticmethod
        def is_point_active(u, v):
            return 1 if ((u - u0) / (u1 - u0) - cu) ** 2 + ((v - v0) / (v1 - v0) - cv) ** 2 < r * r else 0
    s.trim_mask = extract.trim_mask(_Shim, u0, u1, v0, v1)
    return s


def cube_subdiv(size=40.0):
    h = float(size)
    verts = [0, 0, 0, h, 0, 0, h, h, 0, 0, h, 0, 0, 0, h, h, 0, h, h, h, h, 0, h, h]
    idx = [0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7]
    return SubdivData([float(v) for v in verts], [4] * 6, idx, [(0, 1, 0.5), (4, 5, 1.0)])


def insert_knot_u(s, u):
    """在 U 方向插入一个节点（Boehm 算法，齐次坐标下做）。曲面形状不变，控制点和节点向量变了。"""
    p, U, n = s.u_degree, s.u_knots, s.nu
    k = max(i for i in range(len(U) - 1) if U[i] <= u < U[i + 1])
    rows = [[s.cv(i, j) for j in range(s.nv)] for i in range(n)]
    hom = [[(c[0] * c[3], c[1] * c[3], c[2] * c[3], c[3]) for c in r] for r in rows]
    new = []
    for i in range(n + 1):
        if i <= k - p:
            new.append(hom[i])
        elif i > k:
            new.append(hom[i - 1])
        else:
            a = (u - U[i]) / (U[i + p] - U[i])
            new.append([tuple((1 - a) * q0[t] + a * q1[t] for t in range(4)) for q0, q1 in zip(hom[i - 1], hom[i])])
    cvs = []
    for r in new:
        for c in r:
            cvs.extend((c[0] / c[3], c[1] / c[3], c[2] / c[3], c[3]))
    return SurfaceData(p, s.v_degree, n + 1, s.nv, U[:k + 1] + [float(u)] + U[k + 1:], list(s.v_knots), cvs,
                       s.u_form, s.v_form, s.trimmed, copy.deepcopy(s.trim_curves), copy.deepcopy(s.trim_mask))


def reverse_u(s):
    """反转 U 方向：形状不变，法线方向反了。"""
    rows = [[s.cv(i, j) for j in range(s.nv)] for i in range(s.nu)][::-1]
    lo, hi = s.u_knots[0], s.u_knots[-1]
    trims = [TrimCurve(t.degree, list(t.knots), [(lo + hi - u, v, w) for (u, v, w) in t.cps]) for t in s.trim_curves]
    return SurfaceData(s.u_degree, s.v_degree, s.nu, s.nv, [lo + hi - k for k in reversed(s.u_knots)], list(s.v_knots),
                       [x for r in rows for c in r for x in c], s.u_form, s.v_form, s.trimmed, trims)


def eval_surface(s, u, v):
    """求曲面上一点（局部坐标）。只给测试用的参考实现，递归定义，慢但直接。"""
    def basis(i, p, t, K):
        if p == 0:
            last = K[i + 1] == K[-1] and t == K[-1]
            return 1.0 if (K[i] <= t < K[i + 1] or (last and K[i] < K[i + 1])) else 0.0
        a = (t - K[i]) / (K[i + p] - K[i]) * basis(i, p - 1, t, K) if K[i + p] != K[i] else 0.0
        b = (K[i + p + 1] - t) / (K[i + p + 1] - K[i + 1]) * basis(i + 1, p - 1, t, K) if K[i + p + 1] != K[i + 1] else 0.0
        return a + b
    x = y = z = w = 0.0
    for i in range(s.nu):
        bu = basis(i, s.u_degree, u, s.u_knots)
        if bu:
            for j in range(s.nv):
                c = s.cv(i, j)
                f = bu * basis(j, s.v_degree, v, s.v_knots) * c[3]
                x += f * c[0]; y += f * c[1]; z += f * c[2]; w += f
    return (x / w, y / w, z / w)


def rot_z(deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return (c, s, 0.0, 0.0, -s, c, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


# ----------------------------------------------------------------------
# 基础场景
# ----------------------------------------------------------------------
def base_scene(rng, parts=4, per_part=5):
    """几个零件组，每组若干曲面（含有理的、带裁剪的、带历史的），外加一个壳、一个细分曲面、一条曲线。"""
    roots = []
    for g in range(parts):
        grp = N("part_%s" % "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[g % 26] + ("" if g < 26 else str(g)),
                local=translation(300.0 * g, 0.0, 0.0))
        for i in range(per_part):
            s = rand_surface(rng, rational=(i % 3 == 1))
            if i % 4 == 2:
                add_circle_trim(s)
            grp.children.append(N("%s_srf_%d" % (grp.name, i), "surface", local=translation(0.0, 150.0 * i, 0.0),
                                  surfaces=[s], layer="Body", layer_number=1, shader="paint" if i % 2 else None,
                                  has_history=(i % 5 == 3)))
        roots.append(grp)
    misc = N("misc")
    misc.children.append(N("shell_1", "shell", surfaces=[rand_surface(rng) for _ in range(3)], layer="Body", layer_number=1))
    misc.children.append(N("subd_1", "subdiv", local=translation(0.0, 0.0, 200.0), subdiv=cube_subdiv()))
    misc.children.append(N("curve_1", "curve"))
    roots.append(misc)
    return roots


def _row(old=None, new=None, status="UNCHANGED", flags=(), note=""):
    return {"old": old, "new": new, "status": status, "flags": sorted(flags), "note": note}


def _move_cv(root_list, name, d):
    """把曲面的角点控制点沿 Z 移动 d。角点处基函数等于 1，所以曲面的实际最大偏差正好是 d。"""
    for r in root_list:
        try:
            n, _ = r.find(name)
        except KeyError:
            continue
        c = n.surfaces[0].cv(0, 0)
        n.surfaces[0].set_cv(0, 0, (c[0], c[1], c[2] + d, c[3]))
        return
    raise KeyError(name)


def _find(roots, name):
    for r in roots:
        try:
            return r.find(name) + (r,)
        except KeyError:
            pass
    raise KeyError(name)


# ----------------------------------------------------------------------
# 场景。每个函数原地修改 new（旧版本的深拷贝），返回标准答案里“不是 UNCHANGED 无标记”的那些行。
# 路径写的是名称路径；没列出的几何叶子都应该是 UNCHANGED 且没有附加标记。
# ----------------------------------------------------------------------
def s01(new, rng):
    return []


def s02(new, rng):
    _find(new, "part_A_srf_0")[0].name = "renamed_srf"
    _find(new, "part_B")[0].name = "part_B_renamed"
    rows = [_row("part_A/part_A_srf_0", "part_A/renamed_srf", flags=["RENAMED"])]
    rows += [_row("part_B/part_B_srf_%d" % i, "part_B_renamed/part_B_srf_%d" % i, note="上级组改名，自身名称没变")
             for i in range(5)]
    return rows


def s03(new, rng):
    n, p, _ = _find(new, "part_A_srf_1")
    dst = _find(new, "part_B")[0]
    p.children.remove(n)
    n.local = matmul(n.local, translation(-300.0, 0.0, 0.0))        # 抵消两个组之间的平移，世界位置不变
    dst.children.append(n)
    return [_row("part_A/part_A_srf_1", "part_B/part_A_srf_1", flags=["REPARENTED"])]


def s04(new, rng):
    g = _find(new, "part_C")[0]
    g.local = matmul(matmul(rot_z(10.0), translation(5.0, -3.0, 2.0)), g.local)
    return [_row("part_C/part_C_srf_%d" % i, "part_C/part_C_srf_%d" % i, "MOVED") for i in range(5)]


def s05(new, rng):
    _move_cv(new, "part_A_srf_0", 0.5 * TOL_MM)
    _move_cv(new, "part_A_srf_1", 2.0 * TOL_MM)
    _move_cv(new, "part_A_srf_3", 1.0)
    return [_row("part_A/part_A_srf_0", "part_A/part_A_srf_0", "WITHIN_TOL", note="最大偏差 0.005 mm"),
            _row("part_A/part_A_srf_1", "part_A/part_A_srf_1", "GEOMETRY_MODIFIED", note="最大偏差 0.02 mm"),
            _row("part_A/part_A_srf_3", "part_A/part_A_srf_3", "GEOMETRY_MODIFIED", note="最大偏差 1 mm")]


def s06(new, rng):
    n = _find(new, "part_B_srf_0")[0]
    n.surfaces[0] = insert_knot_u(n.surfaces[0], 0.5)
    return [_row("part_B/part_B_srf_0", "part_B/part_B_srf_0", "WITHIN_TOL", ["reparameterized"], "形状完全相同，只是多了一个节点")]


def s07(new, rng):
    s = _find(new, "part_A_srf_2")[0].surfaces[0]
    s.trim_curves, s.trimmed, s.trim_mask = [], False, None
    return [_row("part_A/part_A_srf_2", "part_A/part_A_srf_2", "TRIM_MODIFIED")]


def s08(new, rng):
    n, p, _ = _find(new, "part_B_srf_4")
    p.children.remove(n)
    return [_row("part_B/part_B_srf_4", None, "DELETED")]


def s09(new, rng):
    _find(new, "part_D")[0].children.append(
        N("brand_new_srf", "surface", local=translation(0.0, 900.0, 50.0), surfaces=[rand_surface(rng)], layer="Body", layer_number=1))
    return [_row(None, "part_D/brand_new_srf", "ADDED")]


def s10(new, rng):
    n, p, _ = _find(new, "part_A_srf_0")
    dup = copy.deepcopy(n)
    dup.name = "part_A_srf_0_copy"
    p.children.append(dup)
    return [_row(None, "part_A/part_A_srf_0_copy", "ADDED", note="与 part_A_srf_0 完全重叠；原面仍是 UNCHANGED")]


def s11(new, rng):
    a, b = _find(new, "part_A_srf_0")[0], _find(new, "part_A_srf_1")[0]
    a.layer, a.layer_number = "Trim", 2
    b.shader = "chrome"
    return [_row("part_A/part_A_srf_0", "part_A/part_A_srf_0", flags=["LAYER_CHANGED"], note="默认不导出"),
            _row("part_A/part_A_srf_1", "part_A/part_A_srf_1", flags=["SHADER_CHANGED"], note="默认不导出")]


def _add_clones(roots, rng, count=100):
    proto = rand_surface(rng, size=20.0)
    g = N("clips")
    for i in range(count):
        g.children.append(N("clip_%03d" % i, "surface", local=translation(30.0 * (i % 10), 30.0 * (i // 10), 400.0),
                            surfaces=[copy.deepcopy(proto)]))
    roots.append(g)


def s12(new, rng):
    _move_cv(new, "clip_042", 0.5)
    return [_row("clips/clip_042", "clips/clip_042", "GEOMETRY_MODIFIED")]


def s13(new, rng):
    a, b = _find(new, "twin_1")[0], _find(new, "twin_2")[0]
    a.local, b.local = b.local, a.local
    return [_row("twin_%d/twin_srf_%d" % (g, i), "twin_%d/twin_srf_%d" % (g, i), "UNCHANGED_OR_MOVED", note="两个相同零件互换位置：不能报新增、删除或几何修改；"
                 "配到同名的（MOVED）或同位置的（改名）都可以接受")
            for g in (1, 2) for i in range(3)]


def s14(new, rng):
    n = _find(new, "part_C_srf_0")[0]
    n.surfaces[0] = reverse_u(n.surfaces[0])
    return [_row("part_C/part_C_srf_0", "part_C/part_C_srf_0", "WITHIN_TOL", ["NORMAL_FLIPPED", "reparameterized"])]


def s15(new, rng):
    s = _find(new, "shell_1")[0].surfaces[1]
    c = s.cv(0, 0)
    s.set_cv(0, 0, (c[0], c[1], c[2] + 1.0, c[3]))
    return [_row("misc/shell_1", "misc/shell_1", "GEOMETRY_MODIFIED", note="壳里第 2 张面被修改，整个壳算修改")]


def s16(new, rng):
    n = _find(new, "surface#12")[0]
    n.surfaces[0] = rand_surface(rng, nu=7, nv=6, size=60.0)
    n.local = translation(500.0, 500.0, 300.0)
    return [_row("part_D/surface#12", None, "DELETED", note="自动名对象被删除"),
            _row(None, "part_D/surface#12", "ADDED", note="同名但形状和位置都不同，不能配成“修改”")]


def s17(new, rng):
    n, _, root = _find(new, "part_B")
    new.remove(root)
    n.name = "door_inner"
    _find(new, "misc")[0].children.append(n)
    return [_row("part_B/part_B_srf_%d" % i, "misc/door_inner/part_B_srf_%d" % i,
                 note="零件组 part_B 改名为 door_inner 并移到 misc 下（换父组的是这个组，曲面仍在原来的组里）；零件标记应跟着迁移") for i in range(5)]


def s19(new, rng):
    return []


def s20(new, rng):
    a, b = _find(new, "subd_1")[0].subdiv, _find(new, "subd_2")[0].subdiv
    a.verts[2] += 0.5 * TOL_MM
    b.verts[2] += 1.0
    return [_row("misc/subd_1", "misc/subd_1", "WITHIN_TOL", note="顶点位移 0.005 mm，极限曲面偏差不会超过它"),
            _row("misc/subd_2", "misc/subd_2", "GEOMETRY_MODIFIED", note="顶点位移 1 mm")]


def s21(new, rng):
    sd = _find(new, "subd_1")[0].subdiv
    sd.creases[0] = (sd.creases[0][0], sd.creases[0][1], 0.9)
    return [_row("misc/subd_1", "misc/subd_1", "GEOMETRY_MODIFIED", note="折痕变化")]


def s22(new, rng):
    sd = _find(new, "subd_1")[0].subdiv
    quad = sd.face_indices[:4]
    sd.face_counts = [3, 3] + sd.face_counts[1:]
    sd.face_indices = [quad[0], quad[1], quad[2], quad[0], quad[2], quad[3]] + sd.face_indices[4:]
    return [_row("misc/subd_1", "misc/subd_1", "GEOMETRY_MODIFIED", note="拓扑变化")]


def s23(new, rng):
    return []


def _prep_twins(roots, rng):
    protos = [rand_surface(rng, size=50.0) for _ in range(3)]
    for g in (1, 2):
        grp = N("twin_%d" % g, local=translation(0.0, -400.0 * g, 0.0))
        for i, s in enumerate(protos):
            grp.children.append(N("twin_srf_%d" % i, "surface", local=translation(70.0 * i, 0.0, 0.0), surfaces=[copy.deepcopy(s)]))
        roots.append(grp)


def _prep_auto(roots, rng):
    _find(roots, "part_D")[0].children.append(N("surface#12", "surface", local=translation(0.0, 800.0, 0.0), surfaces=[rand_surface(rng)]))


def _prep_subd2(roots, rng):
    _find(roots, "misc")[0].children.append(N("subd_2", "subdiv", local=translation(100.0, 0.0, 200.0), subdiv=cube_subdiv(30.0)))


def _prep_sym(roots, rng):
    for n in _find(roots, "part_A")[0].children:
        n.layer, n.layer_number = "SymLayer", 3


SCENARIOS = {
    "S01": ("原样另存", s01, None), "S02": ("曲面改名、组改名", s02, None), "S03": ("曲面移到另一个组", s03, None),
    "S04": ("平移、旋转一个零件组", s04, None), "S05": ("移动单个控制点", s05, None),
    "S06": ("只重新参数化", s06, None), "S07": ("去掉裁剪", s07, None), "S08": ("删除曲面", s08, None),
    "S09": ("新增曲面", s09, None), "S10": ("复制出一张完全重叠的面", s10, None), "S11": ("改图层、改材质", s11, None),
    "S12": ("100 个相同的小件，其中一个被修改", s12, _add_clones), "S13": ("两个形状相同的零件互换位置", s13, _prep_twins),
    "S14": ("反转曲面方向", s14, None), "S15": ("壳内一个面被修改", s15, None),
    "S16": ("自动名曲面被删除后又新建了同名但不同形状的面", s16, _prep_auto),
    "S17": ("零件组改名并移到别的父组下", s17, None), "S18": ("大规模压力测试", s01, None),
    "S19": ("细分曲面原样另存", s19, None), "S20": ("细分曲面移动一个控制顶点", s20, _prep_subd2),
    "S21": ("细分曲面修改折痕权重", s21, None), "S22": ("细分曲面拓扑变化", s22, None),
    "S23": ("对称图层上的零件不变", s23, _prep_sym),
}


def build(sid, seed=1, scale=200):
    """生成一个场景。返回 (旧快照, 新快照, 标准答案)。scale 只对 S18 有效：曲面的大致数量。"""
    title, change, prep = SCENARIOS[sid]
    rng = random.Random("%s-%d" % (sid, seed))
    if sid == "S18":
        old = base_scene(rng, parts=max(1, scale // 20), per_part=20)
    else:
        old = base_scene(rng)
    if prep:
        prep(old, rng)
    new = copy.deepcopy(old)
    rows = change(new, rng)
    so = flatten(old, {"scenario": sid, "version": "old"})
    sn = flatten(new, {"scenario": sid, "version": "new"})
    expected = {"scenario": sid, "title": title, "tol_mm": TOL_MM, "seed": seed,
                "default": {"status": "UNCHANGED", "flags": []},
                "rows": rows,
                "old_leaves": len(so.leaves()), "new_leaves": len(sn.leaves())}
    return so, sn, expected


def write_scenario(out_dir, sid, seed=1, scale=200):
    so, sn, exp = build(sid, seed, scale)
    d = os.path.join(out_dir, sid)
    os.makedirs(d, exist_ok=True)
    store.write_snapshot(os.path.join(d, "old.amdsnap"), so)
    store.write_snapshot(os.path.join(d, "new.amdsnap"), sn)
    with open(os.path.join(d, "expected.json"), "w", encoding="utf-8") as f:
        json.dump(exp, f, ensure_ascii=False, indent=1)
    return d, exp


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成合成快照和标准答案（不需要 Alias）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--scenario", default="all", help="S01..S23 或 all（all 不含压力测试 S18）")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--scale", type=int, default=200, help="S18 的曲面数量")
    args = ap.parse_args(argv)
    ids = [s for s in sorted(SCENARIOS) if s != "S18"] if args.scenario == "all" else [args.scenario.upper()]
    for sid in ids:
        if sid not in SCENARIOS:
            print("unknown scenario: %s" % sid)
            return 2
        d, exp = write_scenario(args.out, sid, args.seed, args.scale)
        print("%s  old=%d new=%d rows=%d  -> %s" % (sid, exp["old_leaves"], exp["new_leaves"], len(exp["rows"]), d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
