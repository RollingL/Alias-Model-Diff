# -*- coding: utf-8 -*-
"""在真实快照上给计算部分做抽样自检（extract-check 的第 4 项）。只输出数字，不输出名称和坐标。

每张被抽到的曲面做两件事：
1. 自己和自己比：偏差应该是 0。
2. 自己和“整体平移 0.05 mm 的自己”比：偏差不可能超过 0.05 mm（平移是上界）。
3. “难”模式：同样平移 0.05 mm，但投影的起点换一套网格、也不用“同参数位置”这个捷径，模拟对方曲面被
   重新参数化的情况。偏差同样不可能超过 0.05 mm。
出问题的曲面按类型（阶数、form、节点重数、是否有理、是否裁剪）归类计数，方便定位。
另外统计细分曲面极限曲面所在的坐标系、壳网格的规模，并核对 Alias 网格面积和自己算的面积是否一致。
"""
from __future__ import annotations

import time

import numpy as np

from amd.geom import meshdist, subdiv
from amd.geom.deviation import DevConfig, deviation_surfaces
from amd.model import store
from amd.model.snapshot import IDENTITY, matmul, translation

SHIFT = 0.05


def kernel_check(snapshot_path, limit=400, progress=None):
    total = sum(1 for _ in store.iter_nodes(snapshot_path, with_geometry=False, kinds=("surface",)))
    step = max(1, total // max(1, limit))
    cfg = DevConfig()
    out = {"surfaces": total, "tested": 0, "trimmed_tested": 0, "self_max": 0.0, "self_boundary_max": 0.0, "shift_over": 0,
           "shift_min": None, "shift_max": 0.0, "unconverged": 0, "capped": 0, "samples": 0, "errors": 0, "seconds": 0.0,
           "slowest": 0.0, "review": 0, "error_kinds": {},
           "subdivs": 0, "limit_local": 0, "limit_world": 0, "limit_identity": 0, "limit_none": 0,
           "meshes": 0, "mesh_tris": 0, "mesh_area": 0.0, "mesh_self_max": 0.0, "mesh_diags": [],
           "self_normal_max": 0.0, "hard_over": 0, "hard_max": 0.0, "hard_unconverged": 0, "fail_classes": {},
           "area_ratio_n": 0, "area_ratio_min": None, "area_ratio_max": None}
    hard = DevConfig(hard_mode=True)
    i = -1
    for n in store.iter_nodes(snapshot_path, kinds=("surface", "subdiv", "shell", "face")):
        if n.kind == "subdiv":
            out["subdivs"] += 1
            if not n.subdiv.limit_surfaces:
                out["limit_none"] += 1
            elif tuple(n.global_matrix) == tuple(IDENTITY):
                out["limit_identity"] += 1
            elif tuple(subdiv.limit_matrix(n)) == tuple(IDENTITY):
                out["limit_world"] += 1
            else:
                out["limit_local"] += 1
            continue
        if n.kind in ("shell", "face"):
            if n.mesh is not None:
                out["meshes"] += 1
                out["mesh_tris"] += len(n.mesh.tris) // 3
                out["mesh_area"] += meshdist.area(n.mesh.verts, n.mesh.tris)
                mv = np.asarray(n.mesh.verts, dtype=float).reshape(-1, 3)
                out["mesh_diags"].append(round(float(np.linalg.norm(mv.max(axis=0) - mv.min(axis=0))), 3))
                if len(n.mesh.tris) <= 3 * 200000:
                    out["mesh_self_max"] = max(out["mesh_self_max"], meshdist.mesh_distance(
                        n.mesh.verts, n.mesh.tris, n.mesh.verts, n.mesh.tris)[0])
            continue
        if not n.surfaces:
            continue
        i += 1
        if i % step:
            continue
        t0 = time.perf_counter()
        try:
            m0 = deviation_surfaces(n.surfaces, n.global_matrix, n.surfaces, n.global_matrix, cfg)
            moved = matmul(n.global_matrix, translation(SHIFT * 0.48, SHIFT * 0.6, SHIFT * 0.64))     # 斜着平移，长度正好 0.05
            m1 = deviation_surfaces(n.surfaces, n.global_matrix, n.surfaces, moved, cfg)
            m2 = deviation_surfaces(n.surfaces, n.global_matrix, n.surfaces, moved, hard)
        except Exception as e:
            out["errors"] += 1
            k = type(e).__name__
            out["error_kinds"][k] = out["error_kinds"].get(k, 0) + 1
            continue
        dt = time.perf_counter() - t0
        out["tested"] += 1
        out["trimmed_tested"] += int(n.surfaces[0].trimmed)
        out["seconds"] += dt
        out["slowest"] = max(out["slowest"], dt)
        out["self_max"] = max(out["self_max"], m0.base_max, m0.visible_max if np.isfinite(m0.visible_max) else 0.0)
        out["self_boundary_max"] = max(out["self_boundary_max"], m0.boundary_max or 0.0)
        out["shift_over"] += int(m1.base_max > SHIFT + 1e-9)
        out["shift_max"] = max(out["shift_max"], m1.base_max)
        out["shift_min"] = m1.base_max if out["shift_min"] is None else min(out["shift_min"], m1.base_max)
        out["unconverged"] += m0.unconverged + m1.unconverged
        out["self_normal_max"] = max(out["self_normal_max"], m0.normal_max)
        out["hard_over"] += int(m2.base_max > SHIFT + 1e-9)
        out["hard_max"] = max(out["hard_max"], m2.base_max)
        out["hard_unconverged"] += m2.unconverged
        s0 = n.surfaces[0]
        bad = [name for name, flag in (("自比", m0.base_max > 1e-6), ("法线", m0.normal_max > 1e-3), ("平移", m1.base_max > SHIFT + 1e-9),
                                       ("难", m2.base_max > SHIFT + 1e-9), ("未收敛", (m0.unconverged + m1.unconverged + m2.unconverged) > 0)) if flag]
        if bad:
            def multi(k, p):
                inner = k[p + 1:len(k) - p - 1]
                return max([inner.count(x) for x in set(inner)] + [0])
            w = s0.cvs[3::4]
            cls = "%s 阶%d/%d %s/%s 节点重数%d/%d%s%s" % (
                "+".join(bad), s0.u_degree, s0.v_degree, s0.u_form, s0.v_form, multi(s0.u_knots, s0.u_degree),
                multi(s0.v_knots, s0.v_degree), " 有理" if max(w) - min(w) > 1e-12 else "", " 裁剪" if s0.trimmed else "")
            out["fail_classes"][cls] = out["fail_classes"].get(cls, 0) + 1
        mk = s0.trim_mask
        if mk is not None and mk.mesh_area and all(mk.mask) and out["area_ratio_n"] < 60:
            # 可见区域是整张面的裁剪曲面：Alias 网格的面积应当和自己算的整张面面积差不多（核对单位和坐标系）
            from amd.geom.nurbs import Surface
            S = Surface(s0, n.global_matrix)
            t = (np.arange(41)) / 40.0
            uu, vv = np.meshgrid(S.u0 + (S.u1 - S.u0) * t, S.v0 + (S.v1 - S.v0) * t, indexing="ij")
            P = S.point(uu.ravel(), vv.ravel()).reshape(41, 41, 3)
            a1 = np.linalg.norm(np.cross(P[1:, :-1] - P[:-1, :-1], P[:-1, 1:] - P[:-1, :-1]), axis=2).sum() * 0.5
            a2 = np.linalg.norm(np.cross(P[1:, :-1] - P[1:, 1:], P[:-1, 1:] - P[1:, 1:]), axis=2).sum() * 0.5
            if a1 + a2 > 0:
                r = mk.mesh_area / float(a1 + a2)
                out["area_ratio_n"] += 1
                out["area_ratio_min"] = r if out["area_ratio_min"] is None else min(out["area_ratio_min"], r)
                out["area_ratio_max"] = r if out["area_ratio_max"] is None else max(out["area_ratio_max"], r)
        out["capped"] += int(m0.capped)
        out["samples"] += m0.samples
        out["review"] += int(m0.needs_review)
        if progress and out["tested"] % 20 == 0:
            progress(out["tested"])
    return out
