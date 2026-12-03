# -*- coding: utf-8 -*-
"""偏差计算（开发方案第 6.4 节）：两组曲面之间到底差了多少毫米。

做法：在一边的曲面上取采样点（只取可见区域里的），投影到另一边的基础面上量距离；两个方向各做
一遍，取较大的。裁剪边界另外用提取阶段记下的边界点来比较。所有量都在世界坐标（毫米）下计算。

投影得到的距离永远是“到对方曲面某一点的距离”，所以即使迭代没有收敛，它也只会偏大、不会偏小：
最坏情况是把没变的报成变了（同时 unconverged 计数不为 0，上层会标记待复核），不会漏报。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
from scipy.spatial import cKDTree

from amd.geom import bound, sampling
from amd.geom.nurbs import Surface
from amd.geom.trim import MaskView

INF = float("inf")


@dataclass
class DevConfig:
    dist_tol: float = 0.01
    angle_tol: float = 0.1                  # 度
    boundary_tol: float = 0.01
    per_span: int = 4
    max_spacing: float = 2.0
    refine_band: tuple = (0.5, 1.0)
    refine_factor: int = 4
    max_points: int = 200000
    hard_mode: bool = False                 # 只给自检用：种子点换一套网格、不用同参数起点，模拟“参数化不同”的最难情况

    @classmethod
    def from_config(cls, cfg):
        t, s = cfg["tolerance"], cfg["sampling"]
        return cls(float(t["dist_mm"]), float(t["angle_deg"]), float(t["boundary_mm"]), int(s["per_span"]),
                   float(s["max_spacing_mm"]), tuple(s["refine_band"]), int(s["refine_factor"]))


@dataclass
class Metrics:
    base_max: float = 0.0
    base_rms: float = 0.0
    base_p95: float = 0.0
    visible_max: float = 0.0
    normal_max: float = 0.0                 # 度
    boundary_max: Optional[float] = None    # None 表示两边都没有裁剪边界点
    boundary_upper: Optional[float] = None  # 同一条网格线上边界点的最大位移；是 boundary_max 的可靠上界
    boundary_approx: bool = False           # 边界比较是近似的（参数化不同，或边界形状变了）
    boundary_resolution: float = 0.0        # 近似比较时边界点的典型间距（毫米），即结果的不确定范围
    normal_flipped: bool = False
    samples: int = 0
    unconverged: int = 0
    refined: bool = False
    capped: bool = False                    # 采样点数碰到上限
    area_suspect: bool = False              # 可见区域图一致但网格面积不一致（比格子还小的孔或缺口）
    worst_point: Optional[tuple] = None     # base_max 所在的世界坐标
    notes: List[str] = field(default_factory=list)

    @property
    def needs_review(self):
        return bool(self.unconverged or self.area_suspect or self.notes)


class _Side(object):
    """一边的全部曲面，以及投影、边界查询用的索引。"""

    def __init__(self, surfaces, matrix, cfg=None):
        cfg = cfg or DevConfig()
        self.data = list(surfaces)
        self.S = [Surface(sd, matrix) for sd in self.data]
        self.masks = [MaskView(sd) if sd.trim_mask is not None else None for sd in self.data]
        self.no_trim_data = any(sd.trimmed and sd.trim_mask is None for sd in self.data)
        # 采样网格同时用作对方投影时的“种子点”：种子越密，牛顿迭代越不容易停在错误的局部最近点上
        ids, us, vs, pts, self.grids, self.capped = [], [], [], [], [], False
        for i, S in enumerate(self.S):
            u, v, c = sampling.sample_surface(S, cfg.per_span, cfg.max_spacing, cfg.max_points)
            self.capped = self.capped or c
            self.grids.append((u, v, (S.u1 - S.u0) / max(1, np.unique(u).size), (S.v1 - S.v0) / max(1, np.unique(v).size)))
            if cfg.hard_mode:
                u, v, _ = sampling.sample_surface(S, cfg.per_span + 1, cfg.max_spacing * 1.37, cfg.max_points)
            ids.append(np.full(u.size, i)); us.append(u); vs.append(v); pts.append(S.point(u, v))
        self.seed_id, self.seed_u, self.seed_v = np.concatenate(ids), np.concatenate(us), np.concatenate(vs)
        self.seed_tree = cKDTree(np.concatenate(pts))
        b = [S.point(m.buv[:, 0], m.buv[:, 1]) for S, m in zip(self.S, self.masks) if m is not None and m.buv.size]
        self.bpts = np.concatenate(b) if b else np.zeros((0, 3))
        self.btree = cKDTree(self.bpts) if self.bpts.shape[0] else None
        self._vis_tree = None

    def project(self, P, dist_tol, hint=None):
        """返回 (距离, 曲面序号, u, v, 收敛标记)。先从最近的种子点出发。牛顿迭代可能停在“局部最近点”上，
        所以对可疑的点（没收敛的、距离明显比大多数点大的、以及距离最大的一批）再从另外几个种子点出发
        各试一次，取最小的。hint=(曲面序号, u, v) 是“对方同一参数位置”：两张曲面参数化相同时（最常见的
        情况：只改了控制点），从这里出发几乎总是最好的起点，所以只要它比当前结果近就再算一次。"""
        m = P.shape[0]
        k = min(4, self.seed_id.size)
        _, nn = self.seed_tree.query(P, k=k)
        nn = nn.reshape(m, k)
        best = np.full(m, INF)
        bi, bu, bv = np.zeros(m, dtype=int), np.zeros(m), np.zeros(m)
        conv = np.zeros(m, dtype=bool)
        todo = np.arange(m)
        for r in range(k):
            if todo.size == 0:
                break
            seed = nn[todo, r]
            sid = self.seed_id[seed]
            for i in np.unique(sid):
                sel = todo[sid == i]
                sd = seed[sid == i]
                u, v, d, ok = self.S[i].project(P[sel], self.seed_u[sd], self.seed_v[sd])
                better = d < best[sel]
                w = sel[better]
                best[w], bi[w], bu[w], bv[w] = d[better], i, u[better], v[better]
                conv[w] = ok[better]
            if r == 0:
                sus = (~conv) | (best > max(0.5 * dist_tol, 2.0 * float(np.median(best))))
                sus[np.argsort(best)[-64:]] = True
                todo = np.nonzero(sus)[0]
            else:
                todo = todo[(~conv[todo]) | (best[todo] > 0.5 * dist_tol)]
        if hint is not None:
            i, hu, hv = hint
            S = self.S[i]
            hu, hv = np.clip(hu, S.u0, S.u1), np.clip(hv, S.v0, S.v1)
            sel = np.nonzero(np.linalg.norm(S.point(hu, hv) - P, axis=1) <= best + 1e-12)[0]
            if sel.size:
                u, v, d, ok = S.project(P[sel], hu[sel], hv[sel])
                better = d <= best[sel] + 1e-12             # 一样近时取同参数位置的那个（尖点处最近点不唯一）
                w = sel[better]
                best[w], bi[w], bu[w], bv[w], conv[w] = np.minimum(d[better], best[w]), i, u[better], v[better], ok[better]
        return best, bi, bu, bv, conv

    def state(self, i, u, v):
        """投影点落在对方可见区域图的什么位置：+1 肯定可见，-1 肯定不可见，0 说不准。"""
        out = np.ones(u.shape[0], dtype=np.int8)
        for k, mk in enumerate(self.masks):
            sel = i == k
            if mk is not None and sel.any():
                out[sel] = mk.state(u[sel], v[sel])
        return out

    def dist_to_visible(self, P):
        """点到可见区域的近似距离：到最近的边界点；没有边界点就到最近的可见格子中心。"""
        if self.btree is not None:
            return self.btree.query(P)[0]
        if self._vis_tree is None:
            pts = [S.point(*m.active_centres()) for S, m in zip(self.S, self.masks) if m is not None and m.m.any()]
            self._vis_tree = cKDTree(np.concatenate(pts)) if pts else False
        return self._vis_tree.query(P)[0] if self._vis_tree else np.full(P.shape[0], INF)


def _samples(side, cfg):
    """一边的全部采样点：(曲面序号, u, v, 步长 hu, 步长 hv, capped)。裁剪曲面只留可见格子里的点，
    再补上所有可见格子的中心（防止可见区域比采样间距还小）和全部边界点。"""
    out, capped = [], side.capped
    for i, (S, mk) in enumerate(zip(side.S, side.masks)):
        u, v, hu, hv = side.grids[i]
        if mk is not None:
            keep = mk.active(u, v)
            cu, cv = mk.active_centres()
            inside = (cu >= S.u0) & (cu <= S.u1) & (cv >= S.v0) & (cv <= S.v1)
            bu, bv = np.clip(mk.buv[:, 0], S.u0, S.u1), np.clip(mk.buv[:, 1], S.v0, S.v1)      # 边界点本身也是可见区域的边
            u, v = np.concatenate([u[keep], cu[inside], bu]), np.concatenate([v[keep], cv[inside], bv])
        out.append((i, u, v, hu, hv))
    return out, capped


def _measure(src, dst, i, u, v, cfg):
    """src 第 i 张曲面上的点 (u, v) 到 dst 的各种距离。"""
    S = src.S[i]
    P, Su, Sv = S.derivs(u, v)
    hint = None
    if len(src.S) == len(dst.S) and not cfg.hard_mode:
        T = dst.S[i]
        hint = (i, T.u0 + (u - S.u0) / (S.u1 - S.u0) * (T.u1 - T.u0), T.v0 + (v - S.v0) / (S.v1 - S.v0) * (T.v1 - T.v0))
    d, j, pu, pv, conv = dst.project(P, cfg.dist_tol, hint)
    vis = d.copy()
    out = dst.state(j, pu, pv) < 0
    if out.any():
        vis[out] = np.maximum(d[out], dst.dist_to_visible(P[out]))
    ang = np.zeros(d.size)
    flip = np.zeros(d.size, dtype=bool)
    near = d < cfg.dist_tol
    if near.any():
        na = np.cross(Su[near], Sv[near])
        nb = np.zeros_like(na)
        jn, un, vn = j[near], pu[near], pv[near]
        dst_ok = np.ones(na.shape[0], dtype=bool)
        for k in np.unique(jn):
            s = jn == k
            nb[s] = dst.S[k].normal(un[s], vn[s])
            dst_ok[s] = dst.S[k].regular(un[s], vn[s])
        la = np.linalg.norm(na, axis=1)
        scale = np.linalg.norm(Su[near], axis=1) * np.linalg.norm(Sv[near], axis=1)
        src_ok = (la > 1e-6 * np.maximum(scale, 1e-300)) & dst_ok      # 退化点（例如收成一个尖的地方）没有法线，不比

        def angle(nb):
            okn = src_ok & (np.linalg.norm(nb, axis=1) > 0.5)
            c = np.zeros(na.shape[0])
            c[okn] = np.einsum("mk,mk->m", na[okn], nb[okn]) / la[okn]
            s_ = np.zeros(na.shape[0])
            s_[okn] = np.linalg.norm(np.cross(na[okn], nb[okn]), axis=1) / la[okn]
            a = np.degrees(np.arctan2(s_, np.abs(c)))        # min(θ, 180°−θ)
            a[~okn] = 0.0
            return a, okn & (c < 0)
        a, fl = angle(nb)
        bad = np.nonzero(a > cfg.angle_tol)[0]
        if bad.size:
            # 曲面上有折线（节点重数等于阶数）、尖点或接缝时，同一个位置两侧的法线不同，不能把“落在哪一侧”当成
            # 法线变化。做法：(1) 采样点自己四周的法线如果就不一致，这个点不比；(2) 投影点往四个方向各挪一点点
            # （闭合曲面再加上接缝另一头）取法线，取夹角最小的。
            un_s, vn_s = u[near][bad], v[near][bad]
            eu, ev = 1e-6 * (S.u1 - S.u0), 1e-6 * (S.v1 - S.v0)
            quad = [S.normal(np.clip(un_s + x * eu, S.u0, S.u1), np.clip(vn_s + y * ev, S.v0, S.v1))
                    for x, y in ((1, 1), (1, -1), (-1, 1), (-1, -1))]
            spread = np.zeros(bad.size)
            for q in quad[1:]:
                cs = np.clip(np.einsum("mk,mk->m", quad[0], q), -1.0, 1.0)
                spread = np.maximum(spread, np.where((np.linalg.norm(q, axis=1) > 0.5) & (np.linalg.norm(quad[0], axis=1) > 0.5),
                                                     np.degrees(np.arccos(cs)), 180.0))
            unstable = spread > 0.5 * cfg.angle_tol
            a[bad[unstable]], fl[bad[unstable]] = 0.0, False
            bad = bad[~unstable]
        if bad.size:
            jb, ub, vb = jn[bad], un[bad], vn[bad]
            cands = [(x, y, False, False) for x, y in ((1, 1), (1, -1), (-1, 1), (-1, -1))] + [(1, 1, True, False), (1, 1, False, True)]
            na_b, la_b = na[bad], la[bad]
            for x, y, wrap_u, wrap_v in cands:
                nb2 = np.zeros((bad.size, 3))
                for k in np.unique(jb):
                    sel = jb == k
                    T, form = dst.S[k], dst.data[k]
                    uu, vv = ub[sel].copy(), vb[sel].copy()
                    if wrap_u and form.u_form != "open":
                        mid = 0.5 * (T.u0 + T.u1)
                        uu = np.where(uu < mid, T.u1, T.u0)
                    if wrap_v and form.v_form != "open":
                        mid = 0.5 * (T.v0 + T.v1)
                        vv = np.where(vv < mid, T.v1, T.v0)
                    for xx, yy in (((x, y),) if not (wrap_u or wrap_v) else ((1, 1), (1, -1), (-1, 1), (-1, -1))):
                        cand = T.normal(np.clip(uu + xx * 1e-6 * (T.u1 - T.u0), T.u0, T.u1),
                                        np.clip(vv + yy * 1e-6 * (T.v1 - T.v0), T.v0, T.v1))
                        okc = np.linalg.norm(cand, axis=1) > 0.5
                        cc = np.einsum("mk,mk->m", na_b[sel], cand) / la_b[sel]
                        ss = np.linalg.norm(np.cross(na_b[sel], cand), axis=1) / la_b[sel]
                        a2 = np.where(okc, np.degrees(np.arctan2(ss, np.abs(cc))), 180.0)
                        idx = bad[sel]
                        better = a2 < a[idx]
                        a[idx[better]], fl[idx[better]] = a2[better], (cc < 0)[better]
        ang[near] = a
        flip[near] = fl
    return P, d, vis, ang, flip, near, conv


def _one_way(src, dst, cfg):
    groups, capped = _samples(src, cfg)
    D, V, A, n_near, n_flip, n_bad = [], [], [0.0], 0, 0, 0
    worst, worst_p, refine = -1.0, None, []
    for (i, u, v, hu, hv) in groups:
        if u.size == 0:
            continue
        P, d, vis, ang, flip, near, conv = _measure(src, dst, i, u, v, cfg)
        D.append(d); V.append(vis); A.append(float(ang.max()))
        n_near += int(near.sum()); n_flip += int(flip.sum()); n_bad += int((~conv).sum())
        k = int(np.argmax(d))
        if d[k] > worst:
            worst, worst_p = float(d[k]), tuple(float(x) for x in P[k])
        top = np.argsort(vis)[-8:]
        refine.append((i, u[top], v[top], hu, hv))
    if not D:
        return None
    return dict(d=np.concatenate(D), vis=np.concatenate(V), ang=max(A), near=n_near, flip=n_flip, bad=n_bad,
                worst=worst, worst_p=worst_p, refine=refine, capped=capped)


def _refine(src, dst, r, cfg):
    """在偏差最大的几个点附近加密重算，返回 (base_max, visible_max, 最大法线夹角, 未收敛数)。"""
    b = v_ = a = 0.0
    bad = 0
    n = 2 * int(cfg.refine_factor) + 1
    for (i, u, v, hu, hv) in r["refine"]:
        uu, vv = sampling.local_grid(src.S[i], u, v, hu, hv, n)
        mk = src.masks[i]
        if mk is not None:
            keep = mk.active(uu, vv)
            uu, vv = uu[keep], vv[keep]
        if uu.size == 0:
            continue
        _, d, vis, ang, _, _, conv = _measure(src, dst, i, uu, vv, cfg)
        b, v_, a, bad = max(b, float(d.max())), max(v_, float(vis.max())), max(a, float(ang.max())), bad + int((~conv).sum())
    return b, v_, a, bad


def _seg_dist(P, A, B):
    ab = B - A
    L2 = np.einsum("mk,mk->m", ab, ab)
    t = np.clip(np.divide(np.einsum("mk,mk->m", P - A, ab), L2, out=np.zeros(P.shape[0]), where=L2 > 0), 0.0, 1.0)
    return np.linalg.norm(P - (A + t[:, None] * ab), axis=1)


def _hausdorff_one(P, Q, tree):
    """P 中每个点到 Q 这组边界点连成的折线的近似距离，取最大。"""
    if Q.shape[0] == 1:
        return float(np.linalg.norm(P - Q[0], axis=1).max())
    d, idx = tree.query(P, k=2)
    return float(np.minimum(d[:, 0], _seg_dist(P, Q[idx[:, 0]], Q[idx[:, 1]])).max())


def _spacing(pts, tree):
    if pts.shape[0] < 2:
        return 0.0
    return float(np.median(tree.query(pts, k=2)[0][:, 1]))


def _circle_dist(P, A, B, C):
    """P 到“经过 A、B、C 三点的圆”的距离；三点几乎共线时返回无穷大（由线段距离兜底）。"""
    ab, ac = B - A, C - A
    n = np.cross(ab, ac)
    n2 = np.einsum("mk,mk->m", n, n)
    ok = n2 > 1e-12 * np.einsum("mk,mk->m", ab, ab) * np.einsum("mk,mk->m", ac, ac)
    n2s = np.where(ok, n2, 1.0)
    centre = A + (np.einsum("mk,mk->m", ab, ab)[:, None] * np.cross(ac, n)
                  + np.einsum("mk,mk->m", ac, ac)[:, None] * np.cross(n, ab)) / (2.0 * n2s[:, None])
    R = np.linalg.norm(A - centre, axis=1)
    nh = n / np.sqrt(n2s)[:, None]
    w = P - centre
    h = np.einsum("mk,mk->m", w, nh)
    radial = np.linalg.norm(w - h[:, None] * nh, axis=1)
    return np.where(ok, np.sqrt((radial - R) ** 2 + h * h), INF)


def _near_curve(P, Q, pts, tree):
    """P 的每个点到“经过对应点 Q 的那一小段边界”的距离。边界只知道一串点，所以用 Q 和它最近的两个邻居
    定一个圆弧来代表这一小段（三点共线时退化成线段）。P 离 Q 很近（边界只挪了一点）时，这比直接量
    |P−Q| 更接近真实的垂直距离；结果不会超过 |P−Q|。"""
    d = np.linalg.norm(P - Q, axis=1)
    if pts.shape[0] < 3:
        return d
    _, idx = tree.query(Q, k=3)
    n1, n2 = pts[idx[:, 1]], pts[idx[:, 2]]
    arc = _circle_dist(P, Q, n1, n2)
    seg = np.minimum(_seg_dist(P, Q, n1), _seg_dist(P, Q, n2))
    return np.minimum(d, np.where(np.isfinite(arc), arc, seg))


def _boundary(a, b, m, cfg):
    """比较两边的裁剪边界点，把结果写进 m。"""
    na, nb = a.bpts.shape[0], b.bpts.shape[0]
    if na == 0 and nb == 0:
        return
    if na == 0 or nb == 0:
        m.boundary_approx = True          # 只有一边有裁剪边界：可见区域的差别由采样点发现
        return
    exact = (len(a.data) == 1 and len(b.data) == 1 and a.masks[0] is not None and b.masks[0] is not None
             and a.masks[0].G == b.masks[0].G and bound.same_structure_surface(a.data[0], b.data[0]))
    if exact:
        # 结构相同不等于参数对得上（例如曲面被反向）：在边界点的参数处各算一次，两张曲面给出的位置要基本一致
        slide = 0.0
        for mk in (a.masks[0], b.masks[0]):
            slide = max(slide, float(np.linalg.norm(a.S[0].point(mk.buv[:, 0], mk.buv[:, 1])
                                                    - b.S[0].point(mk.buv[:, 0], mk.buv[:, 1]), axis=1).max()))
        exact = slide <= max(4.0 * m.base_max, cfg.dist_tol)
    worst = upper = 0.0
    if exact:
        la, lb = a.masks[0].lines(), b.masks[0].lines()
        loose_a, loose_b = [], []
        for key in set(la) | set(lb):
            ia, ib = la.get(key, []), lb.get(key, [])
            if len(ia) == len(ib):
                pa, pb = a.bpts[ia], b.bpts[ib]
                upper = max(upper, float(np.linalg.norm(pa - pb, axis=1).max()))
                worst = max(worst, float(_near_curve(pa, pb, b.bpts, b.btree).max()),
                            float(_near_curve(pb, pa, a.bpts, a.btree).max()))
            else:
                loose_a.extend(ia); loose_b.extend(ib)
        if loose_a or loose_b:                     # 这些网格线上的边界点个数变了：边界形状变了
            m.boundary_approx = True
            if loose_a:
                worst = max(worst, float(b.btree.query(a.bpts[loose_a])[0].max()))
            if loose_b:
                worst = max(worst, float(a.btree.query(b.bpts[loose_b])[0].max()))
            upper = max(upper, worst)
    else:
        m.boundary_approx = True
        worst = upper = max(_hausdorff_one(a.bpts, b.bpts, b.btree), _hausdorff_one(b.bpts, a.bpts, a.btree))
    if m.boundary_approx:
        m.boundary_resolution = max(_spacing(a.bpts, a.btree), _spacing(b.bpts, b.btree))
    m.boundary_max, m.boundary_upper = worst, upper


def _area_check(a, b, m, cfg):
    """可见区域图和边界点都一致、基础面也没动，但 Alias 网格化出来的面积不一样：说明有比格子还小的孔或缺口。"""
    for sa, sb, ma, mb in zip(a.data, b.data, a.masks, b.masks):
        if ma is None or mb is None or ma.mesh_area is None or mb.mesh_area is None:
            continue
        if not bound.same_trims_surface(sa, sb):
            continue
        G = ma.G
        cell = (np.sqrt(max(ma.mesh_area, 0.0) / max(1, int(ma.m.sum())))) if ma.m.any() else 0.0
        length = ma.bn.shape[0] * cell * 0.785                    # 边界长度的粗略估计
        limit = max(1e-6 * max(ma.mesh_area, mb.mesh_area), cfg.boundary_tol * length)
        if abs(ma.mesh_area - mb.mesh_area) > limit:
            m.area_suspect = True


def deviation_surfaces(surfs_a, matrix_a, surfs_b, matrix_b, cfg=None):
    """两组曲面（各自带全局矩阵）之间的偏差，返回 Metrics。"""
    cfg = cfg or DevConfig()
    m = Metrics()
    a, b = _Side(surfs_a, matrix_a, cfg), _Side(surfs_b, matrix_b, cfg)
    if a.no_trim_data or b.no_trim_data:
        m.notes.append("没有裁剪数据")
    r1, r2 = _one_way(a, b, cfg), _one_way(b, a, cfg)
    runs = [(a, b, r1), (b, a, r2)]
    if r1 is None or r2 is None:
        m.notes.append("可见区域过小，没有采样点")
    live = [r for _, _, r in runs if r is not None]
    if live:
        d = np.concatenate([r["d"] for r in live])
        m.samples = int(d.size)
        m.base_max = float(d.max())
        m.base_rms = float(np.sqrt(np.mean(d * d)))
        m.base_p95 = float(np.percentile(d, 95))
        m.visible_max = max(float(r["vis"].max()) for r in live)
        m.normal_max = max(r["ang"] for r in live)
        m.unconverged = sum(r["bad"] for r in live)
        m.capped = any(r["capped"] for r in live)
        near, flip = sum(r["near"] for r in live), sum(r["flip"] for r in live)
        m.normal_flipped = near > 0 and flip * 2 > near
        m.worst_point = max(live, key=lambda r: r["worst"])["worst_p"]
        lo, hi = cfg.refine_band
        if lo * cfg.dist_tol <= max(m.base_max, m.visible_max) <= hi * cfg.dist_tol:
            m.refined = True
            for src, dst, r in runs:
                if r is not None:
                    bm, vm, am, bad = _refine(src, dst, r, cfg)
                    m.base_max, m.visible_max = max(m.base_max, bm), max(m.visible_max, vm)
                    m.normal_max, m.unconverged = max(m.normal_max, am), m.unconverged + bad
    _boundary(a, b, m, cfg)
    if m.boundary_max is not None:
        m.visible_max = max(m.visible_max, m.boundary_max)
    if len(a.data) == len(b.data) and bound.max_cv_displacement_world_surfaces(a.data, matrix_a, b.data, matrix_b) == 0.0:
        _area_check(a, b, m, cfg)
    if m.visible_max == INF:
        m.notes.append("一边完全没有可见区域")
    return m


def deviation(old, new, cfg=None):
    """两个节点（曲面或平面）之间的偏差。"""
    return deviation_surfaces(old.surfaces, old.global_matrix, new.surfaces, new.global_matrix, cfg)
