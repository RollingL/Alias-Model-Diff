# -*- coding: utf-8 -*-
"""纯标准库的 NURBS 求值（de Boor），作为全项目的**参考实现**（开发方案第 10.4 节）。

输入是快照里的统一约定（标准节点向量、没乘过权重的控制点）。速度不快，用于校验、自测和
小规模计算；大批量采样以后由 numpy 版本负责，并用这里的结果做对照。
"""
from __future__ import annotations

import math


def find_span(n, p, u, U):
    """n = 控制点数 - 1。返回 u 所在的节点区间下标（u 超出范围时夹到两端）。"""
    if u >= U[n + 1]:
        return n
    if u <= U[p]:
        return p
    lo, hi = p, n + 1
    mid = (lo + hi) // 2
    while u < U[mid] or u >= U[mid + 1]:
        if u < U[mid]:
            hi = mid
        else:
            lo = mid
        mid = (lo + hi) // 2
    return mid


def basis_funs(i, u, p, U):
    """区间 i 上 p+1 个不为零的基函数值。"""
    N = [0.0] * (p + 1)
    left = [0.0] * (p + 1)
    right = [0.0] * (p + 1)
    N[0] = 1.0
    for j in range(1, p + 1):
        left[j] = u - U[i + 1 - j]
        right[j] = U[i + j] - u
        saved = 0.0
        for r in range(j):
            den = right[r + 1] + left[j - r]
            t = N[r] / den if den != 0.0 else 0.0
            N[r] = saved + right[r + 1] * t
            saved = left[j - r] * t
        N[j] = saved
    return N


def domain(knots, degree):
    return knots[degree], knots[len(knots) - degree - 1]


def surface_point(s, u, v):
    """曲面上的一点（局部坐标）。s 是 SurfaceData。"""
    pu, pv = s.u_degree, s.v_degree
    su = find_span(s.nu - 1, pu, u, s.u_knots)
    sv = find_span(s.nv - 1, pv, v, s.v_knots)
    Nu, Nv = basis_funs(su, u, pu, s.u_knots), basis_funs(sv, v, pv, s.v_knots)
    c, nv = s.cvs, s.nv
    x = y = z = w = 0.0
    for a in range(pu + 1):
        row = (su - pu + a) * nv
        for b in range(pv + 1):
            o = (row + sv - pv + b) * 4
            f = Nu[a] * Nv[b] * c[o + 3]
            x += f * c[o]; y += f * c[o + 1]; z += f * c[o + 2]; w += f
    return (x / w, y / w, z / w)


def surface_normal(s, u, v, h=1e-6):
    """单位法线（U 方向切线 × V 方向切线），用中心差分。退化处返回 None。"""
    u0, u1 = domain(s.u_knots, s.u_degree)
    v0, v1 = domain(s.v_knots, s.v_degree)
    du, dv = h * (u1 - u0), h * (v1 - v0)
    ua, ub = max(u0, u - du), min(u1, u + du)
    va, vb = max(v0, v - dv), min(v1, v + dv)
    a, b = surface_point(s, ua, v), surface_point(s, ub, v)
    c, d = surface_point(s, u, va), surface_point(s, u, vb)
    tu = [(b[i] - a[i]) for i in range(3)]
    tv = [(d[i] - c[i]) for i in range(3)]
    n = (tu[1] * tv[2] - tu[2] * tv[1], tu[2] * tv[0] - tu[0] * tv[2], tu[0] * tv[1] - tu[1] * tv[0])
    L = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
    return (n[0] / L, n[1] / L, n[2] / L) if L > 0.0 else None


def curve_point_uv(t_curve, t):
    """裁剪曲线（UV 空间）上的一点。t_curve 是 TrimCurve。"""
    p, U, P = t_curve.degree, t_curve.knots, t_curve.cps
    s = find_span(len(P) - 1, p, t, U)
    N = basis_funs(s, t, p, U)
    x = y = w = 0.0
    for a in range(p + 1):
        c = P[s - p + a]
        f = N[a] * c[2]
        x += f * c[0]; y += f * c[1]; w += f
    return (x / w, y / w)


def sample_grid(s, per_span=4):
    """每个节点区间放 per_span 个参数值（区间中点式分布），返回 (u 列表, v 列表)。"""
    def params(knots, degree):
        lo, hi = domain(knots, degree)
        ks = sorted(set(k for k in knots if lo <= k <= hi))
        out = []
        for a, b in zip(ks, ks[1:]):
            out.extend(a + (b - a) * (i + 0.5) / per_span for i in range(per_span))
        return out
    return params(s.u_knots, s.u_degree), params(s.v_knots, s.v_degree)
