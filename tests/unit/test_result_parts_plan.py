# -*- coding: utf-8 -*-
"""差异结果、零件、导出计划。"""
import copy

import pytest

import synth_snapshot as G
from amd import config as C
from amd.diff import classify, result as R
from amd.export import plan as P
from amd.parts import parts as PT


def diff_by_path(old, new, exp):
    """用标准答案当“配对”，生成一份 DiffResult（需要采样的直接填标准答案的状态）。"""
    o, n = {x.path: x for x in old.nodes if x.kind != "group"}, {x.path: x for x in new.nodes if x.kind != "group"}
    rows_old = {r["old"]: r for r in exp["rows"] if r["old"]}
    used, items = set(), []
    for p, a in o.items():
        r = rows_old.get(p)
        target = (r["new"] if r else p)
        if target is None:
            items.append(classify.deleted(a))
            continue
        b = n[target]
        used.add(target)
        it = classify.classify_fast(a, b, G.TOL_MM)
        if it is None:
            it = R.DiffItem(r["status"], b.kind, a.key, b.key, a.path, b.path, [f for f in r["flags"] if f in R.FLAGS])
        items.append(it)
    items += [classify.added(b) for p, b in n.items() if p not in used]
    return R.DiffResult(items, {"scenario": exp["scenario"]}).sort()


def test_result_json_roundtrip_and_counts(tmp_path):
    old, new, exp = G.build("S05")
    res = diff_by_path(old, new, exp)
    c = res.counts()
    assert c["WITHIN_TOL"] == 1 and c["GEOMETRY_MODIFIED"] == 2 and c["UNCHANGED"] == len(res.items) - 3
    p = str(tmp_path / "diff.json")
    res.save(p)
    back = R.DiffResult.load(p)
    assert back.items == res.items and back.meta == res.meta
    assert back.to_json() == res.to_json()          # 输出稳定
    assert [it.sort_key() for it in res.items] == sorted(it.sort_key() for it in res.items)
    with pytest.raises(ValueError):
        R.DiffResult.from_json('{"version": 99, "items": []}')


def test_item_rules():
    with pytest.raises(ValueError):
        R.DiffItem("CHANGED", "surface", (0,), (0,))
    with pytest.raises(ValueError):
        R.DiffItem(R.ADDED, "surface", (0,), (0,))
    with pytest.raises(ValueError):
        R.DiffItem(R.UNCHANGED, "surface", (0,), None)
    with pytest.raises(ValueError):
        R.DiffItem(R.UNCHANGED, "surface", (0,), (0,), flags=["BOGUS"])
    it = R.DiffItem(R.UNCHANGED, "surface", (0,), (0,), flags=[R.SHADER_CHANGED, R.RENAMED, R.RENAMED])
    assert it.flags == [R.RENAMED, R.SHADER_CHANGED] and it.attr_only
    assert set(R.STATUS_ZH) == set(R.STATUSES)


def test_default_export_rules():
    ex = C.load()["export"]
    mk = lambda st, flags=(): R.DiffItem(st, "surface", None if st == R.ADDED else (0,), None if st == R.DELETED else (0,), flags=list(flags))
    assert all(R.exported_by_default(mk(s), ex) for s in (R.ADDED, R.MOVED, R.GEOMETRY_MODIFIED, R.TRIM_MODIFIED))
    assert not any(R.exported_by_default(mk(s), ex) for s in (R.UNCHANGED, R.WITHIN_TOL, R.DELETED))
    assert not R.exported_by_default(mk(R.UNCHANGED, [R.RENAMED]), ex)                   # 仅属性变化：默认不导出
    assert R.exported_by_default(mk(R.UNCHANGED, [R.RENAMED]), dict(ex, export_attr_only_changes=True))
    assert R.exported_by_default(mk(R.WITHIN_TOL, [R.NORMAL_FLIPPED]), ex)               # 法线反向：默认导出
    assert R.exported_by_default(mk(R.UNCHANGED, [R.NEEDS_REVIEW]), ex)                  # 待复核：默认导出
    assert not R.exported_by_default(mk(R.WITHIN_TOL, [R.NORMAL_FLIPPED]), dict(ex, export_normal_flipped=False))


def _setup(sid="S05"):
    old, new, exp = G.build(sid)
    return old, new, exp, diff_by_path(old, new, exp)


def test_plan_surface_level():
    old, new, exp, res = _setup("S05")
    ex = C.load()["export"]
    plan = P.build_plan(new, res, ex)
    by = new.by_key()
    assert sorted(by[k].path for k in plan.leaves) == ["part_A/part_A_srf_1", "part_A/part_A_srf_3"]
    assert sorted(plan.keep.values()) == ["part_A", "part_A/part_A_srf_1", "part_A/part_A_srf_3"]          # 叶子 + 祖先组
    assert set(plan.tags.values()) == {"MODIFIED"} and all(plan.fingerprints[k] == by[k].fp_world for k in plan.leaves)
    back = P.ExportPlan.from_json(plan.to_json())
    assert back == plan
    assert P.build_plan(new, res, dict(ex, mode="added")).keep == {}


def test_plan_modes():
    old, new, exp, res = _setup("S09")
    ex = C.load()["export"]
    by = new.by_key()
    assert [by[k].path for k in P.build_plan(new, res, dict(ex, mode="added")).leaves] == ["part_D/brand_new_srf"]
    assert P.build_plan(new, res, dict(ex, mode="modified")).leaves == []
    pick = [n.key for n in new.leaves() if n.name in ("part_B_srf_0", "shell_1")]
    plan = P.build_plan(new, res, dict(ex, mode="manual"), manual_keys=pick)
    assert sorted(plan.leaves) == sorted(pick)
    with pytest.raises(ValueError):
        P.build_plan(new, res, dict(ex, mode="manual"), manual_keys=[(99, 99)])
    old, new, exp, res = _setup("S11")
    assert P.build_plan(new, res, ex).leaves == []
    assert len(P.build_plan(new, res, dict(ex, export_attr_only_changes=True)).leaves) == 2


def test_plan_part_level_default_user_mark_and_adjust():
    old, new, exp, res = _setup("S05")
    ex = dict(C.load()["export"], granularity="part")
    by = new.by_key()
    plan = P.build_plan(new, res, ex)                       # 默认推断：最近父组 part_A，整个零件都保留
    assert [by[k].path for k in plan.roots] == ["part_A"] and len(plan.leaves) == 5
    # 用户把 misc 标记为零件后，壳的修改会带出整个 misc
    old, new, exp, res = _setup("S15")
    defs = PT.PartDefs()
    misc = [n for n in new.nodes if n.path == "misc"][0]
    defs.mark(misc)
    plan = P.build_plan(new, res, ex, defs)
    assert plan.roots == [misc.key] and sorted(new.by_key()[k].name for k in plan.leaves) == ["curve_1", "shell_1", "subd_1"]
    assert PT.part_of(plan.leaves[0], defs) == (misc.key, "user") and PT.part_of((3, 1)) == ((3,), "default")
    assert PT.part_of((5,)) == (None, "default")
    with pytest.raises(ValueError):
        defs.mark(new.leaves()[0])
    # 逐项调整：曲面级时向上扩展一级 = 带上父组；零件级时收回一级 = 只留叶子
    old, new, exp, res = _setup("S09")
    leaf = [n.key for n in new.leaves() if n.name == "brand_new_srf"][0]
    surf = dict(ex, granularity="surface")
    assert P.build_plan(new, res, surf, adjust={leaf: 1}).roots == [leaf[:1]]
    assert P.build_plan(new, res, ex, adjust={leaf: -1}).roots == [leaf]
    assert P.build_plan(new, res, surf, adjust={leaf: 99}).roots == [leaf[:1]]          # 最多扩展到顶层
    assert P.export_roots([(0, 1, 2), (0, 1)], "surface") == {(0, 1): "leaf"}            # 被包含的根会合并


def test_parts_json_and_migration_follows_leaves_not_names():
    old, new, exp, res = _setup("S17")                      # part_B 改名为 door_inner 并移到 misc 下
    defs = PT.PartDefs()
    defs.mark([n for n in old.nodes if n.path == "part_B"][0])
    assert PT.PartDefs.from_json(defs.to_json()).parts == defs.parts
    new_defs, report = PT.migrate(defs, res.pairs(), old, new)
    m = report[0]
    assert m.new_path == "misc/door_inner" and m.certain and m.coverage == 1.0
    assert list(new_defs.parts.values()) == ["misc/door_inner"] and list(new_defs.source.values()) == ["memory"]
    # 零件里的对象分散到两个组：不确定，要用户确认，不自动标记
    pairs = dict(res.pairs())
    moved = [k for k in pairs if k[:1] == (1,)]
    other = [n.key for n in new.leaves() if n.path.startswith("part_C/")]
    for k, t in zip(moved[:3], other[:3]):
        pairs[k] = t
    new_defs, report = PT.migrate(defs, pairs, old, new)
    assert not report[0].certain and new_defs.parts == {}
    # 整个零件被删除
    new_defs, report = PT.migrate(defs, {}, old, new)
    assert report[0].new_key is None and "找不到配对" in report[0].reason


def test_export_self_check():
    old, new, exp, res = _setup("S05")
    plan = P.build_plan(new, res, C.load()["export"])
    good = copy.deepcopy(new)
    good.nodes = [n for n in good.nodes if n.key in plan.keep]          # 模拟剪枝后的文件（NodeKey 会变，这里不关心）
    assert P.verify_export(plan, good) == []
    bad = copy.deepcopy(good)
    bad.nodes[-1].fp_world = "0" * 40
    assert any("几何指纹变了" in p for p in P.verify_export(plan, bad))
    bad = copy.deepcopy(good)
    bad.nodes.pop()
    assert any("数量不一致" in p for p in P.verify_export(plan, bad)) and any("没有这个对象" in p for p in P.verify_export(plan, bad))
    bad = copy.deepcopy(good)
    bad.nodes[-1].shader = "other"
    assert any("图层或材质" in p for p in P.verify_export(plan, bad))
    assert any("计划之外" in p for p in P.verify_export(plan, new))
