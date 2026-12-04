# -*- coding: utf-8 -*-
"""剪枝导出（开发方案第 8.3 节）：打开新文件的副本，删掉不在保留集合里的节点，另存。

只做删除，不改动任何保留下来的几何；导出文件的正确性由调用方另起进程重新提取、核对指纹来证明。
用到的接口都已由探针确认：delete_object、delete_history / has_history（模块级函数）、store、
diag_color、create_layer、set_layer。只用标准库。
"""
from __future__ import annotations

import time

from amd.alias_io import bootstrap, extract

DELETE_KINDS = ("surface", "shell", "face", "subdiv", "curve", "mesh", "group")     # “other”（相机、灯光等）一律不动
COLOR_ADDED, COLOR_MODIFIED = (0, 200, 60, 255), (255, 140, 0, 255)                # 差异着色：新增绿色，修改橙色
LAYER_ADDED, LAYER_MODIFIED = "DIFF_ADDED", "DIFF_MODIFIED"


def prune(A, keep, tags=None, options=None, progress=None):
    """keep: {NodeKey: 名称路径}（保留的叶子、组，以及它们的全部祖先）。tags: {NodeKey: "ADDED" / "MODIFIED"}。
    返回统计。名称路径对不上（打开的不是生成计划时的那个文件）时抛 AliasError，此时什么都没删。"""
    tags, options = tags or {}, options or {}
    t0 = time.time()
    nodes = []
    for node, key, names, kind, tn, geom in extract.walk(A):
        nodes.append((node, key, "/".join(names), kind))
    by_key = {n[1]: n for n in nodes}
    for k, path in keep.items():
        got = by_key.get(k)
        if got is None:
            raise bootstrap.AliasError("导出计划里的节点在文件里找不到：%s" % path)
        if got[2] != path:
            raise bootstrap.AliasError("导出计划和文件对不上：位置 %s 处应该是 %s，实际是 %s" % (
                ".".join(map(str, k)), path, got[2]))
    protected = set()                     # 相机、灯光等“其它”节点和它们的上级组：不删
    for node, key, path, kind in nodes:
        if kind == "other":
            for d in range(1, len(key) + 1):
                protected.add(key[:d])
    stats = {"nodes": len(nodes), "kept": len(keep), "protected": len(protected), "deleted_top": 0, "deleted_total": 0,
             "delete_failed": {}, "history_cut": 0, "history_failed": 0, "colored": 0, "layered": 0, "notes": []}
    for node, key, path, kind in nodes:   # 先断开保留对象的构建历史，再删别的（否则删掉“原料”可能触发重算）
        if key in keep and kind not in ("group", "other"):
            try:
                if A.has_history(node):
                    A.delete_history(node)
                    stats["history_cut"] += 1
            except Exception:
                stats["history_failed"] += 1
    stay = set(keep) | protected
    # 只删“最上面一层”：上级已经要删的不用再单独删
    gone = set()
    top = []
    for n in nodes:                       # nodes 是深度优先顺序，上级一定排在下级前面
        k = n[1]
        if k in stay or n[3] not in DELETE_KINDS:
            continue
        if any(k[:d] in gone for d in range(1, len(k))):
            stats["deleted_total"] += 1
            gone.add(k)
            continue
        gone.add(k)
        top.append(n)
    for i, (node, key, path, kind) in enumerate(reversed(top)):      # 从后往前删，前面节点的兄弟关系不受影响
        try:
            st = node.delete_object()
            if bootstrap.is_ok(A, st):
                stats["deleted_top"] += 1
                stats["deleted_total"] += 1
            else:
                name = bootstrap.status_name(A, st)
                stats["delete_failed"][name] = stats["delete_failed"].get(name, 0) + 1
        except Exception as e:
            stats["delete_failed"][type(e).__name__] = stats["delete_failed"].get(type(e).__name__, 0) + 1
        if progress and (i + 1) % 500 == 0:
            progress(i + 1, len(top), "delete")
    if options.get("tag_diff_color"):
        for k, tag in sorted(tags.items()):
            try:
                by_key[k][0].diag_color = COLOR_ADDED if tag == "ADDED" else COLOR_MODIFIED
                stats["colored"] += 1
            except Exception as e:
                stats["notes"].append("着色失败 %s: %s" % (type(e).__name__, e))
                break
    if options.get("tag_diff_layers"):
        try:
            layers = {"ADDED": A.create_layer(LAYER_ADDED), "MODIFIED": A.create_layer(LAYER_MODIFIED)}
            for k, tag in sorted(tags.items()):
                if bootstrap.is_ok(A, by_key[k][0].set_layer(layers["ADDED" if tag == "ADDED" else "MODIFIED"])):
                    stats["layered"] += 1
        except Exception as e:
            stats["notes"].append("挂图层失败 %s: %s" % (type(e).__name__, e))
    stats["prune_seconds"] = time.time() - t0
    return stats


def save(A, path):
    """另存整个场景。path 必须是纯英文路径。"""
    st = A.store(path)
    if not bootstrap.is_ok(A, st):
        raise bootstrap.AliasError("Alias 另存失败（%s）：%s" % (bootstrap.status_name(A, st), path))
