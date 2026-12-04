# -*- coding: utf-8 -*-
"""NURBS 曲面的成批求值和点投影（numpy 实现，计算进程使用）。

输入是快照里的 SurfaceData（标准形式，见 amd/model/snapshot.py）加上节点的全局矩阵；这里把控制点
先换到世界坐标，之后的求值、求导、投影都在世界坐标（毫米）下进行。NURBS 有仿射不变性，所以先变换
控制点再求值，和先求值再变换结果是一样的。

和纯标准库的参考实现 amd/geom/nurbs_ref.py 逐点对照测试。
"""
from __future__ import annotations

import numpy as np


FLAT_MM = 1e-9             # 一次迭代里距离的减小量低于这个值（毫米）就认为已经算完
SETTLED_MM = 1e-4          # 迭代次数用完时，最后一步距离的减小量不超过这个值（容差的 1%）也算收敛：
                           # 部署机实测，这类点是参数在尖点附近来回滑动，距离早已不变（中位 4e-8 mm）
STATS = {"unconverged": 0, "on_edge": 0, "dec": [], "move": [], "dist": []}


def stats_summary():
    """未收敛点的诊断数字（只有统计值）：个数、在边上的个数、最后一次迭代的距离减小量和参数移动量、当时的距离。"""
    def med_max(xs):
        return (float(np.median(xs)), float(np.max(xs))) if xs else (0.0, 0.0)
    return {"unconverged": STATS["unconverged"], "on_edge": STATS["on_edge"], "dec": med_max(STATS["dec"]),
            "move": med_max(STATS["move"]), "dist": med_max(STATS["dist"])}


def _spans(U, p, n, u):
    return np.clip(np.searchsorted(U, u, side="right") - 1, p, n - 1)


def basis(U, p, n, u, deriv=False):
    """成批计算基函数。返回 (span, N[, dN])：span 形状 (m,)，N 和 dN 形状 (m, p+1)，
    第 k 列对应第 span-p+k 个控制点。"""
    u = np.asarray(u, dtype=float)
    m = u.shape[0]
    span = _spans(U, p, n, u)
    N = np.zeros((m, p + 1))
    N[:, 0] = 1.0
    left = np.zeros((m, p + 1))
    right = np.zeros((m, p + 1))
    lower = None
    for j in range(1, p + 1):
        if deriv and j == p:
            lower = N[:, :p].copy()
        left[:, j] = u - U[span + 1 - j]
        right[:, j] = U[span + j] - u
        saved = np.zeros(m)
        for r in range(j):
            den = right[:, r + 1] + left[:, j - r]
            tmp = np.divide(N[:, r], den, out=np.zeros(m), where=den != 0)
            N[:, r] = saved + right[:, r + 1] * tmp
            saved = left[:, j - r] * tmp
        N[:, j] = saved
    if not deriv:
        return span, N
    dN = np.zeros((m, p + 1))
    if p >= 1:
        if lower is None:
            lower = np.ones((m, 1))
        for k in range(p + 1):
            i = span - p + k
            if k >= 1:
                den = U[i + p] - U[i]
                dN[:, k] += p * np.divide(lower[:, k - 1], den, out=np.zeros(m), where=den != 0)
            if k <= p - 1:
                den = U[i + p + 1] - U[i + 1]
                dN[:, k] -= p * np.divide(lower[:, k], den, out=np.zeros(m), where=den != 0)
    return span, N, dN


class Surface(object):
    """世界坐标下的一张 NURBS 曲面。"""

    def __init__(self, sd, matrix=None):
        self.pu, self.pv, self.nu, self.nv = sd.u_degree, sd.v_degree, sd.nu, sd.nv
        self.U = np.asarray(sd.u_knots, dtype=float)
        self.V = np.asarray(sd.v_knots, dtype=float)
        c = np.asarray(sd.cvs, dtype=float).reshape(self.nu, self.nv, 4)
        P = c[:, :, :3]
        if matrix is not None:
            M = np.asarray(matrix, dtype=float).reshape(4, 4)
            P = P @ M[:3, :3] + M[3, :3]                     # 行向量约定
        W = c[:, :, 3]
        self.H = np.concatenate([P * W[:, :, None], W[:, :, None]], axis=2)     # 齐次坐标
        self.rational = bool(np.any(np.abs(W - 1.0) > 1e-14))
        self.u0, self.u1 = float(self.U[self.pu]), float(self.U[self.nu])
        self.v0, self.v1 = float(self.V[self.pv]), float(self.V[self.nv])

    def _gather(self, su, sv):
        iu = (su[:, None] - self.pu + np.arange(self.pu + 1))[:, :, None]
        iv = (sv[:, None] - self.pv + np.arange(self.pv + 1))[:, None, :]
        return self.H[iu, iv]                                # (m, pu+1, pv+1, 4)

    def point(self, u, v):
        """成批求点，返回 (m, 3)。"""
        su, Nu = basis(self.U, self.pu, self.nu, u)
        sv, Nv = basis(self.V, self.pv, self.nv, v)
        A = np.einsum("mi,mj,mijk->mk", Nu, Nv, self._gather(su, sv))
        return A[:, :3] / A[:, 3:4]

    def derivs(self, u, v):
        """成批求点和一阶偏导，返回 (S, Su, Sv)，各 (m, 3)。"""
        su, Nu, dNu = basis(self.U, self.pu, self.nu, u, True)
        sv, Nv, dNv = basis(self.V, self.pv, self.nv, v, True)
        G = self._gather(su, sv)
        A = np.einsum("mi,mj,mijk->mk", Nu, Nv, G)
        Au = np.einsum("mi,mj,mijk->mk", dNu, Nv, G)
        Av = np.einsum("mi,mj,mijk->mk", Nu, dNv, G)
        w = A[:, 3:4]
        S = A[:, :3] / w
        Su = (Au[:, :3] - Au[:, 3:4] * S) / w
        Sv = (Av[:, :3] - Av[:, 3:4] * S) / w
        return S, Su, Sv

    def normal(self, u, v):
        """单位法线 (m, 3)；退化处（偏导共线）返回零向量。"""
        _, Su, Sv = self.derivs(u, v)
        n = np.cross(Su, Sv)
        L = np.linalg.norm(n, axis=1, keepdims=True)
        return np.divide(n, L, out=np.zeros_like(n), where=L > 1e-300)

    def regular(self, u, v, eps=1e-6):
        """这些位置的法线是否有定义：两个偏导的叉积相对于它们的长度不能太小（尖点、收成一点的边不算）。"""
        _, Su, Sv = self.derivs(u, v)
        n = np.linalg.norm(np.cross(Su, Sv), axis=1)
        return n > eps * np.maximum(np.linalg.norm(Su, axis=1) * np.linalg.norm(Sv, axis=1), 1e-300)

    def span_grid(self, per_span=4):
        """每个节点区间放 per_span×per_span 个点（区间内部均匀分布，不取到区间端点）。返回 (u, v) 两个一维数组。"""
        def axis(U, p, n):
            ks = np.unique(U[p:n + 1])
            t = (np.arange(per_span) + 0.5) / per_span
            return (ks[:-1, None] + (ks[1:] - ks[:-1])[:, None] * t[None, :]).ravel()
        a, b = axis(self.U, self.pu, self.nu), axis(self.V, self.pv, self.nv)
        uu, vv = np.meshgrid(a, b, indexing="ij")
        return uu.ravel(), vv.ravel()

    def project(self, Q, u, v, iters=50, tol=1e-9):
        """把点 Q (m,3) 投影到曲面上（不考虑裁剪）。u、v 是初值。高斯–牛顿迭代，参数限制在定义域内。
        返回 (u, v, 距离, 收敛标记)。落在定义域边上的最近点也算收敛。"""
        Q = np.asarray(Q, dtype=float)
        u = np.clip(np.asarray(u, dtype=float).copy(), self.u0, self.u1)
        v = np.clip(np.asarray(v, dtype=float).copy(), self.v0, self.v1)
        m = Q.shape[0]
        done = np.zeros(m, dtype=bool)
        du_scale, dv_scale = self.u1 - self.u0, self.v1 - self.v0
        S, Su, Sv = self.derivs(u, v)
        d2 = np.einsum("mk,mk->m", S - Q, S - Q)
        last_dec, last_move = np.zeros(m), np.zeros(m)
        for _ in range(iters):
            act = np.nonzero(~done)[0]
            if act.size == 0:
                break
            r = Q[act] - S[act]
            a = np.einsum("mk,mk->m", Su[act], Su[act])
            b = np.einsum("mk,mk->m", Su[act], Sv[act])
            c = np.einsum("mk,mk->m", Sv[act], Sv[act])
            e = np.einsum("mk,mk->m", Su[act], r)
            f = np.einsum("mk,mk->m", Sv[act], r)
            det = a * c - b * b
            good = det > 1e-30 * np.maximum(a * c, 1e-300)
            du = np.where(good, (c * e - b * f) / np.where(good, det, 1.0), np.divide(e, a, out=np.zeros_like(e), where=a > 0))
            dv = np.where(good, (a * f - b * e) / np.where(good, det, 1.0), np.divide(f, c, out=np.zeros_like(f), where=c > 0))
            # 已经贴在定义域的边上、而且这一步还想往外走：这个方向不动，只沿着边走（解一维问题）。
            # 不这样处理的话，另一个方向的步长是按“两个方向一起走”算的，往往不再让距离变小，迭代会卡在边上。
            ua, va = u[act], v[act]
            fu = ((ua <= self.u0) & (du < 0)) | ((ua >= self.u1) & (du > 0))
            fv = ((va <= self.v0) & (dv < 0)) | ((va >= self.v1) & (dv > 0))
            dv = np.where(fu, np.divide(f, c, out=np.zeros_like(f), where=c > 0), dv)
            du = np.where(fv, np.divide(e, a, out=np.zeros_like(e), where=a > 0), du)
            fu2 = fu | (((ua <= self.u0) & (du < 0)) | ((ua >= self.u1) & (du > 0)))
            fv2 = fv | (((va <= self.v0) & (dv < 0)) | ((va >= self.v1) & (dv > 0)))
            du, dv = np.where(fu2, 0.0, du), np.where(fv2, 0.0, dv)
            step = np.ones(act.size)
            nu_, nv_ = u[act].copy(), v[act].copy()
            improved = np.zeros(act.size, dtype=bool)
            newS = S[act].copy(); newSu = Su[act].copy(); newSv = Sv[act].copy(); newd2 = d2[act].copy()
            for _half in range(8):                              # 回溯：距离不减小就把步长减半
                todo = ~improved
                if not todo.any():
                    break
                tu = np.clip(u[act][todo] + step[todo] * du[todo], self.u0, self.u1)
                tv = np.clip(v[act][todo] + step[todo] * dv[todo], self.v0, self.v1)
                s2, su2, sv2 = self.derivs(tu, tv)
                q2 = np.einsum("mk,mk->m", s2 - Q[act][todo], s2 - Q[act][todo])
                ok = q2 <= d2[act][todo]
                idx = np.nonzero(todo)[0][ok]
                nu_[idx], nv_[idx] = tu[ok], tv[ok]
                newS[idx], newSu[idx], newSv[idx], newd2[idx] = s2[ok], su2[ok], sv2[ok], q2[ok]
                improved[idx] = True
                step[todo] *= 0.5
            moved = np.maximum(np.abs(nu_ - u[act]) / du_scale, np.abs(nv_ - v[act]) / dv_scale)
            dec = np.sqrt(d2[act]) - np.sqrt(newd2)
            flat = dec <= FLAT_MM                     # 距离已经不再减小：再算下去只是在数值噪声里打转
            last_dec[act], last_move[act] = dec, moved
            u[act], v[act] = nu_, nv_
            S[act], Su[act], Sv[act], d2[act] = newS, newSu, newSv, newd2
            done[act[(moved < tol) | ~improved | flat]] = True
        done |= last_dec <= SETTLED_MM
        if not done.all():                            # 留下诊断数字，自检报告里用
            bad = ~done
            STATS["unconverged"] += int(bad.sum())
            STATS["on_edge"] += int((bad & ((u <= self.u0) | (u >= self.u1) | (v <= self.v0) | (v >= self.v1))).sum())
            STATS["dec"].extend(last_dec[bad][:50].tolist())
            STATS["move"].extend(last_move[bad][:50].tolist())
            STATS["dist"].extend(np.sqrt(d2[bad][:50]).tolist())
            for k in ("dec", "move", "dist"):
                del STATS[k][:-5000]
        return u, v, np.sqrt(d2), done
