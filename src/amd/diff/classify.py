# -*- coding: utf-8 -*-
"""已配对对象的判定（开发方案第 6.3、6.8 节）。

这里实现的是**不需要采样就能下结论**的那几步：指纹相同、控制点位移上界、只移动了位置，
以及细分曲面的各种情况。classify_fast 返回 None 表示“必须采样计算偏差才能下结论”，那一步
（第 6.4 节）依赖裁剪数据和 OCCT，等 M0 探针结果确定后实现，到时作为 deviation 参数传进来。
"""
from __future__ import annotations

import re

from amd.diff import result as R
from amd.geom import bound

_AUTO_NUMBER = re.compile(r"#\d+")


def base_name(name):
    """去掉 Alias 自动加的编号（#123）。真实文件里这些编号每次保存都可能变。"""
    return _AUTO_NUMBER.sub("", name or "")


def attribute_flags(old, new, parent_map=None):
    """与几何结论无关的附加标记。parent_map 是 旧组 NodeKey → 新组 NodeKey 的配对结果；
    给了它才能判断 REPARENTED（否则分不清“换了父组”和“父组只是改了名或挪了顺序”）。"""
    flags = []
    if base_name(old.name) != base_name(new.name):       # 只有 # 后面的自动编号不同，不算改名
        flags.append(R.RENAMED)
    if old.layer != new.layer:
        flags.append(R.LAYER_CHANGED)
    if old.shader != new.shader:
        flags.append(R.SHADER_CHANGED)
    if old.visible != new.visible:
        flags.append(R.VISIBILITY_CHANGED)
    if parent_map is not None and len(old.key) + len(new.key) > 2:
        if parent_map.get(old.parent_key, None if len(old.key) > 1 else ()) != new.parent_key:
            flags.append(R.REPARENTED)
    return flags


def _item(status, old, new, flags, **kw):
    return R.DiffItem(status, new.kind, old.key, new.key, old.path, new.path, list(flags), **kw)


def added(new):
    return R.DiffItem(R.ADDED, new.kind, None, new.key, None, new.path)


def deleted(old):
    return R.DiffItem(R.DELETED, old.kind, old.key, None, old.path, None)


def _classify_subdiv(old, new, tol, flags):
    a, b = old.subdiv, new.subdiv
    has_limit = bool(a.limit_surfaces) and bool(b.limit_surfaces)
    same_faces = (len(a.verts), a.face_counts, a.face_indices) == (len(b.verts), b.face_counts, b.face_indices)
    if bound.same_subdiv_topology(a, b):
        d = bound.max_vertex_displacement_world(old, new)
        if d <= tol:
            return _item(R.WITHIN_TOL, old, new, flags, max_dev=d, proven=True)
        if has_limit:
            return None                                    # 用极限曲面采样算实际偏差
        return _item(R.GEOMETRY_MODIFIED, old, new, flags, max_dev=d, note="顶点移动；偏差是上界（没有极限曲面）")
    if same_faces:
        return _item(R.GEOMETRY_MODIFIED, old, new, flags, note="折痕变化")
    if has_limit:
        return None
    return _item(R.GEOMETRY_MODIFIED, old, new, flags, note="拓扑变化；没有极限曲面，无法给出精确偏差")


def classify_fast(old, new, dist_tol, parent_map=None):
    """对一对已配对的节点下结论。返回 DiffItem；需要采样才能下结论时返回 None。"""
    if old.kind != new.kind:
        raise ValueError("只能比较同一种类的对象（%s 和 %s）" % (old.kind, new.kind))
    flags = attribute_flags(old, new, parent_map)
    if not old.has_geometry() and not new.has_geometry():
        return _item(R.UNCHANGED, old, new, flags, note="不比较几何")
    if old.fp_world is not None and old.fp_world == new.fp_world:
        return _item(R.UNCHANGED, old, new, flags, max_dev=0.0, proven=True)
    if old.kind == "subdiv":
        return _classify_subdiv(old, new, dist_tol, flags)
    structure = bound.same_structure(old, new)
    if structure and bound.same_trims(old, new):
        d = bound.max_cv_displacement_world(old, new)
        if d <= dist_tol:                                  # 严格证明：曲面偏差 ≤ 控制点最大位移
            return _item(R.WITHIN_TOL, old, new, flags, max_dev=d, proven=True)
    if old.fp_local is not None and old.fp_local == new.fp_local and structure:
        d = bound.max_cv_displacement_world(old, new)      # 只移动了位置
        return _item(R.MOVED, old, new, flags, max_dev=d, note="局部几何相同，只是位置变了")
    return None


def classify_pair(old, new, dist_tol, parent_map=None, deviation=None):
    """完整判定。deviation(old, new) 是第 6.4 节的采样偏差计算（以后实现），它返回 DiffItem。
    没有提供 deviation 而又必须采样时，结论记为“几何修改 + 待复核”，宁可多报也不漏报。"""
    item = classify_fast(old, new, dist_tol, parent_map)
    if item is not None:
        return item
    if deviation is not None:
        item = deviation(old, new)
        item.flags = sorted(set(item.flags) | set(attribute_flags(old, new, parent_map)), key=R.FLAGS.index)
        return item
    return _item(R.GEOMETRY_MODIFIED, old, new, attribute_flags(old, new, parent_map) + [R.NEEDS_REVIEW],
                 note="需要采样计算偏差，但偏差计算模块还没有提供")
