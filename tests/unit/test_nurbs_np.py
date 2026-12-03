# -*- coding: utf-8 -*-
"""numpy 版 NURBS 求值、求导、投影：和纯标准库的参考实现、以及解析形状对照。"""
import math
import random

import numpy as np
import pytest

import synth_snapshot as syn
from amd.geom import nurbs, nurbs_ref
from amd.model.snapshot import IDENTITY, SurfaceData, transform_point, translation


def rational_patch(rng):
    s = syn.rand_surface(rng, 6, 5, 3, 2)
    for i in range(3, len(s.cvs), 4):
        s.cvs[i] = 0.5 + rng.random()
    return s


def quarter_cylinder(r=20.0, h=50.0):
    w = math.sqrt(0.5)
    cv = []
    for (x, y, wt) in ((r, 0, 1), (r, r, w), (0, r, 1)):
        for z in (0.0, h):
            cv += [x, y, z, wt]
    return SurfaceData(2, 1, 3, 2, [0, 0, 0, 1, 1, 1], [0, 0, 1, 1], cv)


@pytest.mark.parametrize("seed", range(4))
def test_point_matches_reference(seed):
    rng = random.Random(seed)
    s = rational_patch(rng) if seed % 2 else syn.rand_surface(rng, 7, 6, 3, 3)
    m = translation(5, -3, 2)
    S = nurbs.Surface(s, m)
    (u0, u1), (v0, v1) = nurbs_ref.domain(s.u_knots, s.u_degree), nurbs_ref.domain(s.v_knots, s.v_degree)
    us = [u0 + (u1 - u0) * rng.random() for _ in range(50)] + [u0, u1, u0, u1]
    vs = [v0 + (v1 - v0) * rng.random() for _ in range(50)] + [v0, v0, v1, v1]
    got = S.point(np.array(us), np.array(vs))
    for g, u, v in zip(got, us, vs):
        ref = transform_point(nurbs_ref.surface_point(s, u, v), m)
        assert math.dist(g, ref) < 1e-10


def test_derivatives_match_finite_differences():
    rng = random.Random(7)
    s = rational_patch(rng)
    S = nurbs.Surface(s)
    u = np.array([S.u0 + (S.u1 - S.u0) * rng.uniform(0.05, 0.95) for _ in range(30)])
    v = np.array([S.v0 + (S.v1 - S.v0) * rng.uniform(0.05, 0.95) for _ in range(30)])
    P, Su, Sv = S.derivs(u, v)
    h = 1e-6
    fu = (S.point(u + h, v) - S.point(u - h, v)) / (2 * h)
    fv = (S.point(u, v + h) - S.point(u, v - h)) / (2 * h)
    assert np.abs(Su - fu).max() < 1e-5 * max(1.0, np.abs(Su).max())
    assert np.abs(Sv - fv).max() < 1e-5 * max(1.0, np.abs(Sv).max())
    assert np.abs(P - S.point(u, v)).max() == 0.0


def test_cylinder_is_exact_and_normals_are_radial():
    S = nurbs.Surface(quarter_cylinder())
    u, v = S.span_grid(8)
    P = S.point(u, v)
    assert np.abs(np.hypot(P[:, 0], P[:, 1]) - 20.0).max() < 1e-12
    n = S.normal(u, v)
    radial = P[:, :2] / 20.0
    assert np.abs(np.abs(np.einsum("mk,mk->m", n[:, :2], radial)) - 1.0).max() < 1e-12 and np.abs(n[:, 2]).max() < 1e-12


def test_projection_recovers_parameters_and_offsets():
    rng = random.Random(3)
    s = syn.rand_surface(rng, 8, 7, 3, 3)
    S = nurbs.Surface(s)
    u = np.array([S.u0 + (S.u1 - S.u0) * rng.uniform(0.1, 0.9) for _ in range(200)])
    v = np.array([S.v0 + (S.v1 - S.v0) * rng.uniform(0.1, 0.9) for _ in range(200)])
    P, n = S.point(u, v), S.normal(u, v)
    off = np.array([rng.uniform(-0.2, 0.2) for _ in range(200)])
    Q = P + n * off[:, None]
    du, dv = 0.03 * (S.u1 - S.u0), 0.03 * (S.v1 - S.v0)
    pu, pv, d, ok = S.project(Q, u + du, v - dv)
    assert ok.all()
    assert np.abs(d - np.abs(off)).max() < 1e-9
    assert np.abs(S.point(pu, pv) - P).max() < 1e-6


def test_projection_clamps_to_domain_edge():
    S = nurbs.Surface(quarter_cylinder())
    Q = np.array([[25.0, 0.0, -10.0]])                     # 在圆柱下端外面 10 mm、径向外 5 mm
    u, v, d, ok = S.project(Q, np.array([0.3]), np.array([0.5]))
    assert ok[0] and abs(v[0] - 0.0) < 1e-12 and abs(d[0] - math.hypot(5.0, 10.0)) < 1e-6


def test_span_grid_counts():
    s = syn.rand_surface(random.Random(1), 7, 5, 3, 3)
    S = nurbs.Surface(s, IDENTITY)
    u, v = S.span_grid(4)
    assert len(u) == len(v) == (7 - 3) * 4 * (5 - 3) * 4
    assert u.min() > S.u0 and u.max() < S.u1
