# -*- coding: utf-8 -*-
"""界面结果树的数据（不需要 Qt）。"""
import time

from amd.app.gui import treedata as T
from amd.diff import result as R


def _small():
    outline = [((0,), ("A",), "group"), ((0, 0), ("A", "s0"), "surface"), ((0, 1), ("A", "B"), "group"),
               ((0, 1, 0), ("A", "B", "s1"), "surface"), ((0, 1, 1), ("A", "B", "s2"), "surface"),
               ((0, 1, 2), ("A", "B", "c1"), "curve"), ((1,), ("top",), "surface")]
    items = [R.DiffItem(R.UNCHANGED, "surface", (0, 0), (0, 0), "A/s0", "A/s0", max_dev=0.0),
             R.DiffItem(R.GEOMETRY_MODIFIED, "surface", (0, 1, 0), (0, 1, 0), "A/B/s1", "A/B/s1", [R.NEEDS_REVIEW], max_dev=0.5),
             R.DiffItem(R.ADDED, "surface", None, (0, 1, 1), None, "A/B/s2"),
             R.DiffItem(R.UNCHANGED, "surface", (1,), (1,), "top", "top", [R.RENAMED], max_dev=0.0),
             R.DiffItem(R.DELETED, "surface", (5,), None, "gone", None)]
    return T.TreeData(outline, R.DiffResult(items))


def test_structure_counts_and_paths():
    d = _small()
    assert d.roots == [0, 6] and d.children[0] == [1, 2] and d.children[2] == [3, 4, 5]
    assert d.path(4) == "A/B/s2" and d.end[0] == 6 and d.end[2] == 6
    assert d.leaves[0] == 3 and d.changed[0] == 2 and d.review[2] == 1 and d.leaves[2] == 2
    assert [it.old_path for it in d.deleted] == ["gone"]
    assert d.item[5] is None            # 曲线不参与比较


def test_default_filter_hides_unchanged_and_keeps_parent_groups():
    d = _small()
    assert d.nvisible == 2 and list(d.visible) == [1, 0, 1, 1, 1, 0, 0]
    assert d.vis_children(-1) == [0] and d.vis_children(0) == [2] and d.vis_children(2) == [3, 4]
    assert d.row_of(4) == 1 and d.row_of(2) == 0


def test_filters():
    d = _small()
    assert d.apply_filter(T.Filter(statuses=R.STATUSES)) == 4
    assert d.apply_filter(T.Filter(statuses=R.STATUSES, review_only=True)) == 1 and d.vis_children(2) == [3]
    assert d.apply_filter(T.Filter(statuses=R.STATUSES, attr_only=True)) == 1 and d.vis_children(-1) == [6]
    assert d.apply_filter(T.Filter(statuses=R.STATUSES, text="S2")) == 1
    assert d.apply_filter(T.Filter(statuses=R.STATUSES, flags=[R.RENAMED])) == 1
    assert d.apply_filter(T.Filter(statuses=R.STATUSES, kinds=["shell"])) == 0 and d.vis_children(-1) == []
    assert d.apply_filter(T.Filter(statuses=())) == 0


def test_checking_a_group_only_touches_visible_objects():
    d = _small()                         # 默认筛选下只显示 s1、s2
    assert d.set_checked(0, True) == 2
    assert d.check_state(0) == 1 and d.check_state(2) == 2 and d.check_state(1) == 0
    assert d.manual_keys() == ["0.1.0", "0.1.1"] and d.nchecked_total() == 2
    assert d.set_checked(3, False) == 1 and d.check_state(2) == 1
    d.apply_filter(T.Filter(statuses=R.STATUSES))
    d.set_checked(0, True)
    assert d.check_state(0) == 2 and d.nchecked_total() == 3
    assert d.check_defaults({}) == 2 and d.manual_keys() == ["0.1.0", "0.1.1"]
    assert d.check_defaults({"export_attr_only_changes": True}) == 3


def test_parts_and_adjust():
    d = _small()
    assert d.part_of(3) == (2, "default") and d.part_of(6) == (None, "default")
    d.mark_part(0)
    assert d.is_part(0) and d.part_of(3) == (0, "user") and d.parts.parts[(0,)] == "A"
    assert d.export_root(3, "surface") == 3 and d.export_root(3, "part") == 0
    d.unmark_part(0)
    assert d.export_root(3, "part") == 2
    assert d.adjust_level(3, +1) == 1 and d.export_root(3, "surface") == 2
    assert d.adjust_level(3, +1) == 2 and d.export_root(3, "surface") == 0
    assert d.adjust_level(3, +5) == 2            # 到顶了
    d.adjust_level(3, -2)
    assert d.adjust == {}
    d.adjust_level(4, 1)
    sel = d.selection({"mode": "manual"}, "p.json")
    assert sel["adjust"] == {"0.1.1": 1} and sel["export"] == {"mode": "manual"} and sel["parts_file"] == "p.json"
    try:
        d.mark_part(3)
        assert False
    except ValueError:
        pass


def test_200k_nodes_stay_fast():
    d = T.synthetic(200000)
    assert len(d) == 200000
    t = time.time()
    d.apply_filter(T.Filter(statuses=R.STATUSES))
    d.apply_filter(T.Filter(statuses=R.STATUSES, text="srf_1999"))
    d.check_defaults({})
    d.set_checked(d.roots[0], True)
    assert time.time() - t < 5.0            # 实际约 0.3 秒；留足余量给慢的构建机
