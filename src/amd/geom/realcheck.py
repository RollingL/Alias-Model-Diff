# -*- coding: utf-8 -*-
"""在真实快照上给计算部分做抽样自检（extract-check 的第 4 项）。只输出数字，不输出名称和坐标。

每张被抽到的曲面做两件事：
1. 自己和自己比：偏差应该是 0。
2. 自己和“整体平移 0.05 mm 的自己”比：偏差不可能超过 0.05 mm（平移是上界）。
另外统计细分曲面极限曲面所在的坐标系、壳网格的规模。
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
           "meshes": 0, "mesh_tris": 0, "mesh_area": 0.0, "mesh_self_max": 0.0}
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
            m1 = deviation_surfaces(n.surfaces, n.global_matrix, n.surfaces,
                                    matmul(n.global_matrix, translation(0.0, 0.0, SHIFT)), cfg)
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
        out["capped"] += int(m0.capped)
        out["samples"] += m0.samples
        out["review"] += int(m0.needs_review)
        if progress and out["tested"] % 20 == 0:
            progress(out["tested"])
    return out
