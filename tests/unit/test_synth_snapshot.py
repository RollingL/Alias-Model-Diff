# -*- coding: utf-8 -*-
"""合成快照生成器：每个场景都要自洽，标准答案要和快照里的指纹对得上。"""
import json
import math
import os
import random

import pytest

import synth_snapshot as G
from amd.model import store
from amd.model.snapshot import transform_point

IDS = sorted(G.SCENARIOS)


def test_covers_all_plan_scenarios():
    assert IDS == ["S%02d" % i for i in range(1, 24)]


@pytest.mark.parametrize("sid", IDS)
def test_scenario_is_consistent_with_fingerprints(sid):
    old, new, exp = G.build(sid, seed=1, scale=60)
    old.validate(); new.validate()
    o = {n.path: n for n in old.leaves()}
    n_ = {n.path: n for n in new.leaves()}
    assert len(o) == len(old.leaves()) and len(n_) == len(new.leaves()), "合成场景里的叶子路径不应重名"
    assert exp["old_leaves"] == len(o) and exp["new_leaves"] == len(n_)
    listed_old = {r["old"] for r in exp["rows"] if r["old"]}
    listed_new = {r["new"] for r in exp["rows"] if r["new"]}
    for r in exp["rows"]:
        a, b, st = o.get(r["old"]) if r["old"] else None, n_.get(r["new"]) if r["new"] else None, r["status"]
        assert r["old"] is None or a is not None, r
        assert r["new"] is None or b is not None, r
        if st == "ADDED":
            assert a is None and b is not None
        elif st == "DELETED":
            assert a is not None and b is None
        elif st == "UNCHANGED":
            assert a.fp_world == b.fp_world, r
        elif st == "MOVED":
            assert a.fp_local == b.fp_local and a.fp_world != b.fp_world, r
        elif st in ("WITHIN_TOL", "GEOMETRY_MODIFIED", "TRIM_MODIFIED"):
            assert a.fp_world != b.fp_world, r
        elif st == "UNCHANGED_OR_MOVED":
            assert a.fp_world in {x.fp_world for x in new.leaves()}, r
        else:
            raise AssertionError("未知状态 %s" % st)
    # 没列出来的叶子：同一路径、指纹完全相同
    for p, a in o.items():
        if p not in listed_old:
            assert p in n_ and n_[p].fp_world == a.fp_world, (sid, p)
            assert (n_[p].layer, n_[p].shader) == (a.layer, a.shader)
    assert set(n_) - listed_new == set(o) - listed_old
    if sid in ("S01", "S19", "S23"):
        assert exp["rows"] == []


def test_same_seed_same_result_and_different_seed_differs():
    a, b, c = G.build("S05", 1), G.build("S05", 1), G.build("S05", 2)
    assert a[0].nodes == b[0].nodes and a[1].nodes == b[1].nodes and a[2] == b[2]
    assert a[0].nodes != c[0].nodes


def _dev(a, b, n=7):
    worst = 0.0
    for i in range(n):
        for j in range(n):
            u = a.u_knots[0] + (a.u_knots[-1] - a.u_knots[0]) * i / (n - 1)
            v = a.v_knots[0] + (a.v_knots[-1] - a.v_knots[0]) * j / (n - 1)
            worst = max(worst, math.dist(G.eval_surface(a, u, v), G.eval_surface(b, u, v)))
    return worst


def test_s05_deviation_is_exactly_the_cv_displacement():
    old, new, exp = G.build("S05")
    o, n = {x.path: x for x in old.leaves()}, {x.path: x for x in new.leaves()}
    for r, d in zip(exp["rows"], (0.005, 0.02, 1.0)):
        dev = _dev(o[r["old"]].surfaces[0], n[r["new"]].surfaces[0])
        assert abs(dev - d) < 1e-12, (r, dev)
        assert (dev <= G.TOL_MM) == (r["status"] == "WITHIN_TOL")


def test_knot_insertion_and_reversal_keep_the_shape():
    rng = random.Random(5)
    s = G.add_circle_trim(G.rand_surface(rng, rational=True))
    t = G.insert_knot_u(s, 0.5)
    t.validate()
    assert t.nu == s.nu + 1 and len(t.u_knots) == len(s.u_knots) + 1 and _dev(s, t) < 1e-10
    r = G.reverse_u(s)
    r.validate()
    lo, hi = s.u_knots[0], s.u_knots[-1]
    for u, v in ((0.0, 0.0), (0.3, 0.7), (1.7, 1.0), (2.0, 0.2)):
        assert math.dist(G.eval_surface(s, u, v), G.eval_surface(r, lo + hi - u, v)) < 1e-10
    assert r.trim_curves[0].cps[0][0] == pytest.approx(lo + hi - s.trim_curves[0].cps[0][0])


def test_s04_moved_group_and_s03_reparent_keep_world_positions():
    old, new, exp = G.build("S03")
    a = [x for x in old.leaves() if x.name == "part_A_srf_1"][0]
    b = [x for x in new.leaves() if x.name == "part_A_srf_1"][0]
    assert a.path != b.path and a.global_matrix == pytest.approx(b.global_matrix) and a.fp_world == b.fp_world
    old, new, exp = G.build("S04")
    a = [x for x in old.leaves() if x.name == "part_C_srf_0"][0]
    b = [x for x in new.leaves() if x.name == "part_C_srf_0"][0]
    p = a.surfaces[0].points()[5]
    assert math.dist(transform_point(p, a.global_matrix), transform_point(p, b.global_matrix)) > 1.0
    assert a.bbox_world != b.bbox_world


def test_cli_writes_files(tmp_path):
    assert G.main(["--out", str(tmp_path), "--scenario", "s08"]) == 0
    d = tmp_path / "S08"
    exp = json.loads((d / "expected.json").read_text(encoding="utf-8"))
    assert exp["rows"][0]["status"] == "DELETED" and exp["title"] == "删除曲面"
    old, new = store.read_snapshot(str(d / "old.amdsnap")), store.read_snapshot(str(d / "new.amdsnap"))
    assert len(old.leaves()) == exp["old_leaves"] == len(new.leaves()) + 1
    assert old.meta["scenario"] == "S08" and new.meta["version"] == "new"
    assert G.main(["--out", str(tmp_path), "--scenario", "S99"]) == 2


def test_stress_scenario_scales():
    old, new, exp = G.build("S18", scale=400)
    assert exp["old_leaves"] >= 400 and exp["rows"] == []
