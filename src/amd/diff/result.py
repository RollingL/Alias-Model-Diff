# -*- coding: utf-8 -*-
"""差异结果 DiffResult（开发方案第 4.5、7 节）：计算进程产出，界面、报告、导出计划都读它。存成 JSON。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

UNCHANGED, WITHIN_TOL, MOVED = "UNCHANGED", "WITHIN_TOL", "MOVED"
GEOMETRY_MODIFIED, TRIM_MODIFIED, ADDED, DELETED = "GEOMETRY_MODIFIED", "TRIM_MODIFIED", "ADDED", "DELETED"
STATUSES = (UNCHANGED, WITHIN_TOL, MOVED, GEOMETRY_MODIFIED, TRIM_MODIFIED, ADDED, DELETED)
STATUS_ZH = {UNCHANGED: "未变化", WITHIN_TOL: "容差内", MOVED: "位置修改", GEOMETRY_MODIFIED: "几何修改",
             TRIM_MODIFIED: "边界修改", ADDED: "新增", DELETED: "删除"}
MODIFIED_STATUSES = (MOVED, GEOMETRY_MODIFIED, TRIM_MODIFIED)

RENAMED, LAYER_CHANGED, SHADER_CHANGED = "RENAMED", "LAYER_CHANGED", "SHADER_CHANGED"
VISIBILITY_CHANGED, REPARENTED = "VISIBILITY_CHANGED", "REPARENTED"
NORMAL_FLIPPED, NEEDS_REVIEW = "NORMAL_FLIPPED", "NEEDS_REVIEW"
FLAGS = (RENAMED, LAYER_CHANGED, SHADER_CHANGED, VISIBILITY_CHANGED, REPARENTED, NORMAL_FLIPPED, NEEDS_REVIEW)
ATTR_FLAGS = (RENAMED, LAYER_CHANGED, SHADER_CHANGED, VISIBILITY_CHANGED, REPARENTED)      # “仅属性变化”
RESULT_VERSION = 1


def _key(s):
    return tuple(int(x) for x in s.split(".")) if s else None


def _kstr(k):
    return ".".join(str(i) for i in k) if k is not None else None


@dataclass
class DiffItem:
    """一个对象的比较结论。ADDED 没有 old_*，DELETED 没有 new_*。"""
    status: str
    kind: str
    old_key: Optional[Tuple[int, ...]] = None
    new_key: Optional[Tuple[int, ...]] = None
    old_path: Optional[str] = None
    new_path: Optional[str] = None
    flags: List[str] = field(default_factory=list)
    max_dev: Optional[float] = None            # 最大偏差（毫米）；proven=True 时是严格上界
    proven: bool = False                       # 结论是否由严格证明得出（指纹相同或控制点位移上界）
    reparameterized: bool = False
    confidence: Optional[float] = None         # 配对置信度 0..1
    metrics: Dict[str, float] = field(default_factory=dict)
    note: str = ""

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError("未知状态 %r" % (self.status,))
        bad = [f for f in self.flags if f not in FLAGS]
        if bad:
            raise ValueError("未知标记 %r" % (bad,))
        if (self.status == ADDED) != (self.old_key is None) or (self.status == DELETED) != (self.new_key is None):
            raise ValueError("只有 ADDED 可以没有旧节点，只有 DELETED 可以没有新节点")
        self.flags = sorted(set(self.flags), key=FLAGS.index)

    @property
    def attr_only(self):
        """几何没变（未变化或容差内），只有名称、图层、材质等属性变了。"""
        return self.status in (UNCHANGED, WITHIN_TOL) and any(f in ATTR_FLAGS for f in self.flags)

    def sort_key(self):
        return (0, self.new_key) if self.new_key is not None else (1, self.old_key)

    def to_dict(self):
        d = asdict(self)
        d["old_key"], d["new_key"] = _kstr(self.old_key), _kstr(self.new_key)
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        d["old_key"], d["new_key"] = _key(d.get("old_key")), _key(d.get("new_key"))
        return cls(**d)


def exported_by_default(item, export_cfg):
    """“全部差异”模式下这个对象要不要导出（开发方案第 7、8.1 节）。export_cfg 是配置里的 export 一节。"""
    if item.status == DELETED:
        return False                       # 删除的对象写入清单；deleted.wire 是另一个可选流程
    if item.status == ADDED or item.status in MODIFIED_STATUSES:
        return True
    if NORMAL_FLIPPED in item.flags and export_cfg.get("export_normal_flipped", True):
        return True
    if NEEDS_REVIEW in item.flags and export_cfg.get("export_needs_review", True):
        return True
    return bool(item.attr_only and export_cfg.get("export_attr_only_changes", False))


@dataclass
class DiffResult:
    items: List[DiffItem] = field(default_factory=list)
    meta: Dict[str, object] = field(default_factory=dict)      # 两个文件的信息、配置哈希、容差、耗时等

    def sort(self):
        """固定顺序：先按新文件里的 NodeKey，再是删除项。相同输入得到完全相同的输出。"""
        self.items.sort(key=DiffItem.sort_key)
        return self

    def counts(self):
        out = {s: 0 for s in STATUSES}
        for it in self.items:
            out[it.status] += 1
        out["NEEDS_REVIEW"] = sum(1 for it in self.items if NEEDS_REVIEW in it.flags)
        out["ATTR_ONLY"] = sum(1 for it in self.items if it.attr_only)
        return out

    def by_new_key(self):
        return {it.new_key: it for it in self.items if it.new_key is not None}

    def pairs(self):
        """已配对对象的 旧 NodeKey → 新 NodeKey。"""
        return {it.old_key: it.new_key for it in self.items if it.old_key is not None and it.new_key is not None}

    def to_json(self):
        self.sort()
        return json.dumps({"version": RESULT_VERSION, "meta": self.meta, "counts": self.counts(),
                           "items": [it.to_dict() for it in self.items]}, ensure_ascii=False, sort_keys=True, indent=1)

    @classmethod
    def from_json(cls, text):
        d = json.loads(text)
        if d.get("version") != RESULT_VERSION:
            raise ValueError("差异结果的格式版本不匹配，请重新计算")
        return cls([DiffItem.from_dict(x) for x in d["items"]], d.get("meta", {}))

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_json())

    @classmethod
    def load(cls, path):
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_json(f.read())
