# -*- coding: utf-8 -*-
"""一次完整的比较：配对 → 逐对判定 → DiffResult（开发方案第 4.2、6.2、6.3 节）。

配对只用节点属性，不读几何；指纹相同的直接下结论；其余的才把两边的几何读出来计算。
"""
from __future__ import annotations

import time

from amd.diff import classify, result as R, sampled
from amd.geom.deviation import DevConfig
from amd.match import assign
from amd.model import store


def diff_nodes(old_nodes, new_nodes, cfg, load_old=None, load_new=None, progress=None):
    """old_nodes / new_nodes：两份快照的全部节点。load_old(key) / load_new(key) 返回带几何的节点；
    不给的话就认为传进来的节点已经带几何。cfg 是完整配置（amd.config）。"""
    t0 = time.time()
    dc = DevConfig.from_config(cfg)
    dev = sampled.make_deviation(dc)
    review_margin = float(cfg["matching"].get("review_margin", 0.1))
    m = assign.match(old_nodes, new_nodes, cfg["matching"], tuple(cfg["objects"]["compare"]))
    t_match = time.time() - t0
    items, sampled_n = [], 0
    for k, p in enumerate(m.pairs):
        a, b = p.old, p.new
        flags = classify.attribute_flags(a, b, m.parent_map)
        if a.fp_world is not None and a.fp_world == b.fp_world:          # 指纹相同：不用读几何
            it = R.DiffItem(R.UNCHANGED, b.kind, a.key, b.key, a.path, b.path, flags, max_dev=0.0, proven=True)
        elif a.fp_world is None or b.fp_world is None:
            it = R.DiffItem(R.UNCHANGED, b.kind, a.key, b.key, a.path, b.path, flags + [R.NEEDS_REVIEW],
                            note="有一边没有读到几何，无法比较")
        else:
            if load_old is not None:
                a, b = load_old(a.key), load_new(b.key)
            it = classify.classify_fast(a, b, dc.dist_tol, m.parent_map)
            if it is None:
                sampled_n += 1
                it = classify.classify_pair(a, b, dc.dist_tol, m.parent_map, dev)
        it.confidence = round(p.confidence, 6)
        if p.level == "L3":
            it.note = "；".join(x for x in (it.note, "按位置和形状配对（相似度 %.2f）" % p.score) if x)
            if p.confidence < review_margin and R.NEEDS_REVIEW not in it.flags:
                it.flags = sorted(set(it.flags) | {R.NEEDS_REVIEW}, key=R.FLAGS.index)
                it.note += "；有其他相近的候选，配对不确定"
        items.append(it)
        if progress and (k + 1) % 200 == 0:
            progress(k + 1, len(m.pairs))
    items += [classify.added(n) for n in m.added] + [classify.deleted(n) for n in m.deleted]
    other = {}
    for side, nodes in (("old", old_nodes), ("new", new_nodes)):
        for n in nodes:
            if n.kind not in cfg["objects"]["compare"] and n.kind != "group":
                other.setdefault(n.kind, {"old": 0, "new": 0})[side] += 1
    levels = {}
    for p in m.pairs:
        levels[p.level] = levels.get(p.level, 0) + 1
    res = R.DiffResult(items, {"dist_tol": dc.dist_tol, "angle_tol": dc.angle_tol, "pair_levels": levels,
                               "sampled_pairs": sampled_n, "count_only": other,
                               "group_map": {".".join(map(str, k)): ".".join(map(str, v)) for k, v in sorted(m.parent_map.items())},
                               "seconds": {"match": round(t_match, 3), "total": round(time.time() - t0, 3)}})
    return res.sort()


def diff_snapshots(old_path, new_path, cfg, progress=None):
    """比较两份快照文件。"""
    olds = list(store.iter_nodes(old_path, with_geometry=False))
    news = list(store.iter_nodes(new_path, with_geometry=False))
    res = diff_nodes(olds, news, cfg, lambda k: store.read_node(old_path, k), lambda k: store.read_node(new_path, k), progress)
    res.meta["old"], res.meta["new"] = store.read_meta(old_path), store.read_meta(new_path)
    return res
