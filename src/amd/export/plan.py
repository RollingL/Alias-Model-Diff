# -*- coding: utf-8 -*-
"""导出计划 ExportPlan（开发方案第 8.1–8.3 节）：由差异结果、导出模式、粒度和零件定义，
算出新文件里要保留哪些节点。纯逻辑，不碰 Alias；导出进程拿着它去剪枝。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from amd.diff import result as R
from amd.parts.parts import part_of

PLAN_VERSION = 1
MODE_ALL, MODE_ADDED, MODE_MODIFIED, MODE_MANUAL = "all", "added", "modified", "manual"


def select_leaves(result, mode, export_cfg, manual_keys=()):
    """第 1 步：按导出模式选出要导出的叶子（新文件里的 NodeKey）。"""
    if mode == MODE_MANUAL:
        known = result.by_new_key()
        missing = [k for k in manual_keys if tuple(k) not in known]
        if missing:
            raise ValueError("手动选择里有不在结果中的节点: %s" % missing[:3])
        return sorted(tuple(k) for k in manual_keys)
    out = []
    for it in result.items:
        if it.new_key is None:
            continue
        if mode == MODE_ALL:
            ok = R.exported_by_default(it, export_cfg)
        elif mode == MODE_ADDED:
            ok = it.status == R.ADDED
        elif mode == MODE_MODIFIED:
            ok = it.status in R.MODIFIED_STATUSES
        else:
            raise ValueError("未知的导出模式 %r" % (mode,))
        if ok:
            out.append(it.new_key)
    return sorted(out)


def export_roots(leaf_keys, granularity="surface", defs=None, adjust=None):
    """第 2 步：把叶子扩展成导出单位（子树的根）。

    曲面级：就是叶子本身。零件级：叶子所属的零件组（用户标记 > 跨版本记忆 > 最近父组）。
    adjust 是逐项调整：{叶子 NodeKey: 级数}，正数表示在此基础上再向上扩展几级，负数表示收回。
    返回 {根 NodeKey: 来源说明}，已经去掉被别的根包含的项。
    """
    adjust = adjust or {}
    roots = {}
    for leaf in leaf_keys:
        leaf = tuple(leaf)
        root, source = leaf, "leaf"
        if granularity == "part":
            pk, source = part_of(leaf, defs)
            root = pk if pk is not None else leaf
        elif granularity != "surface":
            raise ValueError("未知的导出粒度 %r" % (granularity,))
        up = adjust.get(leaf, 0)
        depth = max(1, min(len(leaf), len(root) - up))          # 不能超过根，也不能比叶子更深
        if depth != len(root):
            root, source = leaf[:depth], "adjusted"
        roots.setdefault(root, source)
    keep = {}
    for r in sorted(roots, key=len):
        if not any(len(k) < len(r) and r[:len(k)] == k for k in keep):
            keep[r] = roots[r]
    return keep


@dataclass
class ExportPlan:
    """导出进程的输入。keep 是保留集合：导出单位的全部后代，加上它们的全部祖先组。"""
    roots: List[Tuple[int, ...]] = field(default_factory=list)
    keep: Dict[Tuple[int, ...], str] = field(default_factory=dict)        # NodeKey → 名称路径（导出时核对）
    leaves: List[Tuple[int, ...]] = field(default_factory=list)           # 保留的几何叶子（自检时数数量、对指纹）
    fingerprints: Dict[Tuple[int, ...], str] = field(default_factory=dict)
    tags: Dict[Tuple[int, ...], str] = field(default_factory=dict)        # 差异着色用：NodeKey → ADDED / MODIFIED
    attrs: Dict[Tuple[int, ...], list] = field(default_factory=dict)      # NodeKey → [图层, 材质]（自检时核对）
    options: Dict[str, object] = field(default_factory=dict)
    source: Dict[str, object] = field(default_factory=dict)               # 新文件的 SHA-256 等，导出前核对

    def to_json(self):
        ks = lambda k: ".".join(map(str, k))
        return json.dumps({
            "version": PLAN_VERSION, "source": self.source, "options": self.options,
            "roots": [ks(k) for k in sorted(self.roots)],
            "keep": [{"key": ks(k), "path": p} for k, p in sorted(self.keep.items())],
            "leaves": [{"key": ks(k), "fp_world": self.fingerprints.get(k), "tag": self.tags.get(k),
                        "attrs": self.attrs.get(k)} for k in sorted(self.leaves)],
        }, ensure_ascii=False, indent=1)

    @classmethod
    def from_json(cls, text):
        d = json.loads(text)
        if d.get("version") != PLAN_VERSION:
            raise ValueError("导出计划的格式版本不匹配")
        kt = lambda s: tuple(int(x) for x in s.split("."))
        p = cls(roots=[kt(k) for k in d["roots"]], keep={kt(r["key"]): r["path"] for r in d["keep"]},
                leaves=[kt(r["key"]) for r in d["leaves"]], options=d.get("options", {}), source=d.get("source", {}))
        p.fingerprints = {kt(r["key"]): r["fp_world"] for r in d["leaves"] if r.get("fp_world")}
        p.tags = {kt(r["key"]): r["tag"] for r in d["leaves"] if r.get("tag")}
        p.attrs = {kt(r["key"]): r["attrs"] for r in d["leaves"] if r.get("attrs")}
        return p


def build_plan(new_snapshot, result, export_cfg, defs=None, manual_keys=(), adjust=None):
    """由新文件的快照和差异结果生成导出计划。没有任何要导出的对象时，keep 为空。"""
    mode, gran = export_cfg.get("mode", MODE_ALL), export_cfg.get("granularity", "surface")
    by_key = new_snapshot.by_key()
    leaves = select_leaves(result, mode, export_cfg, manual_keys)
    unknown = [k for k in leaves if k not in by_key]
    if unknown:
        raise ValueError("差异结果和快照对不上：快照里没有节点 %s" % (unknown[:3],))
    roots = export_roots(leaves, gran, defs, adjust)
    plan = ExportPlan(roots=sorted(roots), source=dict(new_snapshot.meta))
    plan.options = {k: export_cfg.get(k) for k in ("mode", "granularity", "remove_empty_groups", "remove_empty_layers",
                                                   "tag_diff_color", "tag_diff_layers")}
    root_set = set(roots)
    items = result.by_new_key()
    for n in new_snapshot.nodes:          # 保留集合 = 导出单位及其全部后代 + 全部祖先组
        under = any(n.key[:d] in root_set for d in range(1, len(n.key) + 1))
        ancestor = any(len(r) > len(n.key) and r[:len(n.key)] == n.key for r in root_set)
        if not (under or ancestor):
            continue
        plan.keep[n.key] = n.path
        if under and n.kind not in ("group", "other"):
            plan.leaves.append(n.key)
            plan.attrs[n.key] = [n.layer, n.shader]
            if n.fp_world:
                plan.fingerprints[n.key] = n.fp_world
            it = items.get(n.key)
            if it is not None and it.status == R.ADDED:
                plan.tags[n.key] = "ADDED"
            elif it is not None and it.status in R.MODIFIED_STATUSES:
                plan.tags[n.key] = "MODIFIED"
    return plan


def build_deleted_plan(old_snapshot, result):
    """可选的 deleted.wire（第 8.3 节第 9 步）：在旧文件里只保留“删除”的对象。"""
    by_key = old_snapshot.by_key()
    leaves = sorted(it.old_key for it in result.items if it.status == R.DELETED and it.old_key in by_key)
    plan = ExportPlan(roots=list(leaves), source=dict(old_snapshot.meta), options={"mode": "deleted", "granularity": "surface"})
    wanted = set(leaves)
    ancestors = set(k[:d] for k in leaves for d in range(1, len(k)))
    for n in old_snapshot.nodes:
        if n.key in wanted:
            plan.keep[n.key] = n.path
            plan.leaves.append(n.key)
            plan.attrs[n.key] = [n.layer, n.shader]
            if n.fp_world:
                plan.fingerprints[n.key] = n.fp_world
        elif n.key in ancestors:
            plan.keep[n.key] = n.path
    return plan


_NUM = re.compile(r"#\d+")


def verify_export(plan, exported_snapshot, notes=None):
    """导出后的自检（第 8.3 节第 8 步）：重新打开导出文件提取快照，与计划核对。返回问题列表，空表示通过。

    导出后 NodeKey 会变（兄弟被删掉了），所以按名称路径加指纹来核对。名称里的 #数字 是 Alias 的自动编号，
    另存时可能变，所以核对时去掉它；编号变了的数量写进 notes（不算问题）。相机、灯光等“其它”节点不核对。
    """
    base = lambda path: _NUM.sub("", path)
    problems = []
    want, want_exact = {}, {}
    for k in plan.leaves:
        want.setdefault((base(plan.keep[k]), plan.fingerprints.get(k)), []).append(k)
        want_exact[plan.keep[k]] = want_exact.get(plan.keep[k], 0) + 1
    got, got_attrs, got_exact = {}, {}, {}
    for n in exported_snapshot.nodes:
        if n.kind not in ("group", "other"):
            sig = (base(n.path), n.fp_world)
            got.setdefault(sig, []).append(n.key)
            got_attrs.setdefault(sig, []).append([n.layer, n.shader])
            got_exact[n.path] = got_exact.get(n.path, 0) + 1
    n_want, n_got = len(plan.leaves), sum(len(v) for v in got.values())
    if n_want != n_got:
        problems.append("保留的叶子数量不一致：计划 %d 个，导出文件里 %d 个" % (n_want, n_got))
    got_paths = set(g[0] for g in got)
    want_paths = set(w[0] for w in want)
    for sig, keys in sorted(want.items(), key=lambda kv: kv[0][0]):
        if len(got.get(sig, ())) < len(keys):
            why = "几何指纹变了（导出过程改动了几何）" if sig[0] in got_paths else "导出文件里没有这个对象"
            problems.append("%s: %s" % (plan.keep[keys[0]], why))
        elif len(got[sig]) == len(keys):
            a = sorted(map(repr, (plan.attrs.get(k) for k in keys)))
            if a != sorted(map(repr, got_attrs[sig])):
                problems.append("%s: 图层或材质与原文件不一致" % plan.keep[keys[0]])
    for sig in sorted(got, key=lambda s_: s_[0]):
        if sig not in want and sig[0] not in want_paths:
            problems.append("%s: 导出文件里多出了计划之外的对象" % sig[0])
    if notes is not None:
        renamed = sum(max(0, c - got_exact.get(p_, 0)) for p_, c in want_exact.items())
        if renamed:
            notes.append("有 %d 个对象的名称自动编号在另存后变了（几何没变）" % renamed)
    return problems
