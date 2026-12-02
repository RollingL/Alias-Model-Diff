# -*- coding: utf-8 -*-
"""参考求值、控制点位移上界、不需要采样的判定步骤。用合成场景的标准答案来检验。"""
import copy
import math
import random

import pytest

import synth_snapshot as G
from amd.diff import classify, result as R
from amd.geom import bound, nurbs_ref
from amd.geom.fingerprint import compute_derived
from amd.model.snapshot import NodeRecord, translation

S = math.sqrt(0.5)


def test_reference_evaluator_matches_independent_one_and_analytic_sphere():
    rng = random.Random(11)
    s = G.rand_surface(rng, nu=6, nv=5, rational=True)
    us, vs = nurbs_ref.sample_grid(s, 3)
    assert len(us) == 3 * 3 and len(vs) == 3 * 2
    for u in us + [s.u_knots[0], s.u_knots[-1]]:
        for v in vs + [s.v_knots[0], s.v_knots[-1]]:
            assert math.dist(nurbs_ref.surface_point(s, u, v), G.eval_surface(s, u, v)) < 1e-11
    # 四分之一圆柱（有理二次 × 一次）：到轴的距离恒为半径，法线垂直于轴
    from amd.model.snapshot import SurfaceData
    cyl = SurfaceData(2, 1, 3, 2, [0, 0, 0, 1, 1, 1], [0, 0, 1, 1],
                      [20, 0, 0, 1, 20, 0, 50, 1, 20, 20, 0, S, 20, 20, 50, S, 0, 20, 0, 1, 0, 20, 50, 1])
    cyl.validate()
    for u in (0.0, 0.2, 0.5, 0.9, 1.0):
        p = nurbs_ref.surface_point(cyl, u, 0.3)
        assert abs(math.hypot(p[0], p[1]) - 20.0) < 1e-12 and abs(p[2] - 15.0) < 1e-12
        n = nurbs_ref.surface_normal(cyl, u, 0.3)
        assert abs(n[2]) < 1e-6 and abs(abs(n[0] * p[0] + n[1] * p[1]) - 20.0) < 1e-5
    t = G.add_circle_trim(G.rand_surface(rng)).trim_curves[0]
    for i in range(9):          # 参数区间是 U:[0,2]、V:[0,1]，所以这个“圆”在 UV 里是半轴 0.6 和 0.3 的椭圆
        c = nurbs_ref.curve_point_uv(t, 4.0 * i / 8)
        assert ((c[0] - 1.0) / 0.6) ** 2 + ((c[1] - 0.5) / 0.3) ** 2 == pytest.approx(1.0, abs=1e-12)


def _node(s, g=None, **kw):
    return compute_derived(NodeRecord((0,), ("a",), "surface", surfaces=[s], global_matrix=g or translation(0, 0, 0), **kw))


def test_cv_displacement_really_bounds_the_surface_deviation():
    rng = random.Random(7)
    for trial in range(20):
        a = G.rand_surface(rng, rational=(trial % 2 == 0))
        b = copy.deepcopy(a)
        for i in range(0, len(b.cvs), 4):
            for k in range(3):
                b.cvs[i + k] += rng.uniform(-0.3, 0.3)
        na, nb = _node(a), _node(b, translation(0.1, 0, 0))
        assert bound.same_structure(na, nb) and bound.same_trims(na, nb)
        d = bound.max_cv_displacement_world(na, nb)
        us, vs = nurbs_ref.sample_grid(a, 3)
        worst = max(math.dist(nurbs_ref.surface_point(a, u, v),
                              tuple(x + dx for x, dx in zip(nurbs_ref.surface_point(b, u, v), (0.1, 0, 0))))
                    for u in us for v in vs)
        assert worst <= d + 1e-12 and d > 0.1


def test_structure_checks():
    rng = random.Random(3)
    a = G.rand_surface(rng)
    assert not bound.same_structure(_node(a), _node(G.insert_knot_u(a, 0.5)))
    b = copy.deepcopy(a); b.cvs[4 * 5 + 3] = 1.5
    assert not bound.same_structure(_node(a), _node(b))
    c = G.add_circle_trim(copy.deepcopy(a))
    assert bound.same_structure(_node(a), _node(c)) and not bound.same_trims(_node(a), _node(c))
    d = copy.deepcopy(a); d.u_knots = [2 * k for k in d.u_knots]
    assert not bound.same_structure(_node(a), _node(d))          # 参数区间不同：上界的前提不成立，交给采样


def _pairs(old, new, exp):
    """测试用的“配对”：标准答案里写明的对应关系 + 其余按相同路径。"""
    o, n = {x.path: x for x in old.nodes}, {x.path: x for x in new.nodes}
    rows = {r["old"]: r for r in exp["rows"] if r["old"]}
    out = []
    for p, a in o.items():
        if a.kind == "group":
            continue
        r = rows.get(p)
        target = r["new"] if r else p
        out.append((a, n.get(target) if target else None, r))
    votes = {}
    for a, b, _ in out:
        if b is not None:
            votes.setdefault(a.parent_key, {}).setdefault(b.parent_key, 0)
            votes[a.parent_key][b.parent_key] += 1
    parent_map = {k: max(v, key=v.get) for k, v in votes.items()}
    return out, parent_map


@pytest.mark.parametrize("sid", ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S11", "S12", "S14", "S15",
                                 "S17", "S19", "S20", "S21", "S22", "S23"])
def test_fast_classification_agrees_with_expected_answers(sid):
    old, new, exp = G.build(sid)
    pairs, parent_map = _pairs(old, new, exp)
    need_sampling = 0
    for a, b, row in pairs:
        want = row["status"] if row else "UNCHANGED"
        want_flags = set(f for f in (row["flags"] if row else []) if f in R.FLAGS and f != R.NORMAL_FLIPPED)
        if b is None:
            assert want == "DELETED" and classify.deleted(a).status == R.DELETED
            continue
        item = classify.classify_fast(a, b, G.TOL_MM, parent_map)
        if item is None:
            need_sampling += 1
            assert want in ("GEOMETRY_MODIFIED", "TRIM_MODIFIED", "WITHIN_TOL") and row is not None, (a.path, want)
            fallback = classify.classify_pair(a, b, G.TOL_MM, parent_map)
            assert fallback.status == R.GEOMETRY_MODIFIED and R.NEEDS_REVIEW in fallback.flags          # 宁可多报
            continue
        assert item.status == want, (a.path, item.status, want, item.note)
        assert set(item.flags) == want_flags, (a.path, item.flags, want_flags)
        if item.status in (R.UNCHANGED, R.WITHIN_TOL) and a.has_geometry():
            assert item.proven and item.max_dev <= G.TOL_MM
    assert need_sampling == {"S05": 2, "S06": 1, "S07": 1, "S12": 1, "S14": 1, "S15": 1}.get(sid, 0)
    for b in new.leaves():
        if b.path in {r["new"] for r in exp["rows"] if r["status"] == "ADDED"}:
            assert classify.added(b).status == R.ADDED


def test_subdiv_notes_and_moved_distance():
    old, new, exp = G.build("S21")
    a = [x for x in old.nodes if x.name == "subd_1"][0]; b = [x for x in new.nodes if x.name == "subd_1"][0]
    assert classify.classify_fast(a, b, 0.01).note == "折痕变化"
    old, new, exp = G.build("S22")
    a = [x for x in old.nodes if x.name == "subd_1"][0]; b = [x for x in new.nodes if x.name == "subd_1"][0]
    assert "拓扑变化" in classify.classify_fast(a, b, 0.01).note
    old, new, exp = G.build("S20")
    a = [x for x in old.nodes if x.name == "subd_2"][0]; b = [x for x in new.nodes if x.name == "subd_2"][0]
    it = classify.classify_fast(a, b, 0.01)
    assert it.status == R.GEOMETRY_MODIFIED and it.max_dev == pytest.approx(1.0) and not it.proven
    s = G.rand_surface(random.Random(1))
    it = classify.classify_fast(_node(s), _node(s, translation(0, 0, 0.004)), 0.01)
    assert it.status == R.WITHIN_TOL and it.proven and it.max_dev == pytest.approx(0.004)
    it = classify.classify_fast(_node(s), _node(s, translation(3, 4, 0)), 0.01)
    assert it.status == R.MOVED and it.max_dev == pytest.approx(5.0)
    with pytest.raises(ValueError):
        classify.classify_fast(_node(s), a, 0.01)
