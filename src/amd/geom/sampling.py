# -*- coding: utf-8 -*-
"""采样（开发方案第 6.4 节第 1 条）：每个节点区间放 k×k 个点（含区间两端），并保证三维间距不超过 max_spacing。"""
from __future__ import annotations

import math

import numpy as np


def _axis(U, p, n, k):
    # 每个节点区间 k 等分，区间两端都取到：偏差最大的地方常常就在曲面的边上或角上（例如只动了角点）
    ks = np.unique(U[p:n + 1])
    t = np.arange(k) / float(k)
    return np.append((ks[:-1, None] + (ks[1:] - ks[:-1])[:, None] * t[None, :]).ravel(), ks[-1])


def sample_surface(S, per_span=4, max_spacing=2.0, max_points=200000):
    """返回 (u, v, capped)。u、v 是摊平的一维数组（形状相同）；capped 表示点数碰到了上限，
    实际间距可能大于 max_spacing。先按 per_span 放点，量一下相邻点的三维距离，太稀就整体加密。"""
    ku = kv = int(per_span)
    a, b = _axis(S.U, S.pu, S.nu, ku), _axis(S.V, S.pv, S.nv, kv)
    uu, vv = np.meshgrid(a, b, indexing="ij")
    P = S.point(uu.ravel(), vv.ravel()).reshape(a.size, b.size, 3)
    su = float(np.linalg.norm(P[1:] - P[:-1], axis=2).max()) if a.size > 1 else 0.0
    sv = float(np.linalg.norm(P[:, 1:] - P[:, :-1], axis=2).max()) if b.size > 1 else 0.0
    capped = False
    if max_spacing and max_spacing > 0:
        fu = max(1, int(math.ceil(su / max_spacing)))
        fv = max(1, int(math.ceil(sv / max_spacing)))
        total = a.size * fu * b.size * fv
        if total > max_points:
            capped = True
            shrink = math.sqrt(max_points / float(total))
            fu, fv = max(1, int(fu * shrink)), max(1, int(fv * shrink))
        if fu > 1 or fv > 1:
            a, b = _axis(S.U, S.pu, S.nu, ku * fu), _axis(S.V, S.pv, S.nv, kv * fv)
            uu, vv = np.meshgrid(a, b, indexing="ij")
    return uu.ravel(), vv.ravel(), capped


def local_grid(S, u, v, hu, hv, n=9):
    """在 (u, v) 周围 ±hu、±hv 的小范围里放 n×n 个点（限制在定义域内）。u、v 是数组，返回摊平的数组。"""
    t = np.linspace(-1.0, 1.0, n)
    du, dv = np.meshgrid(t * hu, t * hv, indexing="ij")
    uu = np.clip(np.asarray(u)[:, None] + du.ravel()[None, :], S.u0, S.u1)
    vv = np.clip(np.asarray(v)[:, None] + dv.ravel()[None, :], S.v0, S.v1)
    return uu.ravel(), vv.ravel()
