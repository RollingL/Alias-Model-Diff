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
