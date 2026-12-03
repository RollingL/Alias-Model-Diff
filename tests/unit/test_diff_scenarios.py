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
