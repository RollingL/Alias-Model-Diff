# -*- coding: utf-8 -*-
"""偏差计算：和解析形状、暴力算法对照。"""
import copy
import math
import random

import numpy as np
import pytest
from scipy.spatial import cKDTree

import synth_snapshot as syn
from amd.alias_io import extract
from amd.geom import nurbs
from amd.geom.deviation import DevConfig, deviation_surfaces
from amd.model.snapshot import IDENTITY, SurfaceData, translation

CFG = DevConfig()


class _Shim(object):
    def __init__(self, fn):
        self.is_point_active = fn


def with_mask(s, fn, area=None):
    """fn(a, b) 用归一化参数（0..1）判断可见；用和提取程序相同的算法生成可见区域图。"""
    u0, u1, v0, v1 = s.u_knots[0], s.u_knots[-1], s.v_knots[0], s.v_knots[-1]
    s.trimmed = True
    s.trim_mask = extract.trim_mask(_Shim(lambda u, v: 1 if fn((u - u0) / (u1 - u0), (v - v0) / (v1 - v0)) else 0), u0, u1, v0, v1)
    s.trim_mask.mesh_area = area
    return s


def hole(cu, cv, r):
    return lambda a, b: (a - cu) ** 2 + (b - cv) ** 2 > r * r


def disc(cu, cv, r):
    return lambda a, b: (a - cu) ** 2 + (b - cv) ** 2 < r * r


def plane(size=100.0, n=4):
    cv = []
    for i in range(n):
        for j in range(n):
            cv += [size * i / (n - 1), size * j / (n - 1), 0.0, 1.0]
    return SurfaceData(3, 3, n, n, syn.clamped_knots(n, 3), syn.clamped_knots(n, 3), cv)


def quarter_cylinder(r=20.0, h=50.0):
    w = math.sqrt(0.5)
    cv = []
    for (x, y, wt) in ((r, 0, 1), (r, r, w), (0, r, 1)):
        for z in (0.0, h):
            cv += [x, y, z, wt]
    return SurfaceData(2, 1, 3, 2, [0, 0, 0, 1, 1, 1], [0, 0, 1, 1], cv)


def dev(a, b, ma=IDENTITY, mb=IDENTITY, cfg=CFG):
    return deviation_surfaces([a], ma, [b], mb, cfg)


def test_identical_is_zero():
    s = syn.rand_surface(random.Random(1), 8, 7, 3, 3, rational=True)
    m = dev(s, copy.deepcopy(s))
    assert m.base_max < 1e-9 and m.visible_max < 1e-9 and m.normal_max < 1e-6
    assert m.boundary_max is None and not m.needs_review and m.samples > 0


def test_cylinder_radius_change_is_exact():
    m = dev(quarter_cylinder(20.0), quarter_cylinder(20.05))
    assert abs(m.base_max - 0.05) < 1e-9 and abs(m.base_rms - 0.05) < 1e-9
    assert m.normal_max < 1e-6 and not m.normal_flipped and m.unconverged == 0


def test_translation_by_matrix():
    m = dev(plane(), plane(), IDENTITY, translation(0, 0, 0.3))
    assert abs(m.base_max - 0.3) < 1e-9


@pytest.mark.parametrize("seed", range(3))
def test_moved_cv_matches_brute_force(seed):
    rng = random.Random(seed)
    a = syn.rand_surface(rng, 9, 8, 3, 3)
    b = copy.deepcopy(a)
    x, y, z, w = b.cv(4, 3)
    b.set_cv(4, 3, (x, y, z + 0.8, w))
    m = dev(a, b)
    A, B = nurbs.Surface(a), nurbs.Surface(b)
    t = (np.arange(600) + 0.5) / 600
    uu, vv = np.meshgrid(A.u0 + (A.u1 - A.u0) * t, A.v0 + (A.v1 - A.v0) * t, indexing="ij")
    pa, pb = A.point(uu.ravel(), vv.ravel()), B.point(uu.ravel(), vv.ravel())
    brute = max(cKDTree(pb).query(pa)[0].max(), cKDTree(pa).query(pb)[0].max())
    assert m.base_max <= 0.8 + 1e-9                    # 控制点位移是上界
    assert abs(m.base_max - brute) < 0.02              # 暴力算法本身受 600×600 网格间距限制
    assert m.unconverged == 0 and m.base_p95 <= m.base_max and m.base_rms <= m.base_max


def test_reparameterized_surface_is_same_geometry():
    rng = random.Random(5)
    a = syn.rand_surface(rng, 8, 7, 3, 3, rational=True)
    b = syn.insert_knot_u(copy.deepcopy(a), 0.5 * (a.u_knots[0] + a.u_knots[-1]) + 0.123)
    m = dev(a, b)
    assert m.base_max < 1e-8 and m.normal_max < 1e-5 and not m.normal_flipped


def test_reversed_surface_reports_flipped_normal_only():
    a = syn.rand_surface(random.Random(6), 8, 7, 3, 3)
    b = syn.reverse_u(copy.deepcopy(a))
    m = dev(a, b)
    assert m.base_max < 1e-8 and m.normal_max < 1e-5 and m.normal_flipped


def test_small_local_change_triggers_refinement():
    a = syn.rand_surface(random.Random(7), 9, 8, 3, 3)
    b = copy.deepcopy(a)
    x, y, z, w = b.cv(4, 4)
    b.set_cv(4, 4, (x, y, z + 0.02, w))
    m = dev(a, b)
    assert m.refined and 0.005 < m.base_max <= 0.02


def test_same_trim_same_structure_boundary_is_exact_zero():
    a = with_mask(plane(), hole(0.5, 0.5, 0.2))
    b = with_mask(plane(), hole(0.5, 0.5, 0.2))
    m = dev(a, b)
    assert m.boundary_max == 0.0 and not m.boundary_approx and m.visible_max < 1e-9


def test_hole_grows_slightly_boundary_measured_exactly():
    # 圆孔半径从 20 mm 变成 20.05 mm：边界移动 0.05 mm（沿网格线量会略大于径向距离）
    a = with_mask(plane(), hole(0.5, 0.5, 0.2))
    b = with_mask(plane(), hole(0.5, 0.5, 0.2005))
    m = dev(a, b)
    assert m.base_max < 1e-9
    assert abs(m.boundary_max - 0.05) < 0.005 and m.boundary_upper >= m.boundary_max and not m.boundary_approx
    assert m.visible_max == m.boundary_max


def test_hole_moves_far_is_visible_change():
    a = with_mask(plane(), hole(0.3, 0.3, 0.15))
    b = with_mask(plane(), hole(0.7, 0.7, 0.15))
    m = dev(a, b)
    assert m.base_max < 1e-9 and m.visible_max > 5.0 and m.boundary_max > 5.0


def test_trim_added_is_visible_change():
    a = plane()
    b = with_mask(plane(), disc(0.5, 0.5, 0.3))
    m = dev(a, b)
    assert m.base_max < 1e-9 and m.visible_max > 5.0 and m.boundary_approx and not m.needs_review


def test_same_trim_different_parameterization_is_approximate():
    # 曲面反向后结构仍然“相同”，但参数对不上：同一个三维圆孔，只能近似比较
    a = with_mask(plane(), hole(0.4, 0.5, 0.2))
    b = with_mask(syn.reverse_u(plane()), hole(0.6, 0.5, 0.2))
    m = dev(a, b)
    assert m.boundary_approx and m.boundary_resolution > 0
    assert m.base_max < 1e-9 and m.boundary_max < m.boundary_resolution


def test_tiny_visible_region_still_sampled():
    a = with_mask(plane(), disc(0.5, 0.5, 0.01))
    b = with_mask(plane(), disc(0.5, 0.5, 0.01))
    assert a.trim_mask.grid > 32
    m = dev(a, b)
    assert m.samples > 0 and m.base_max < 1e-9


def test_area_mismatch_with_identical_masks_is_suspect():
    a = with_mask(plane(), hole(0.5, 0.5, 0.2), area=8743.0)
    b = with_mask(plane(), hole(0.5, 0.5, 0.2), area=8741.5)
    assert dev(a, b).area_suspect
    b.trim_mask.mesh_area = 8743.0
    assert not dev(a, b).area_suspect


def test_trimmed_without_mask_needs_review():
    a, b = plane(), plane()
    a.trimmed = b.trimmed = True
    assert dev(a, b).needs_review
