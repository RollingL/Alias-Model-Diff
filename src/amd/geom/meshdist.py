# -*- coding: utf-8 -*-
"""三角网格之间的近似距离（壳、以及拓扑变了的细分曲面控制笼用）。

做法：在一边的网格上取点（顶点、三角形重心、各边中点），到另一边网格的三角形量精确的点到三角形距离。
网格只是曲面的近似（有弦高误差），取点也有限，所以结论一律当作“近似”。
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


def _refine(V, T, h):
    """把最长边超过 h 的三角形从最长边中点一分为二，直到都不超过 h。细长的三角形会让“附近的三角形”很难找全。"""
    V = [V]
    n = V[0].shape[0]
    done = []
    for _ in range(40):
        P = np.concatenate(V) if len(V) > 1 else V[0]
        V = [P]
        A, B, C = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
        L = np.stack([np.linalg.norm(B - C, axis=1), np.linalg.norm(C - A, axis=1), np.linalg.norm(A - B, axis=1)], axis=1)
        k = np.argmax(L, axis=1)                     # 最长边对着第 k 个顶点
        big = L[np.arange(T.shape[0]), k] > h
        done.append(T[~big])
        if not big.any():
            break
        Tb, kb = T[big], k[big]
        r = np.arange(Tb.shape[0])
        a, b, c = Tb[r, kb], Tb[r, (kb + 1) % 3], Tb[r, (kb + 2) % 3]
        mid = 0.5 * (P[b] + P[c])
        mi = n + np.arange(mid.shape[0])
        n += mid.shape[0]
        V.append(mid)
        T = np.concatenate([np.stack([a, b, mi], axis=1), np.stack([a, mi, c], axis=1)])
    else:
        done.append(T)
    return (np.concatenate(V) if len(V) > 1 else V[0]), np.concatenate(done)


class Mesh(object):
    """查询用的网格。内部先把过长的三角形细分，再用“重心的 KD 树 + 最大半径”找全所有可能最近的三角形，
    所以算出的点到网格距离是精确的（相对于这个网格本身）。"""

    def __init__(self, V, T):
        self.V0 = np.asarray(V, dtype=float).reshape(-1, 3)
        self.T0 = np.asarray(T, dtype=int).reshape(-1, 3)
        self.vtree = cKDTree(self.V0)
        if self.T0.shape[0]:
            A, B, C = self.V0[self.T0[:, 0]], self.V0[self.T0[:, 1]], self.V0[self.T0[:, 2]]
            edge = np.concatenate([np.linalg.norm(A - B, axis=1), np.linalg.norm(B - C, axis=1), np.linalg.norm(C - A, axis=1)])
            diag = float(np.linalg.norm(self.V0.max(axis=0) - self.V0.min(axis=0)))
            h = max(2.0 * float(np.median(edge)), diag / 300.0, 1e-9)
            self.V, self.T = _refine(self.V0, self.T0, h)
            A, B, C = self.V[self.T[:, 0]], self.V[self.T[:, 1]], self.V[self.T[:, 2]]
            cen = (A + B + C) / 3.0
            self.rmax = float(max(np.linalg.norm(A - cen, axis=1).max(), np.linalg.norm(B - cen, axis=1).max(),
                                  np.linalg.norm(C - cen, axis=1).max()))
            self.ctree = cKDTree(cen)

    def samples(self):
        A, B, C = self.V0[self.T0[:, 0]], self.V0[self.T0[:, 1]], self.V0[self.T0[:, 2]]
        return np.concatenate([self.V0, (A + B + C) / 3.0, (A + B) / 2.0, (B + C) / 2.0, (C + A) / 2.0])

    def distance(self, P, chunk=20000):
        """P 中每个点到网格的距离。"""
        P = np.asarray(P, dtype=float).reshape(-1, 3)
        best = self.vtree.query(P)[0]                # 到最近顶点的距离：一个上界
        if self.T0.shape[0] == 0:
            return best
        for s in range(0, P.shape[0], chunk):
            Q, ub = P[s:s + chunk], best[s:s + chunk]
            # 真正最近的三角形上有一点离 Q 不超过 ub，所以它的重心离 Q 不超过 ub + rmax
            hits = self.ctree.query_ball_point(Q, ub + self.rmax * (1.0 + 1e-9) + 1e-12)
            cnt = np.fromiter((len(x) for x in hits), dtype=int, count=len(hits))
            if cnt.sum() == 0:
                continue
            tri = self.T[np.concatenate([np.asarray(x, dtype=int) for x in hits])]
            rows = np.repeat(np.arange(Q.shape[0]), cnt)
            d = point_triangle(Q[rows], self.V[tri[:, 0]], self.V[tri[:, 1]], self.V[tri[:, 2]])
            m = ub.copy()
            np.minimum.at(m, rows, d)
            best[s:s + chunk] = m
        return best


def mesh_distance(Va, Ta, Vb, Tb):
    """两个网格之间的双向距离：返回 (最大值, a→b 最大值, b→a 最大值)。"""
    a, b = Mesh(Va, Ta), Mesh(Vb, Tb)
    ab, ba = float(b.distance(a.samples()).max()), float(a.distance(b.samples()).max())
    return max(ab, ba), ab, ba
