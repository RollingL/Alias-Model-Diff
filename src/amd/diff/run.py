# -*- coding: utf-8 -*-
"""一次完整的比较：配对 → 逐对判定 → DiffResult（开发方案第 4.2、6.2、6.3 节）。

配对只用节点属性，不读几何；指纹相同的直接下结论；其余的才把两边的几何读出来计算。
"""
from __future__ import annotations

import time

import numpy as np

from amd.diff import classify, result as R, sampled
from amd.geom.deviation import DevConfig
from amd.match import assign
from amd.model import store
from amd.model.snapshot import transform_point

COARSE_POINTS = 200
PARALLEL_MIN = 64            # 要采样的不到这么多对时，不值得另起进程
PARALLEL_CHUNK = 8
VERIFY_RATIO = 0.02          # 实测偏差不到对象大小的 2%：几何本身已经证明配对是对的，不再标“配对不确定”


def _thin(a, n):
    return a if a.shape[0] <= n else a[np.linspace(0, a.shape[0] - 1, n).astype(int)]


def visible_points(node):
    """节点“实际露出来的部分”上的一小批采样点（世界坐标）。裁剪曲面取可见格子中心和边界点，
    不裁剪的取 9×9 网格；细分曲面和网格取顶点。取不到时返回 None。"""
    from amd.geom.nurbs import Surface
    from amd.geom.trim import MaskView
    pts = []
    for sd in node.surfaces:
        S = Surface(sd, node.global_matrix)
        if sd.trim_mask is not None:
            mk = MaskView(sd)
            cu, cv = mk.active_centres()
            uv = np.concatenate([np.stack([cu, cv], axis=1), mk.buv]) if cu.size or mk.buv.size else np.zeros((0, 2))
            if uv.shape[0] == 0:
                continue
            uv = _thin(uv, COARSE_POINTS)
            pts.append(S.point(np.clip(uv[:, 0], S.u0, S.u1), np.clip(uv[:, 1], S.v0, S.v1)))
        else:
            t = np.linspace(0.0, 1.0, 9)
            uu, vv = np.meshgrid(S.u0 + (S.u1 - S.u0) * t, S.v0 + (S.v1 - S.v0) * t, indexing="ij")
            pts.append(S.point(uu.ravel(), vv.ravel()))
    raw = node.subdiv.points() if node.subdiv is not None else (node.mesh.points() if node.mesh is not None else [])
    if raw:
        pts.append(_thin(np.array([transform_point(p, node.global_matrix) for p in raw]), COARSE_POINTS))
    return np.concatenate(pts) if pts else None


def _may_match(nodes, others, factor):
    """nodes 里哪些对象“有可能”在 others 里找到候选。必要条件：两个包围盒之间的距离不超过
    factor × 较大的对角线（可见区域一定在控制点包围盒里面，所以用原始包围盒判断不会漏）。
    没有这种可能的对象不必去读几何、取采样点——文件之间差别很大时，这一步能省掉大部分时间。"""
    keep = np.zeros(len(nodes), dtype=bool)
    for kind in set(n.kind for n in nodes):
        ia = [i for i, n in enumerate(nodes) if n.kind == kind and n.bbox_world]
        B = np.array([n.bbox_world for n in others if n.kind == kind and n.bbox_world], dtype=float).reshape(-1, 6)
        if not ia or B.shape[0] == 0:
            continue
        A = np.array([nodes[i].bbox_world for i in ia], dtype=float)
        da, db = np.linalg.norm(A[:, 3:] - A[:, :3], axis=1), np.linalg.norm(B[:, 3:] - B[:, :3], axis=1)
        for s0 in range(0, A.shape[0], 2000):
            a = A[s0:s0 + 2000]
            gap = np.maximum(0.0, np.maximum(a[:, None, :3] - B[None, :, 3:], B[None, :, :3] - a[:, None, 3:]))
            dist = np.linalg.norm(gap, axis=2)
            ok = dist <= factor * np.maximum(da[s0:s0 + 2000, None], db[None, :]) * 1.001 + 1e-6
            keep[np.array(ia[s0:s0 + 2000])[ok.any(axis=1)]] = True
    return keep


def make_describe(load_old, load_new, factor=0.5):
    def describe(olds, news):
        todo = ((olds, load_old, _may_match(olds, news, factor)), (news, load_new, _may_match(news, olds, factor)))
        for nodes, load, need in todo:
            for n, wanted in zip(nodes, need):
                if not wanted:
                    continue
                full = load(n.key) if load is not None else n
                try:
                    P = visible_points(full) if full is not None else None
                except Exception:
                    P = None
                if P is not None and P.shape[0]:
                    n.coarse_pts = P
                    lo, hi = P.min(axis=0), P.max(axis=0)
                    n.bbox_world = tuple(float(x) for x in lo) + tuple(float(x) for x in hi)
                    n.centroid_world = tuple(float(x) for x in P.mean(axis=0))
    return describe


def _merge_stats(st):
    from amd.geom import nurbs
    nurbs.STATS["unconverged"] += st["unconverged"]
    nurbs.STATS["on_edge"] += st["on_edge"]
    for k in ("dec", "move", "dist"):
        nurbs.STATS[k].extend(st[k])
        del nurbs.STATS[k][:-5000]


_W = {}


def _worker_init(old_path, new_path, cfg, parent_map):
    dc = DevConfig.from_config(cfg)
    _W.update(ro=store.Reader(old_path), rn=store.Reader(new_path), dc=dc, dev=sampled.make_deviation(dc), pm=parent_map)


def _worker_run(chunk):
    from amd.geom import nurbs
    nurbs.STATS.update({"unconverged": 0, "on_edge": 0, "dec": [], "move": [], "dist": []})
    out = []
    for k, ko, kn in chunk:
        it = classify.classify_pair(_W["ro"].node(ko), _W["rn"].node(kn), _W["dc"].dist_tol, _W["pm"], _W["dev"])
        out.append((k, it.to_dict()))
    return out, dict(nurbs.STATS)


def _square(x):
    import numpy
    return int(numpy.int64(x) ** 2)


def pool_check(workers=2):
    """另起几个进程算一道小题，确认打包后的程序也能并行。"""
    import multiprocessing
    with multiprocessing.get_context("spawn").Pool(workers) as p:
        return p.map(_square, range(8)) == [i * i for i in range(8)]


def worker_count(cfg):
    """同时计算的进程数。配置里写 auto 时：CPU 核数减 1，最多 8 个。"""
    import os
    w = cfg.get("performance", {}).get("compute_workers", "auto")
    if w == "auto":
        return max(1, min(8, (os.cpu_count() or 2) - 1))
    return max(1, int(w))


def make_pool(old_path, new_path, cfg, workers):
    """返回 pool(分好块的任务, 组映射) → 逐块产出结果。每个进程自己打开两份快照，只读。"""
    def pool(chunks, parent_map):
        import multiprocessing
        ctx = multiprocessing.get_context("spawn")
        with ctx.Pool(min(workers, len(chunks)), _worker_init, (old_path, new_path, cfg, parent_map)) as p:
            for res in p.imap(_worker_run, chunks):
                yield res
    return pool


def diff_nodes(old_nodes, new_nodes, cfg, load_old=None, load_new=None, progress=None, pool=None):
    """old_nodes / new_nodes：两份快照的全部节点。load_old(key) / load_new(key) 返回带几何的节点；
    不给的话就认为传进来的节点已经带几何。cfg 是完整配置（amd.config）。"""
    t0 = time.time()
    dc = DevConfig.from_config(cfg)
    dev = sampled.make_deviation(dc)
    review_margin = float(cfg["matching"].get("review_margin", 0.1))
    split_ratio = float(cfg["matching"].get("split_ratio", 0.2))
    split, l3_stats = [], []
    m = assign.match(old_nodes, new_nodes, cfg["matching"], tuple(cfg["objects"]["compare"]),
                     make_describe(load_old, load_new, float(cfg["matching"].get("search_radius_factor", 0.5))))
    t_match = time.time() - t0
    items, sampled_n = [], 0
    drafts, pending = [], []                 # 先把不用采样的都判完；要采样的攒起来，可以分给几个进程同时算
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
                pending.append((k, a.key, b.key) if pool is not None else (k, a, b))
        drafts.append(it)
    t_fast = time.time() - t0 - t_match
    t_s0 = time.time()
    done = 0
    if pool is not None and len(pending) >= PARALLEL_MIN:
        chunks = [pending[i:i + PARALLEL_CHUNK] for i in range(0, len(pending), PARALLEL_CHUNK)]
        for part, stats in pool(chunks, m.parent_map):
            for k, d in part:
                drafts[k] = R.DiffItem.from_dict(d)
            _merge_stats(stats)
            done += len(part)
            if progress:
                progress(done, len(pending))
    else:
        for k, a, b in pending:
            if pool is not None:
                a, b = load_old(a), load_new(b)
            drafts[k] = classify.classify_pair(a, b, dc.dist_tol, m.parent_map, dev)
            done += 1
            if progress and done % 50 == 0:
                progress(done, len(pending))
    t_sampled = time.time() - t_s0
    for k, p in enumerate(m.pairs):
        a, b, it = p.old, p.new, drafts[k]
        it.confidence = round(p.confidence, 6)
        if p.level == "L3":
            size = max(assign.S.diag(p.old), assign.S.diag(p.new))
            dev_ = it.max_dev if it.max_dev is not None else 0.0
            l3_stats.append((round(p.score, 4), round(dev_, 6), round(size, 4), it.status))
            if it.status in (R.GEOMETRY_MODIFIED, R.TRIM_MODIFIED) and b.kind != "subdiv" and dev_ > split_ratio * size:
                # 差别大到和对象本身的大小差不多：只是碰巧在同一个位置的两个不同对象，拆成“删除 + 新增”
                why = "同一位置上最像的对象差别也很大（最大偏差 %.4g mm，对象大小 %.4g mm），不当作同一个对象" % (dev_, size)
                for x in (classify.deleted(p.old), classify.added(p.new)):
                    x.note = why
                    split.append(x)
                continue
            it.note = "；".join(x for x in (it.note, "按位置和形状配对（相似度 %.2f）" % p.score) if x)
            if p.confidence < review_margin and R.NEEDS_REVIEW not in it.flags and dev_ > VERIFY_RATIO * size:
                it.flags = sorted(set(it.flags) | {R.NEEDS_REVIEW}, key=R.FLAGS.index)
                it.note += "；有其他相近的候选，配对不确定"
        items.append(it)
    items += split
    items += [classify.added(n) for n in m.added] + [classify.deleted(n) for n in m.deleted]
    other = {}
    for side, nodes in (("old", old_nodes), ("new", new_nodes)):
        for n in nodes:
            if n.kind not in cfg["objects"]["compare"] and n.kind != "group":
                other.setdefault(n.kind, {"old": 0, "new": 0})[side] += 1
    levels = {}
    for p in m.pairs:
        levels[p.level] = levels.get(p.level, 0) + 1
    if split:
        levels["L3"] -= len(split) // 2
    res = R.DiffResult(items, {"dist_tol": dc.dist_tol, "angle_tol": dc.angle_tol, "pair_levels": levels,
                               "sampled_pairs": sampled_n, "count_only": other,
                               "split_pairs": len(split) // 2, "l3_stats": l3_stats,
                               "group_map": {".".join(map(str, k)): ".".join(map(str, v)) for k, v in sorted(m.parent_map.items())},
                               "seconds": {"match": round(t_match, 3), "fast": round(t_fast, 3), "sampled": round(t_sampled, 3), "total": round(time.time() - t0, 3)}})
    return res.sort()


def diff_snapshots(old_path, new_path, cfg, progress=None, workers=None):
    """比较两份快照文件。workers 大于 1 时，需要采样的那些对分给几个进程同时算（结果和单进程完全相同）。"""
    workers = worker_count(cfg) if workers is None else workers
    olds = list(store.iter_nodes(old_path, with_geometry=False))
    news = list(store.iter_nodes(new_path, with_geometry=False))
    ro, rn = store.Reader(old_path), store.Reader(new_path)
    try:
        res = diff_nodes(olds, news, cfg, ro.node, rn.node, progress,
                         make_pool(old_path, new_path, cfg, workers) if workers > 1 else None)
        res.meta["workers"] = workers
    finally:
        ro.close()
        rn.close()
    res.meta["old"], res.meta["new"] = store.read_meta(old_path), store.read_meta(new_path)
    return res
