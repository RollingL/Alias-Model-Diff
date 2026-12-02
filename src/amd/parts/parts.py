# -*- coding: utf-8 -*-
"""零件（开发方案第 8.2 节）。结构树里没有固定的零件位置和命名规则，所以采用
“用户标记 + 跨版本记忆 + 默认推断（最近父组）”。

PartDefs 存成 parts.json：记录用户标记过的组（NodeKey 和名称路径）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

PARTS_VERSION = 1
SOURCE_USER, SOURCE_MEMORY, SOURCE_DEFAULT = "user", "memory", "default"
SOURCE_ZH = {SOURCE_USER: "用户标记", SOURCE_MEMORY: "跨版本记忆", SOURCE_DEFAULT: "默认推断"}


@dataclass
class PartDefs:
    """用户标记的零件组：NodeKey → 名称路径。"""
    parts: Dict[Tuple[int, ...], str] = field(default_factory=dict)
    source: Dict[Tuple[int, ...], str] = field(default_factory=dict)      # user / memory

    def mark(self, node, source=SOURCE_USER):
        if node.kind != "group":
            raise ValueError("只有组可以标记为零件")
        self.parts[node.key] = node.path
        self.source[node.key] = source

    def unmark(self, key):
        self.parts.pop(tuple(key), None)
        self.source.pop(tuple(key), None)

    def to_json(self):
        rows = [{"key": ".".join(map(str, k)), "path": p, "source": self.source.get(k, SOURCE_USER)}
                for k, p in sorted(self.parts.items())]
        return json.dumps({"version": PARTS_VERSION, "parts": rows}, ensure_ascii=False, indent=1)

    @classmethod
    def from_json(cls, text):
        d = json.loads(text)
        if d.get("version") != PARTS_VERSION:
            raise ValueError("parts.json 的格式版本不匹配")
        out = cls()
        for r in d["parts"]:
            k = tuple(int(x) for x in r["key"].split("."))
            out.parts[k], out.source[k] = r["path"], r.get("source", SOURCE_USER)
        return out


def _is_under(key, group_key):
    return len(key) > len(group_key) and key[:len(group_key)] == group_key


def part_of(leaf_key, defs=None):
    """叶子所属的零件组和来源。有标记时取**最近的**被标记祖先；否则取最近父组（默认推断）。
    顶层叶子没有父组，返回 (None, default)：它自己就是导出单位。"""
    leaf_key = tuple(leaf_key)
    if defs is not None:
        marked = [k for k in defs.parts if _is_under(leaf_key, k)]
        if marked:
            k = max(marked, key=len)
            return k, defs.source.get(k, SOURCE_USER)
    return (leaf_key[:-1] if len(leaf_key) > 1 else None), SOURCE_DEFAULT


@dataclass
class Migration:
    old_key: Tuple[int, ...]
    old_path: str
    new_key: Tuple[int, ...] = None
    new_path: str = None
    coverage: float = 0.0          # 旧零件里已配对的叶子，有多大比例落在选中的新组里
    certain: bool = False
    reason: str = ""


def migrate(defs_old, pairs, old_snapshot, new_snapshot, min_coverage=0.5, sure_coverage=0.8):
    """跨版本记忆：把旧版本里标记过的零件组映射到新版本。

    pairs 是叶子配对结果（旧 NodeKey → 新 NodeKey）。对每个旧零件，在新版本里找
    “包含它大部分已配对叶子”的最深的组，不依赖组的位置和名称。
    返回 (新的 PartDefs, [Migration])；certain=False 的要在界面上请用户确认。
    """
    new_groups = {n.key: n for n in new_snapshot.nodes if n.kind == "group"}
    old_leaves = [n.key for n in old_snapshot.nodes if n.kind != "group"]
    out, report = PartDefs(), []
    for gkey, gpath in sorted(defs_old.parts.items()):
        m = Migration(gkey, gpath)
        mine = [k for k in old_leaves if _is_under(k, gkey)]
        landed = [pairs[k] for k in mine if pairs.get(k) is not None]
        if not landed:
            m.reason = "零件里的对象在新版本中都找不到配对（可能整个零件被删除）"
            report.append(m)
            continue
        tally = {}
        for nk in landed:
            for depth in range(1, len(nk)):
                if nk[:depth] in new_groups:
                    tally[nk[:depth]] = tally.get(nk[:depth], 0) + 1
        good = [k for k, c in tally.items() if c >= min_coverage * len(landed)]
        if not good:
            m.reason = "零件里的对象分散到了多个组里，没有哪个组包含其中的大部分"
            report.append(m)
            continue
        best = max(good, key=lambda k: (len(k), tally[k]))          # 最深的那个
        m.new_key, m.new_path = best, new_groups[best].path
        m.coverage = tally[best] / float(len(landed))
        foreign = sum(1 for n in new_snapshot.nodes if n.kind != "group" and _is_under(n.key, best)) - tally[best]
        m.certain = m.coverage >= sure_coverage and len(landed) >= 0.5 * len(mine)
        m.reason = "覆盖 %d/%d 个已配对对象；该组里另有 %d 个其它对象" % (tally[best], len(landed), max(0, foreign))
        if m.certain:
            out.mark(new_groups[best], SOURCE_MEMORY)
        report.append(m)
    return out, report
