# -*- coding: utf-8 -*-
"""探针里的纯 Python NURBS 和裁剪判断。"""
import math

import amd_probe as P

S = math.sqrt(0.5)
CIRC = [(1, 0, 1), (1, 1, S), (0, 1, 1), (-1, 1, S), (-1, 0, 1), (-1, -1, S), (0, -1, 1), (1, -1, S), (1, 0, 1)]
CIRC_K = [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4]


def test_rational_circle_curve():
    for i in range(41):
        x, y = P.curve_point2(2, CIRC_K, CIRC, 4.0 * i / 40)
        assert abs(math.hypot(x, y) - 1.0) < 1e-12
    pm = [(x * w, y * w, w) for x, y, w in CIRC]
    x, y = P.curve_point2(2, CIRC_K, pm, 0.37, premult=True)
    assert abs(math.hypot(x, y) - 1.0) < 1e-12


def test_fit_knots():
    assert P.fit_knots([0, 0, 1, 1], 6, "clamp") == [0, 0, 0, 1, 1, 1]
    assert P.fit_knots([0, 1, 2, 3], 6, "periodic") == [-1, 0, 1, 2, 3, 4]
    assert P.fit_knots([0, 1], 2, "clamp") == [0, 1]
    assert P.fit_knots([0, 1, 2], 4, "clamp") is None and P.fit_knots([0, 1, 2], 2, "clamp") is None


def _cyl_sd(short_knots, premult):
    grid = [[(20 * x * (w if premult else 1), 20 * y * (w if premult else 1), z, w) for (x, y, w) in CIRC] for z in (0.0, 80.0)]
    ku, kv = [0, 0, 1, 1], list(CIRC_K)
    if short_knots:
        ku, kv = ku[1:-1], kv[1:-1]
    return {"pu": 1, "pv": 2, "nu": 2, "nv": 9, "ku": ku, "kv": kv, "grid": grid}


def test_judge_convention_finds_the_right_one():
    for short in (False, True):
        for pm in (False, True):
            res = P.judge_convention(_cyl_sd(short, pm), lambda p: math.hypot(p[0], p[1]))
            best = res[0]
            assert best["spread"] < 1e-12 and abs(best["mean"] - 20) < 1e-9
            assert best["cand"]["pm"] == pm and best["cand"]["cu"] == "asis"
            assert res[1]["spread"] > 1e-3          # 次优的明显更差，判定没有歧义


def test_even_odd_and_distance():
    sq = [(0, 0, 1, 0), (1, 0, 1, 1), (1, 1, 0, 1), (0, 1, 0, 0)]
    hole = [(.4, .4, .6, .4), (.6, .4, .6, .6), (.6, .6, .4, .6), (.4, .6, .4, .4)]
    assert P.even_odd_inside(.2, .2, sq + hole) and not P.even_odd_inside(.5, .5, sq + hole)
    assert not P.even_odd_inside(1.5, .5, sq)
    assert abs(P.seg_min_dist(.5, .25, sq) - .25) < 1e-12


def test_trim_segments_from_short_knots():
    curve = {"p": 2, "cps": [(.5 + .3 * x, .5 + .3 * y, w) for x, y, w in CIRC], "knots": CIRC_K[1:-1]}
    segs = P.trim_segments([curve])
    assert P.even_odd_inside(.5, .5, segs) and not P.even_odd_inside(.9, .9, segs)
    assert all(abs(math.hypot(a - .5, b - .5) - .3) < 1e-9 for a, b, _, _ in segs)


def test_transform_helpers():
    M = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [10, 20, 30, 1]]
    assert P.xform_row((1, 2, 3), M) == (11, 22, 33)
    assert P.xform_col((1, 2, 3), M) == (1, 2, 3)


def test_parse_doc_sigs():
    doc = "store(*args, **kwargs)\nOverloaded function.\n\n1. store(file_name: str, dag_node: alias_api_om.AlDagNode = None) -> int\n\n2. store(filename: str, active: bool, file_type: alias_api_om.AlFileType) -> int\n"
    assert P.parse_doc_sigs(doc, "store") == [("file_name", "dag_node"), ("filename", "active", "file_type")]
    assert P.parse_doc_sigs("u_degree(self: alias_api_om.AlSurface) -> int", "u_degree") == [()]
    assert P.parse_doc_sigs(None, "x") == []
