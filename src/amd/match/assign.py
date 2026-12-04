# -*- coding: utf-8 -*-
"""配对（开发方案第 6.2 节）：把旧文件和新文件里的对象一一对应起来。

L1 指纹相同 → L2 位置（所在组 + 名称）相同 → LM 局部指纹相同（整体被移动）→ L3 空间候选 + 相似度 + 匈牙利算法 → 剩下的是新增 / 删除。
只用节点的属性（指纹、包围盒、质心、名称），不读几何。所有结果都排序，相同输入得到相同输出。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from amd.match import candidates as C
from amd.match import similarity as S
from amd.model.snapshot import GEOMETRY_KINDS

LOOSE_SCORE = 0.3            # L2 里自动名对象还要满足的宽松相似度
LOCAL_BUCKET_MAX = 2000      # 局部指纹相同的对象多于这个数时不在 LM 层处理（留给 L3）


@dataclass
class Pair:
    old: object
    new: object
    level: str                               # "L1" / "L2" / "LM" / "L3"
    score: float = 1.0
    confidence: float = 1.0                  # 最优分数 − 次优分数；L1、L2 记 1.0


@dataclass
class MatchResult:
    pairs: List[Pair] = field(default_factory=list)
    added: List[object] = field(default_factory=list)
    deleted: List[object] = field(default_factory=list)
    parent_map: Dict[Tuple[int, ...], Tuple[int, ...]] = field(default_factory=dict)     # 旧组 → 新组


def _group_map(pairs, old_groups, new_groups):
    """根据已配对的子节点投票，推出 旧组 → 新组；再往上一层层推。最后把还没着落、路径相同的组补上。"""
    votes = {}

    def vote(a, b):
        if a and b:
            votes.setdefault(a, {}).setdefault(b, 0)
            votes[a][b] += 1
    for p in pairs:
        vote(p.old.parent_key, p.new.parent_key)
    mapping, used = {}, set()
    frontier = True
    while frontier:
        frontier = False
        for a in sorted(votes, key=lambda k: (-len(k), k)):
            if a in mapping:
                continue
            best = sorted(votes[a].items(), key=lambda kv: (-kv[1], kv[0]))
            b = next((k for k, _ in best if k not in used), None)
            if b is None:
                continue
            mapping[a] = b
            used.add(b)
            vote(a[:-1], b[:-1])
            frontier = True
    by_path = {}
    for g in new_groups:
        by_path.setdefault(g.names, []).append(g)
    for g in old_groups:
        hit = by_path.get(g.names, [])
        if g.key not in mapping and len(hit) == 1 and hit[0].key not in used:
            mapping[g.key] = hit[0].key
            used.add(hit[0].key)
    return mapping


def _l1(olds, news):
    pairs, bo, bn = [], {}, {}
    for n in olds:
        if n.fp_world:
            bo.setdefault((n.kind, n.fp_world), []).append(n)
    for n in news:
        if n.fp_world:
            bn.setdefault((n.kind, n.fp_world), []).append(n)
    for k in sorted(set(bo) & set(bn)):
        a, b = sorted(bo[k], key=lambda n: n.key), sorted(bn[k], key=lambda n: n.key)
        for names_equal in (True, False):          # 完全重合的重复对象：先配路径相同的，再按顺序配
            for x in list(a):
                y = next((y for y in b if (y.names == x.names) or not names_equal), None)
                if y is not None:
                    pairs.append(Pair(x, y, "L1"))
                    a.remove(x)
                    b.remove(y)
    return pairs


def _l2(olds, news, parent_map, auto_pattern, weights):
    def index(nodes, keyfn):
        d = {}
        for n in nodes:
            d.setdefault(keyfn(n), []).append(n)
        return d
    pairs, taken = [], set()
    passes = ((lambda n: (parent_map.get(n.parent_key, None if n.parent_key else ()), n.name, n.kind),
               lambda n: (n.parent_key, n.name, n.kind)),
              (lambda n: (parent_map.get(n.parent_key, None if n.parent_key else ()), S.base_name(n.name), n.kind),
               lambda n: (n.parent_key, S.base_name(n.name), n.kind)),
              (lambda n: (n.names, n.kind), lambda n: (n.names, n.kind)))
    for ko, kn in passes:
        io = index([n for n in olds if n.key not in taken], ko)
        inn = index([n for n in news if ("n", n.key) not in taken], kn)
        for k in sorted(set(io) & set(inn), key=repr):
            if k[0] is None or len(io[k]) != 1 or len(inn[k]) != 1:
                continue
            a, b = io[k][0], inn[k][0]
            if S.is_auto_name(a.name, auto_pattern):
                if not (a.bbox_world and b.bbox_world) or S.score(a, b, weights) < LOOSE_SCORE:
                    continue
            pairs.append(Pair(a, b, "L2"))
            taken.add(a.key)
            taken.add(("n", b.key))
    return pairs


def _lm(olds, news):
    """局部指纹（控制点用局部坐标，含裁剪）相同：同一个对象被整体移动了。
    一边一个就直接配；有好几个一模一样的（复制件），按质心距离总和最小来分配——它们彼此完全相同，
    谁配谁结论都一样，所以不算“配对不确定”。"""
    bo, bn = {}, {}
    for nodes, d in ((olds, bo), (news, bn)):
        for n in nodes:
            if n.fp_local and n.centroid_world:
                d.setdefault((n.kind, n.fp_local), []).append(n)
    pairs = []
    for k in sorted(set(bo) & set(bn)):
        a, b = sorted(bo[k], key=lambda n: n.key), sorted(bn[k], key=lambda n: n.key)
        if len(a) == 1 and len(b) == 1:
            pairs.append(Pair(a[0], b[0], "LM"))
            continue
        if max(len(a), len(b)) > LOCAL_BUCKET_MAX:
            continue
        D = np.linalg.norm(np.array([n.centroid_world for n in a])[:, None, :]
                           - np.array([n.centroid_world for n in b])[None, :, :], axis=2)
        ri, ci = linear_sum_assignment(D)
        pairs += [Pair(a[r], b[c], "LM") for r, c in zip(ri, ci)]
    return pairs


def _l3(olds, news, factor, min_score, weights):
    cand = C.spatial_candidates(olds, news, factor)
    scored = {}
    for i, j in cand:
        s = S.score(olds[i], news[j], weights)
        if s >= min_score:
            scored[(i, j)] = s
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for i, j in scored:
        parent[find(("o", i))] = find(("n", j))
    comps = {}
    for (i, j), s in scored.items():
        comps.setdefault(find(("o", i)), []).append((i, j, s))
    pairs = []
    for root in sorted(comps, key=lambda r: min(comps[r])):
        edges = sorted(comps[root])
        rows, cols = sorted(set(e[0] for e in edges)), sorted(set(e[1] for e in edges))
        ri_, ci_ = {v: k for k, v in enumerate(rows)}, {v: k for k, v in enumerate(cols)}
        M = np.full((len(rows), len(cols)), 0.0)
        for i, j, s in edges:
            M[ri_[i], ci_[j]] = s
        ri, ci = linear_sum_assignment(-M)
        for r, c in zip(ri, ci):
            s = M[r, c]
            if s < min_score:
                continue
            others = [x for k, x in enumerate(M[r]) if k != c] + [x for k, x in enumerate(M[:, c]) if k != r]
            pairs.append(Pair(olds[rows[r]], news[cols[c]], "L3", float(s), float(s - max(others + [0.0]))))
    return pairs


def match(old_nodes, new_nodes, matching_cfg=None, kinds=GEOMETRY_KINDS, describe=None):
    """old_nodes / new_nodes 是两份快照的全部节点（不需要带几何）。
    describe(旧节点列表, 新节点列表)：L3 之前对还没配上的节点调用一次，用来把包围盒、质心换成“可见区域”的，
    并填上粗采样点 coarse_pts。"""
    cfg = matching_cfg or {}
    weights = {k: v for k, v in (cfg.get("weights") or S.DEFAULT_WEIGHTS).items() if k in S.DEFAULT_WEIGHTS}
    auto = cfg.get("auto_name_pattern", S.DEFAULT_AUTO_NAME)
    olds = [n for n in old_nodes if n.kind in kinds]
    news = [n for n in new_nodes if n.kind in kinds]
    og, ng = [n for n in old_nodes if n.kind == "group"], [n for n in new_nodes if n.kind == "group"]
    res = MatchResult()

    def rest():
        so, sn = set(p.old.key for p in res.pairs), set(p.new.key for p in res.pairs)
        return [n for n in olds if n.key not in so], [n for n in news if n.key not in sn]
    res.pairs += _l1(olds, news)
    ro, rn = rest()
    res.pairs += _l2(ro, rn, _group_map(res.pairs, og, ng), auto, weights)
    ro, rn = rest()
    res.pairs += _lm(ro, rn)
    ro, rn = rest()
    if describe is not None and ro and rn:
        describe(ro, rn)
    res.pairs += _l3([n for n in ro if n.bbox_world], [n for n in rn if n.bbox_world],
                     float(cfg.get("search_radius_factor", 0.5)), float(cfg.get("min_score", 0.5)), weights)
    res.deleted, res.added = rest()
    res.pairs.sort(key=lambda p: p.new.key)
    res.parent_map = _group_map(res.pairs, og, ng)
    return res
