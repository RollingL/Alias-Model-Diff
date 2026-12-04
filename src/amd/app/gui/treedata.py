# -*- coding: utf-8 -*-
"""界面里结果树的数据（开发方案第 10.9 节）。不依赖 Qt，可以单独测试。

新文件的结构树按“上级在前”的顺序摊平成几个等长的列表，节点用下标表示。这样 20 万个节点也只是几个
列表，筛选、勾选、统计都是一趟循环，不需要为每个节点建一个对象。
"""
from __future__ import annotations

from amd.diff import result as R
from amd.parts import parts as PT

OTHER = "OTHER"                      # 不参与比较的节点（曲线、网格、相机等）
CHANGED = (R.MOVED, R.GEOMETRY_MODIFIED, R.TRIM_MODIFIED, R.ADDED)
KIND_ZH = {"group": "组", "surface": "曲面", "shell": "壳", "face": "平面", "subdiv": "细分曲面", "curve": "曲线",
           "mesh": "网格", "other": "其它"}
FLAG_ZH = {R.RENAMED: "改名", R.LAYER_CHANGED: "图层变了", R.SHADER_CHANGED: "材质变了", R.VISIBILITY_CHANGED: "显示隐藏变了",
           R.REPARENTED: "换了上级组", R.NORMAL_FLIPPED: "法线翻转", R.NEEDS_REVIEW: "待复核"}
CARDS = (R.UNCHANGED, R.WITHIN_TOL, R.MOVED, R.GEOMETRY_MODIFIED, R.TRIM_MODIFIED, R.ADDED, R.DELETED,
         "NEEDS_REVIEW", "ATTR_ONLY")
CARD_ZH = dict(R.STATUS_ZH, NEEDS_REVIEW="待复核", ATTR_ONLY="仅属性变化")
DEFAULT_STATUSES = (R.WITHIN_TOL, R.MOVED, R.GEOMETRY_MODIFIED, R.TRIM_MODIFIED, R.ADDED)


class Filter(object):
    """结果树的筛选条件。statuses 为空集合表示什么都不显示。"""

    def __init__(self, statuses=DEFAULT_STATUSES, kinds=None, review_only=False, attr_only=False, flags=(), text=""):
        self.statuses = set(statuses)
        self.kinds = set(kinds) if kinds else None          # None = 不限
        self.review_only, self.attr_only = bool(review_only), bool(attr_only)
        self.flags = set(flags)                              # 必须带有其中至少一个标记；空 = 不限
        self.text = (text or "").strip().lower()

    def accepts(self, item, kind, name):
        if item is None:
            return False
        if item.status not in self.statuses:
            return False
        if self.kinds is not None and kind not in self.kinds:
            return False
        if self.review_only and R.NEEDS_REVIEW not in item.flags:
            return False
        if self.attr_only and not item.attr_only:
            return False
        if self.flags and not self.flags.intersection(item.flags):
            return False
        if self.text and self.text not in name.lower() and self.text not in (item.new_path or "").lower():
            return False
        return True


class _GroupShim(object):
    """给 PartDefs.mark 用的最小节点。"""
    kind = "group"

    def __init__(self, key, path):
        self.key, self.path = key, path


class TreeData(object):
    def __init__(self, outline, result):
        """outline: 逐个 (NodeKey, 名称路径, 种类[, 图层, 材质])，上级在前（store.iter_outline）。result: DiffResult。"""
        self.result = result
        items = result.by_new_key()
        self.key, self.name, self.kind, self.parent, self.children, self.item = [], [], [], [], [], []
        self.layer, self.shader = [], []
        index = {}
        self.roots = []
        for row in outline:
            key, names, kind = row[0], row[1], row[2]
            i = len(self.key)
            index[key] = i
            self.key.append(key)
            self.name.append(names[-1] if names else "")
            self.kind.append(kind)
            self.layer.append(row[3] if len(row) > 3 else None)
            self.shader.append(row[4] if len(row) > 4 else None)
            self.children.append([])
            self.item.append(items.get(key) if kind != "group" else None)
            p = index.get(key[:-1], -1) if len(key) > 1 else -1
            self.parent.append(p)
            (self.children[p] if p >= 0 else self.roots).append(i)
        self.index = index
        n = len(self.key)
        self.end = list(range(1, n + 1))            # 子树在列表里占 [i, end[i])
        self.leaves = [0] * n                       # 子树里参与比较的对象个数
        self.changed = [0] * n                      # 子树里有变化的对象个数（位置、几何、边界修改和新增）
        self.review = [0] * n
        for i in range(n - 1, -1, -1):
            it = self.item[i]
            if it is not None:
                self.leaves[i] += 1
                self.changed[i] += 1 if it.status in CHANGED else 0
                self.review[i] += 1 if R.NEEDS_REVIEW in it.flags else 0
            p = self.parent[i]
            if p >= 0:
                self.leaves[p] += self.leaves[i]
                self.changed[p] += self.changed[i]
                self.review[p] += self.review[i]
                if self.end[i] > self.end[p]:
                    self.end[p] = self.end[i]
        self.deleted = [it for it in result.items if it.status == R.DELETED]
        self.checked = bytearray(n)                 # 手动导出模式下勾选的对象
        self.nchecked = [0] * n
        self.adjust = {}                            # 对象下标 → 导出范围向上扩展几级（负数为收回）
        self.parts = PT.PartDefs()
        self.visible = bytearray(n)
        self.nvisible = 0
        self._vis_children = {}
        self.vrow = [0] * n
        self.apply_filter(Filter())

    # ---- 基本信息 ----
    def __len__(self):
        return len(self.key)

    def path(self, i):
        out = []
        while i >= 0:
            out.append(self.name[i])
            i = self.parent[i]
        return "/".join(reversed(out))

    def is_group(self, i):
        return self.kind[i] == "group"

    def counts(self):
        return self.result.counts()

    # ---- 筛选 ----
    def apply_filter(self, flt):
        """重新计算哪些节点要显示：对象符合条件就显示；组只要里面有要显示的对象就显示。返回显示的对象个数。"""
        self.filter = flt
        n = len(self.key)
        vis = bytearray(n)
        shown = 0
        item, kind, name, parent = self.item, self.kind, self.name, self.parent
        for i in range(n - 1, -1, -1):
            if not vis[i]:
                it = item[i]
                if it is None or not flt.accepts(it, kind[i], name[i]):
                    continue
                vis[i] = 1
            if item[i] is not None:
                shown += 1
            p = parent[i]
            if p >= 0:
                vis[p] = 1
        self.visible, self.nvisible = vis, shown
        self._vis_children = {}
        return shown

    def vis_children(self, i):
        """节点 i（-1 表示最上层）当前要显示的下级。"""
        got = self._vis_children.get(i)
        if got is None:
            vis = self.visible
            got = [c for c in (self.children[i] if i >= 0 else self.roots) if vis[c]]
            for r, c in enumerate(got):
                self.vrow[c] = r
            self._vis_children[i] = got
        return got

    def row_of(self, i):
        self.vis_children(self.parent[i])
        return self.vrow[i]

    # ---- 勾选（手动导出）----
    def check_state(self, i):
        """0 没勾、1 部分勾、2 全勾。组按它下面的对象来算。"""
        if self.item[i] is not None:
            return 2 if self.checked[i] else 0
        c = self.nchecked[i]
        return 0 if c == 0 else (2 if c == self.leaves[i] else 1)

    def set_checked(self, i, on, visible_only=True):
        """勾选或取消一个对象；对组操作时作用到它下面（当前显示的）全部对象。返回改变了的对象个数。"""
        delta_total = 0
        vis, item, chk, parent, nch = self.visible, self.item, self.checked, self.parent, self.nchecked
        val = 1 if on else 0
        for j in range(i, self.end[i]):
            if item[j] is None or chk[j] == val or (visible_only and not vis[j]):
                continue
            chk[j] = val
            d = 1 if on else -1
            delta_total += 1
            nch[j] += d
            p = parent[j]
            while p >= 0:
                nch[p] += d
                p = parent[p]
        return delta_total

    def clear_checked(self):
        self.checked = bytearray(len(self.key))
        self.nchecked = [0] * len(self.key)

    def check_defaults(self, export_cfg):
        """把“全部差异”模式默认会导出的对象勾上，作为手动选择的起点。"""
        self.clear_checked()
        for i, it in enumerate(self.item):
            if it is not None and R.exported_by_default(it, export_cfg):
                self.set_checked(i, True, visible_only=False)
        return self.nchecked_total()

    def nchecked_total(self):
        return sum(self.nchecked[r] for r in self.roots)

    def manual_keys(self):
        return [".".join(map(str, self.key[i])) for i in range(len(self.key)) if self.checked[i]]

    # ---- 零件和逐项调整 ----
    def is_part(self, i):
        return self.key[i] in self.parts.parts

    def mark_part(self, i, source=PT.SOURCE_USER):
        if not self.is_group(i):
            raise ValueError("只有组可以标记为零件")
        self.parts.mark(_GroupShim(self.key[i], self.path(i)), source)

    def unmark_part(self, i):
        self.parts.unmark(self.key[i])

    def part_of(self, i):
        """对象 i 所属的零件：(组的下标或 None, 来源)。"""
        key, source = PT.part_of(self.key[i], self.parts)
        return (self.index.get(key) if key is not None else None), source

    def adjust_level(self, i, delta):
        """把对象 i 的导出范围向上扩展（+1）或收回（-1）一级。返回调整后的级数。"""
        v = self.adjust.get(i, 0) + delta
        v = max(-len(self.key[i]), min(len(self.key[i]) - 1, v))
        if v:
            self.adjust[i] = v
        else:
            self.adjust.pop(i, None)
        return v

    def export_root(self, i, granularity="surface"):
        """对象 i 实际会带出哪个节点（考虑粒度、零件和逐项调整）。返回节点下标。"""
        key = self.key[i]
        root = key
        if granularity == "part":
            pk, _ = PT.part_of(key, self.parts)
            root = pk if pk is not None else key
        depth = max(1, min(len(key), len(root) - self.adjust.get(i, 0)))
        return self.index.get(key[:depth], i)

    def selection(self, export_over=None, parts_file=""):
        """交给 `amd export --selection` 的内容。"""
        ks = lambda i: ".".join(map(str, self.key[i]))
        return {"manual": self.manual_keys(), "adjust": {ks(i): v for i, v in sorted(self.adjust.items())},
                "parts_file": parts_file, "export": dict(export_over or {})}


def load(result, snapshot_path):
    from amd.model import store
    return TreeData(store.iter_outline(snapshot_path), result)


def synthetic(n_nodes=200000, fanout=40, seed=1):
    """造一棵指定规模的假结果树，用来测界面在 20 万个节点时是否流畅。不需要任何模型文件。"""
    import random
    rng = random.Random(seed)
    outline, items = [], []
    statuses = [R.UNCHANGED] * 90 + [R.WITHIN_TOL] * 2 + [R.MOVED] * 2 + [R.GEOMETRY_MODIFIED] * 3 + [R.TRIM_MODIFIED] + [R.ADDED] * 2
    count = [0]

    def group(key, names, depth):
        outline.append((key, names, "group", None, None))
        count[0] += 1
        k = 0
        while count[0] < n_nodes and k < fanout:
            ck, cn = key + (k,), names + ("%s_%d" % ("grp" if depth < 3 else "srf", count[0]),)
            if depth < 3 and rng.random() < 0.25:
                group(ck, cn, depth + 1)
            else:
                st = rng.choice(statuses)
                kind = rng.choice(("surface",) * 8 + ("shell", "subdiv"))
                outline.append((ck, cn, kind, "L%d" % (count[0] % 7), "mat%d" % (count[0] % 5)))
                count[0] += 1
                path = "/".join(cn)
                flags = [R.NEEDS_REVIEW] if rng.random() < 0.01 else []
                if st == R.ADDED:
                    items.append(R.DiffItem(st, kind, None, ck, None, path, flags))
                else:
                    dev = 0.0 if st == R.UNCHANGED else rng.random() * (0.01 if st == R.WITHIN_TOL else 5.0)
                    items.append(R.DiffItem(st, kind, ck, ck, path, path, flags, max_dev=dev, confidence=1.0,
                                            metrics={"base_rms": dev / 3, "normal_max": dev, "boundary_max": dev / 2}))
            k += 1

    top = 0
    while count[0] < n_nodes:
        group((top,), ("top_%d" % top,), 1)
        top += 1
    for d in range(max(1, n_nodes // 100)):
        items.append(R.DiffItem(R.DELETED, "surface", (9999, d), None, "old_only/srf_%d" % d, None))
    return TreeData(outline, R.DiffResult(items, {"dist_tol": 0.01}))
