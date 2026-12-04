# -*- coding: utf-8 -*-
"""amd diag（开发方案第 10.6 节）：单个对象的诊断，不超过 60 行，用来贴回开发会话。

读取一次比较留下的 diff_result.json 和缓存里的两份快照，重新计算这个对象的偏差，
给出类型、阶数、节点向量、控制点数量、包围盒、偏差最大点的坐标，以及该点附近 4×4 范围内的控制点。
"""
from __future__ import annotations

import os

import numpy as np

from amd import textreport
from amd.diff import result as R
from amd.geom.deviation import DevConfig, deviation_surfaces
from amd.model import store
from amd.model.snapshot import transform_point

MAX_LINES = 60


def find_items(result, query):
    """按名称路径找对象：先找完全相同的，找不到再找“包含这段文字”的。"""
    exact = [it for it in result.items if query in (it.new_path, it.old_path)]
    if exact:
        return exact
    return [it for it in result.items if query in (it.new_path or "") or query in (it.old_path or "")]


def _knots(k, sig):
    return "%d 个: %s" % (len(k), textreport.fmt_seq(k, sig, 20))


def _surface_lines(tag, node, sig):
    f = lambda x: textreport.fmt(x, sig)
    out = ["%s: %s | 种类 %s | 图层 %s | 材质 %s" % (tag, node.path, node.kind, node.layer, node.shader)]
    if node.bbox_world:
        out.append("  包围盒 %s ~ %s" % (textreport.fmt_seq(node.bbox_world[:3], sig), textreport.fmt_seq(node.bbox_world[3:], sig)))
    for i, s in enumerate(node.surfaces[:2]):
        out.append("  曲面%d: 阶数 %d/%d，form %s/%s，控制点 %d×%d，%s" % (
            i, s.u_degree, s.v_degree, s.u_form, s.v_form, s.nu, s.nv,
            ("裁剪（撒点网格 %d）" % s.trim_mask.grid) if s.trim_mask is not None else ("裁剪" if s.trimmed else "不裁剪")))
        out.append("    U 节点 %s" % _knots(s.u_knots, sig))
        out.append("    V 节点 %s" % _knots(s.v_knots, sig))
    if len(node.surfaces) > 2:
        out.append("  （共 %d 张曲面，只列前 2 张）" % len(node.surfaces))
    if node.subdiv is not None:
        out.append("  细分曲面: 顶点 %d 个" % len(node.subdiv.points()))
    if node.mesh is not None:
        out.append("  网格: 顶点 %d 个" % len(node.mesh.points()))
    return out


def _near_cvs(node, point, sig):
    """离 point 最近的控制点周围 4×4 范围内的控制点（世界坐标）。"""
    best = None
    for si, s in enumerate(node.surfaces):
        P = np.array([transform_point(s.cv(i, j)[:3], node.global_matrix) for i in range(s.nu) for j in range(s.nv)])
        d = np.linalg.norm(P - np.asarray(point), axis=1)
        k = int(np.argmin(d))
        if best is None or d[k] < best[0]:
            best = (float(d[k]), si, k // s.nv, k % s.nv, P.reshape(s.nu, s.nv, 3), s)
    if best is None:
        return []
    _, si, iu, iv, P, s = best
    u0, v0 = max(0, min(iu - 1, s.nu - 4)), max(0, min(iv - 1, s.nv - 4))
    out = ["  偏差最大点附近的控制点（曲面%d，U 序号 %d 起，V 序号 %d 起）:" % (si, u0, v0)]
    for i in range(u0, min(s.nu, u0 + 4)):
        out.append("    " + " | ".join(textreport.fmt_seq(P[i, j], sig) for j in range(v0, min(s.nv, v0 + 4))))
    return out


def node_report(result, query, cfg, old_snapshot, new_snapshot, sig=6):
    """返回诊断文本的各行（不超过 60 行）。"""
    f = lambda x: textreport.fmt(x, sig)
    hits = find_items(result, query)
    if not hits:
        return ["没有找到名称路径里含有 “%s” 的对象。" % query]
    if len(hits) > 1:
        return ["有 %d 个对象符合，请给出更完整的路径。前几个:" % len(hits)] + [
            "  %s | %s" % (R.STATUS_ZH[it.status], it.new_path or it.old_path) for it in hits[:15]]
    it = hits[0]
    lines = ["结论: %s%s | 最大偏差 %s mm | 配对置信度 %s" % (
        R.STATUS_ZH[it.status], (" " + ",".join(it.flags)) if it.flags else "",
        f(it.max_dev) if it.max_dev is not None else "-", f(it.confidence) if it.confidence is not None else "-")]
    if it.note:
        lines.append("备注: %s" % it.note)
    if it.metrics:
        lines.append("指标: %s" % "  ".join("%s=%s" % (k, f(v)) for k, v in sorted(it.metrics.items())))
    old = store.read_node(old_snapshot, it.old_key) if it.old_key is not None and old_snapshot else None
    new = store.read_node(new_snapshot, it.new_key) if it.new_key is not None and new_snapshot else None
    for tag, n in (("旧", old), ("新", new)):
        if n is not None:
            lines += _surface_lines(tag, n, sig)
    if old is not None and new is not None and old.surfaces and new.surfaces:
        try:
            m = deviation_surfaces(old.surfaces, old.global_matrix, new.surfaces, new.global_matrix, DevConfig.from_config(cfg))
            lines.append("重新计算: 曲面偏差 最大 %s / RMS %s / 95%% %s mm；可见区域 %s mm；法线 %s 度；采样点 %d 个，未收敛 %d 个" % (
                f(m.base_max), f(m.base_rms), f(m.base_p95), f(m.visible_max), f(m.normal_max), m.samples, m.unconverged))
            if m.worst_point is not None:
                lines.append("  偏差最大点（世界坐标）: %s" % textreport.fmt_seq(m.worst_point, sig))
                lines += _near_cvs(new, m.worst_point, sig)
        except Exception as e:
            lines.append("重新计算失败: %s: %s" % (type(e).__name__, e))
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES - 1] + ["（超过 %d 行，后面的省略）" % MAX_LINES]
    return [textreport.clip_line(x) for x in lines]


def run(run_dir, query, cfg):
    """返回 (报告各行, 错误说明)。"""
    path = os.path.join(run_dir, "diff_result.json")
    if not os.path.isfile(path):
        return None, "这个目录里没有 diff_result.json，请先运行一次比较：%s" % run_dir
    result = R.DiffResult.load(path)
    snaps = result.meta.get("snapshots") or [None, None]
    missing = [p for p in snaps if not p or not os.path.isfile(p)]
    lines = node_report(result, query, cfg, *(snaps if not missing else (None, None)))
    if missing:
        lines.append("（找不到这次比较用的快照缓存，所以没有几何细节；重新运行一次比较即可）")
    return lines, ""
