# -*- coding: utf-8 -*-
"""完整流程（配对 + 判定）在全部合成场景上的结论必须和标准答案一致（开发方案第 14.1 节，M3 验收）。"""
import pytest

import synth_snapshot as G
from amd import config
from amd.diff import result as R, run
from amd.model import store

CFG = config.from_dict()


def check(res, exp, old, new):
    rows_new = {r["new"]: r for r in exp["rows"] if r["new"]}
    rows_old = {r["old"]: r for r in exp["rows"] if r["old"] and not r["new"]}
    seen_new, seen_old = set(), set()
    for it in res.items:
        if it.new_path is not None:
            assert it.new_path not in seen_new
            seen_new.add(it.new_path)
        if it.old_path is not None:
            assert it.old_path not in seen_old
            seen_old.add(it.old_path)
        row = rows_new.get(it.new_path) if it.new_path else rows_old.get(it.old_path)
        want = row["status"] if row else "UNCHANGED"
        where = (it.old_path, it.new_path, it.status, it.flags, it.note)
        if want == "UNCHANGED_OR_MOVED":
            assert it.status in (R.UNCHANGED, R.MOVED) and R.NEEDS_REVIEW not in it.flags, where
            continue
        assert it.status == want, where
        if it.status in (R.ADDED, R.DELETED):
            continue
        assert it.old_path == (row["old"] if row else it.new_path), where
        want_flags = set(f for f in (row["flags"] if row else []) if f in R.FLAGS)
        assert set(it.flags) == want_flags, where
        assert it.reparameterized == ("reparameterized" in (row["flags"] if row else [])), where
    leaves_new = {n.path for n in new.leaves()}
    leaves_old = {n.path for n in old.leaves()}
    assert seen_new == leaves_new and seen_old == leaves_old          # 每个对象恰好出现一次


@pytest.mark.parametrize("sid", sorted(G.SCENARIOS))
def test_scenario(sid):
    old, new, exp = G.build(sid, scale=60)
    res = run.diff_nodes(old.nodes, new.nodes, CFG)
    check(res, exp, old, new)
    c = res.counts()
    assert sum(c[s] for s in R.STATUSES) == len(res.items)


def test_s05_reports_the_real_deviation():
    old, new, exp = G.build("S05")
    by = {it.new_path: it for it in run.diff_nodes(old.nodes, new.nodes, CFG).items}
    assert 0.0199 < by["part_A/part_A_srf_1"].max_dev <= 0.02 and 0.99 < by["part_A/part_A_srf_3"].max_dev <= 1.0
    assert by["part_A/part_A_srf_0"].proven and by["part_A/part_A_srf_0"].max_dev <= 0.005 + 1e-12


def test_same_input_gives_identical_json_and_files_roundtrip(tmp_path):
    old, new, exp = G.build("S12")
    a = run.diff_nodes(old.nodes, new.nodes, CFG)
    b = run.diff_nodes(old.nodes, new.nodes, CFG)
    for r in (a, b):
        r.meta.pop("seconds")
    assert a.to_json() == b.to_json()
    po, pn = str(tmp_path / "o.amdsnap"), str(tmp_path / "n.amdsnap")
    store.write_snapshot(po, old)
    store.write_snapshot(pn, new)
    c = run.diff_snapshots(po, pn, CFG)
    check(c, exp, old, new)
    assert c.meta["pair_levels"]["L1"] >= 100 and c.meta["sampled_pairs"] == 1


def test_pieces_of_a_divided_surface_are_paired_by_their_visible_part():
    # 一张面被切成左右两块：两块的控制点完全相同，只有露出来的部分不同；新版本里两块的边界各挪了一点，
    # 名字后面的自动编号也变了，而且在结构树里的顺序对调。必须左配左、右配右。
    import copy
    from amd.geom.fingerprint import compute_derived
    from amd.model.snapshot import NodeRecord
    from test_deviation import plane, with_mask

    def piece(key, name, lo, hi):
        s = with_mask(plane(), lambda a, b: lo < a < hi)
        return compute_derived(NodeRecord(key, ("grp", name), "surface", surfaces=[s]))
    grp_o, grp_n = NodeRecord((0,), ("grp",), "group"), NodeRecord((0,), ("grp",), "group")
    old = [grp_o, piece((0, 0), "srf_trimdivide#1", -1.0, 0.5), piece((0, 1), "srf_trimdivide#2", 0.5, 2.0)]
    new = [grp_n, piece((0, 0), "srf_trimdivide#7", 0.503, 2.0), piece((0, 1), "srf_trimdivide#8", -1.0, 0.503)]
    res = run.diff_nodes(old, new, CFG)
    pairs = {it.old_path: it for it in res.items}
    left, right = pairs["grp/srf_trimdivide#1"], pairs["grp/srf_trimdivide#2"]
    assert left.new_path == "grp/srf_trimdivide#8" and right.new_path == "grp/srf_trimdivide#7"
    for it in (left, right):
        assert it.status == R.TRIM_MODIFIED and 0.2 < it.max_dev < 0.45, (it.status, it.max_dev, it.note)   # 边界挪了 0.3 mm
        assert R.RENAMED not in it.flags                # 只有自动编号不同，不算改名


def _leaf(key, names, s, shift=(0.0, 0.0, 0.0)):
    from amd.geom.fingerprint import compute_derived
    from amd.model.snapshot import NodeRecord, translation
    m = translation(*shift)
    return compute_derived(NodeRecord(key, names, "surface", surfaces=[s], local_matrix=m, global_matrix=m))


def _grp(key, names):
    from amd.model.snapshot import NodeRecord
    return NodeRecord(key, names, "group")


def test_objects_moved_as_a_whole_are_paired_by_local_fingerprint():
    # 一整组被挪了 0.2 mm，组名和对象名后面的自动编号全变了，其中三件还是一模一样的复制件。
    # 以前只能“按形状”去猜，还会标“配对不确定”；现在局部指纹相同就直接配上，结论是“位置修改”。
    import copy
    import random
    rng = random.Random(5)
    uniq = [G.rand_surface(rng) for _ in range(3)]
    clone = G.rand_surface(rng, size=20.0)
    old, new = [_grp((0,), ("node#1",))], [_grp((0,), ("node#9",))]
    for i, s in enumerate(uniq):
        old.append(_leaf((0, i), ("node#1", "srf_%d#%d" % (i, i)), copy.deepcopy(s), (0.0, 0.0, 30.0 * i)))
        new.append(_leaf((0, i), ("node#9", "srf_%d#%d" % (i, i + 50)), copy.deepcopy(s), (0.2, 0.0, 30.0 * i)))
    for i in range(3):
        old.append(_leaf((0, 3 + i), ("node#1", "bolt#%d" % i), copy.deepcopy(clone), (200.0 + 25.0 * i, 0.0, 0.0)))
        new.append(_leaf((0, 5 - i), ("node#9", "bolt#%d" % (70 + i)), copy.deepcopy(clone), (200.2 + 25.0 * i, 0.0, 0.0)))
    new[1:] = sorted(new[1:], key=lambda n: n.key)
    res = run.diff_nodes(old, new, CFG)
    assert res.meta["pair_levels"] == {"LM": 6}
    for it in res.items:
        assert it.status == R.MOVED and abs(it.max_dev - 0.2) < 1e-6 and R.NEEDS_REVIEW not in it.flags, (it.status, it.note)
    bolts = {it.old_path: it.new_path for it in res.items if "bolt" in it.old_path}
    assert bolts == {"node#1/bolt#%d" % i: "node#9/bolt#%d" % (70 + i) for i in range(3)}      # 每个复制件配的是离它最近的那个


def test_shape_pair_with_a_huge_difference_becomes_deleted_plus_added():
    # 同一个位置上换了一张差别很大的面（一个角翘起 40 mm，面本身只有 100 mm 见方）：不应该报成“几何修改”
    import copy
    import random
    s = G.rand_surface(random.Random(6))
    t = copy.deepcopy(s)
    c = t.cv(0, 0)
    t.set_cv(0, 0, (c[0], c[1], c[2] + 40.0, c[3]))
    old = [_grp((0,), ("a",)), _leaf((0, 0), ("a", "surface#1"), s)]
    new = [_grp((0,), ("b",)), _leaf((0, 0), ("b", "surface#2"), t)]
    res = run.diff_nodes(old, new, CFG)
    assert sorted(it.status for it in res.items) == [R.ADDED, R.DELETED]
    assert res.meta["split_pairs"] == 1 and all("不当作同一个对象" in it.note for it in res.items)
    small = copy.deepcopy(s)
    small.set_cv(0, 0, (c[0], c[1], c[2] + 4.0, c[3]))                 # 只翘起 4 mm：还是同一张面，报“几何修改”
    res = run.diff_nodes(old, [new[0], _leaf((0, 0), ("b", "surface#2"), small)], CFG)
    assert [it.status for it in res.items] == [R.GEOMETRY_MODIFIED] and res.meta["split_pairs"] == 0


def test_ambiguous_shape_pair_is_not_flagged_when_geometry_confirms_it():
    # 两张叠在一起的相同的面，新版本里各改了一点点。谁配谁分不清，但偏差只有 0.05 mm 左右，
    # 几何本身已经说明配得没问题，不需要人工复核。
    import copy
    import random
    s = G.rand_surface(random.Random(7))

    def bumped(d):
        t = copy.deepcopy(s)
        c = t.cv(0, 0)
        t.set_cv(0, 0, (c[0], c[1], c[2] + d, c[3]))
        return t
    old = [_grp((0,), ("a",)), _leaf((0, 0), ("a", "surface#1"), bumped(0.0)), _leaf((0, 1), ("a", "surface#2"), bumped(0.001))]
    new = [_grp((0,), ("b",)), _leaf((0, 0), ("b", "surface#3"), bumped(0.05)), _leaf((0, 1), ("b", "surface#4"), bumped(0.06))]
    res = run.diff_nodes(old, new, CFG)
    assert res.meta["pair_levels"] == {"L3": 2}
    for it in res.items:
        assert it.status == R.GEOMETRY_MODIFIED and R.NEEDS_REVIEW not in it.flags and it.confidence < 0.1, (it.status, it.note)


def test_parallel_compare_gives_exactly_the_serial_result(tmp_path, monkeypatch):
    import copy
    import random
    from amd.model.snapshot import Snapshot
    rng = random.Random(11)
    old, new = [_grp((0,), ("g",))], [_grp((0,), ("g",))]
    for i in range(12):
        s = G.rand_surface(rng)
        t = copy.deepcopy(s)
        c = t.cv(1, 1)
        t.set_cv(1, 1, (c[0], c[1], c[2] + 0.1 * (i + 1), c[3]))
        old.append(_leaf((0, i), ("g", "s%d" % i), s, (120.0 * i, 0.0, 0.0)))
        new.append(_leaf((0, i), ("g", "s%d" % i), t, (120.0 * i, 0.0, 0.0)))
    po, pn = str(tmp_path / "o.amdsnap"), str(tmp_path / "n.amdsnap")
    store.write_snapshot(po, Snapshot(old, {}))
    store.write_snapshot(pn, Snapshot(new, {}))
    monkeypatch.setattr(run, "PARALLEL_MIN", 1)
    monkeypatch.setattr(run, "PARALLEL_CHUNK", 3)
    a = run.diff_snapshots(po, pn, CFG, workers=1)
    b = run.diff_snapshots(po, pn, CFG, workers=3)
    assert a.meta["sampled_pairs"] == b.meta["sampled_pairs"] == 12 and b.meta["workers"] == 3
    for r in (a, b):
        for k in ("seconds", "workers", "old", "new"):
            r.meta.pop(k, None)
    assert a.to_json() == b.to_json()
    assert all(it.status == R.GEOMETRY_MODIFIED and it.max_dev > 0.01 for it in a.items)


def test_diag_of_one_modified_object(tmp_path):
    import copy
    import random
    from amd.app import diag
    from amd.model.snapshot import Snapshot
    s = G.rand_surface(random.Random(3))
    t = copy.deepcopy(s)
    c = t.cv(2, 2)
    t.set_cv(2, 2, (c[0], c[1], c[2] + 0.5, c[3]))
    old = [_grp((0,), ("g",)), _leaf((0, 0), ("g", "door_outer"), s), _leaf((0, 1), ("g", "door_inner"), copy.deepcopy(s), (0, 0, 50))]
    new = [_grp((0,), ("g",)), _leaf((0, 0), ("g", "door_outer"), t), _leaf((0, 1), ("g", "door_inner"), copy.deepcopy(s), (0, 0, 50))]
    po, pn = str(tmp_path / "o.amdsnap"), str(tmp_path / "n.amdsnap")
    store.write_snapshot(po, Snapshot(old, {}))
    store.write_snapshot(pn, Snapshot(new, {}))
    res = run.diff_snapshots(po, pn, CFG, workers=1)
    lines = diag.node_report(res, "door_outer", CFG, po, pn)
    text = "\n".join(lines)
    assert len(lines) <= diag.MAX_LINES and "结论: 几何修改" in text and "偏差最大点" in text and "附近的控制点" in text, text
    assert "有 2 个对象符合" in diag.node_report(res, "door", CFG, po, pn)[0]
    assert "没有找到" in diag.node_report(res, "nothing", CFG, po, pn)[0]
