# -*- coding: utf-8 -*-
"""三角网格之间的近似距离（壳、以及拓扑变了的细分曲面控制笼用）。

做法：在一边的网格上取点（顶点、三角形重心、各边中点），到另一边网格的三角形量精确的点到三角形距离。
候选三角形通过“最近的几个顶点所连的三角形”来找，如果对方网格里有特别大的三角形，可能漏掉真正
最近的那个，这时结果只会偏大、不会偏小。结论一律当作“近似”。
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


def fan_triangles(face_counts, face_indices):
    """把多边形面拆成三角形（扇形拆法）。"""
    out, o = [], 0
    for c in face_counts:
        for k in range(1, c - 1):
            out.append((face_indices[o], face_indices[o + k], face_indices[o + k + 1]))
        o += c
    return np.asarray(out, dtype=int).reshape(-1, 3)


def area(V, T):
    V, T = np.asarray(V, dtype=float).reshape(-1, 3), np.asarray(T, dtype=int).reshape(-1, 3)
    return float(0.5 * np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1).sum())


def point_triangle(P, A, B, C):
    """点到三角形的距离（逐行对应，Ericson《Real-Time Collision Detection》的分区域算法）。"""
    ab, ac, ap = B - A, C - A, P - A
    d1, d2 = np.einsum("ij,ij->i", ab, ap), np.einsum("ij,ij->i", ac, ap)
    bp = P - B
    d3, d4 = np.einsum("ij,ij->i", ab, bp), np.einsum("ij,ij->i", ac, bp)
    cp = P - C
    d5, d6 = np.einsum("ij,ij->i", ab, cp), np.einsum("ij,ij->i", ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        den = va + vb + vc
        v_in, w_in = vb / den, vc / den
        t_ab = d1 / (d1 - d3)
        t_ac = d2 / (d2 - d6)
        t_bc = (d4 - d3) / ((d4 - d3) + (d5 - d6))
    Q = A + ab * v_in[:, None] + ac * w_in[:, None]                         # 落在三角形内部
    bad = ~np.isfinite(Q).all(axis=1)                                       # 退化三角形
    Q[bad] = A[bad]
    m = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0); Q[m] = (B + (C - B) * t_bc[:, None])[m]
    m = (vb <= 0) & (d2 >= 0) & (d6 <= 0); Q[m] = (A + ac * t_ac[:, None])[m]
    m = (vc <= 0) & (d1 >= 0) & (d3 <= 0); Q[m] = (A + ab * t_ab[:, None])[m]
    m = (d6 >= 0) & (d5 <= d6); Q[m] = C[m]
    m = (d3 >= 0) & (d4 <= d3); Q[m] = B[m]
    m = (d1 <= 0) & (d2 <= 0); Q[m] = A[m]
    Q[~np.isfinite(Q).all(axis=1)] = A[~np.isfinite(Q).all(axis=1)]
    return np.linalg.norm(P - Q, axis=1)


class Mesh(object):
    def __init__(self, V, T):
        self.V = np.asarray(V, dtype=float).reshape(-1, 3)
        self.T = np.asarray(T, dtype=int).reshape(-1, 3)
        self.tree = cKDTree(self.V)
        order = np.argsort(self.T.ravel(), kind="stable")
        self._tri_of = order // 3                                           # 按顶点排好的三角形编号
        self._start = np.searchsorted(self.T.ravel()[order], np.arange(self.V.shape[0] + 1))

    def samples(self):
        A, B, C = self.V[self.T[:, 0]], self.V[self.T[:, 1]], self.V[self.T[:, 2]]
        return np.concatenate([self.V, (A + B + C) / 3.0, (A + B) / 2.0, (B + C) / 2.0, (C + A) / 2.0])

    def distance(self, P, k=6):
        """P 中每个点到网格的距离。"""
        P = np.asarray(P, dtype=float).reshape(-1, 3)
        k = min(k, self.V.shape[0])
        dv, nn = self.tree.query(P, k=k)
        nn, best = nn.reshape(P.shape[0], k), dv.reshape(P.shape[0], k)[:, 0].copy()
        if self.T.shape[0] == 0:
            return best
        cnt = self._start[nn + 1] - self._start[nn]
        for col in range(k):
            for r in range(int(cnt[:, col].max()) if cnt.size else 0):
                sel = np.nonzero(cnt[:, col] > r)[0]
                tri = self.T[self._tri_of[self._start[nn[sel, col]] + r]]
                d = point_triangle(P[sel], self.V[tri[:, 0]], self.V[tri[:, 1]], self.V[tri[:, 2]])
                best[sel] = np.minimum(best[sel], d)
        return best


def mesh_distance(Va, Ta, Vb, Tb):
    """两个网格之间的双向近似距离：返回 (最大值, a→b 最大值, b→a 最大值)。"""
    a, b = Mesh(Va, Ta), Mesh(Vb, Tb)
    ab, ba = float(b.distance(a.samples()).max()), float(a.distance(b.samples()).max())
    return max(ab, ba), ab, ba
