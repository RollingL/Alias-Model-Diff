# -*- coding: utf-8 -*-
"""需要采样才能下结论的那一步（开发方案第 6.3 节的后半段、第 6.6、6.8 节）：把 geom 算出的指标变成结论。

原则：宁可多报也不漏报。凡是只能近似比较、或计算过程有疑点的，都加上“待复核”标记并写明原因。
"""
from __future__ import annotations

import math

from amd.diff import result as R
from amd.geom import bound, shell, subdiv
from amd.geom.deviation import DevConfig, deviation_surfaces

MESH_NOISE = 0.02          # 壳、平面网格化本身带来的差异上限（两倍弦高容差，毫米）


def _item(status, old, new, flags=(), **kw):
    return R.DiffItem(status, new.kind, old.key, new.key, old.path, new.path, list(flags), **kw)


def _metrics_dict(m):
    d = {"base_max": m.base_max, "base_rms": m.base_rms, "base_p95": m.base_p95, "normal_max": m.normal_max,
         "samples": float(m.samples)}
    if math.isfinite(m.visible_max):
        d["visible_max"] = m.visible_max
    if m.boundary_max is not None:
        d["boundary_max"] = m.boundary_max
    return d


def classify_metrics(old, new, m, cfg, reparameterized):
    """曲面（或一组曲面）的采样指标 → 结论。"""
    flags, notes = [], list(m.notes)
    if m.normal_flipped:
        flags.append(R.NORMAL_FLIPPED)
    if m.unconverged:
        notes.append("有 %d 个采样点投影没有收敛" % m.unconverged)
    finite_vis = m.visible_max if math.isfinite(m.visible_max) else m.base_max
    if m.base_max > cfg.dist_tol or m.normal_max > cfg.angle_tol:
        status = R.GEOMETRY_MODIFIED
    elif m.visible_max > cfg.dist_tol:
        status = R.TRIM_MODIFIED
        if m.boundary_approx and math.isfinite(m.visible_max) and m.visible_max <= max(cfg.dist_tol, m.boundary_resolution):
            notes.append("裁剪边界只能近似比较（精度约 %.3g mm），差异可能并不存在" % m.boundary_resolution)
    elif m.area_suspect:
        status = R.TRIM_MODIFIED
        notes.append("可见区域图一致但网格面积不一致，可能有很小的孔或缺口")
    else:
        status = R.WITHIN_TOL
    if notes:
        flags.append(R.NEEDS_REVIEW)
    return _item(status, old, new, flags, max_dev=max(m.base_max, finite_vis), metrics=_metrics_dict(m),
                 reparameterized=reparameterized and status == R.WITHIN_TOL, note="；".join(notes))


def _classify_mesh(old, new, cfg):
    if old.mesh is None or new.mesh is None:
        return _item(R.GEOMETRY_MODIFIED, old, new, [R.NEEDS_REVIEW], note="有一边没有取到网格，无法比较")
    r = shell.compare_mesh_nodes(old, new)
    metrics = {"base_max": r.max_dev, "area_old": r.area_old, "area_new": r.area_new}
    if r.max_dev <= cfg.dist_tol:
        return _item(R.WITHIN_TOL, old, new, max_dev=r.max_dev, metrics=metrics, note="整体网格比较（近似）")
    if r.max_dev <= cfg.dist_tol + MESH_NOISE:
        return _item(R.GEOMETRY_MODIFIED, old, new, [R.NEEDS_REVIEW], max_dev=r.max_dev, metrics=metrics,
                     note="整体网格比较（近似）；差异和网格化误差同一量级，可能并不存在")
    return _item(R.GEOMETRY_MODIFIED, old, new, max_dev=r.max_dev, metrics=metrics, note="整体网格比较（近似）")


def _classify_subdiv(old, new, cfg):
    r = subdiv.compare_subdiv(old, new, cfg)
    flags = [R.NEEDS_REVIEW] if (r.metrics is not None and r.metrics.needs_review) else []
    metrics = _metrics_dict(r.metrics) if r.metrics is not None else {}
    if r.vertex_max is not None:
        metrics["vertex_max"] = r.vertex_max
    note = "；".join(r.notes + (["偏差是近似值"] if r.approx else []))
    if r.case in (subdiv.IDENTICAL, subdiv.MOVED):
        dev_ok = r.max_dev <= cfg.dist_tol and (r.metrics is None or r.metrics.normal_max <= cfg.angle_tol)
        return _item(R.WITHIN_TOL if dev_ok else R.GEOMETRY_MODIFIED, old, new, flags, max_dev=r.max_dev,
                     proven=r.proven, metrics=metrics, note=note or ("" if dev_ok else "顶点移动"))
    return _item(R.GEOMETRY_MODIFIED, old, new, flags, max_dev=r.max_dev, metrics=metrics, note=note)


def make_deviation(cfg=None):
    """返回 classify_pair 用的 deviation(old, new) 回调。"""
    cfg = cfg or DevConfig()

    def deviation(old, new):
        if old.kind == "subdiv":
            return _classify_subdiv(old, new, cfg)
        if old.mesh is not None or new.mesh is not None or not (old.surfaces and new.surfaces):
            return _classify_mesh(old, new, cfg)
        m = deviation_surfaces(old.surfaces, old.global_matrix, new.surfaces, new.global_matrix, cfg)
        repar = not bound.same_structure(old, new)
        if not repar:          # 结构相同但控制点对不上号（例如曲面反向）：也算重新参数化
            repar = bound.max_cv_displacement_world(old, new) > max(cfg.dist_tol, 4.0 * m.base_max)
        return classify_metrics(old, new, m, cfg, repar)
    return deviation
