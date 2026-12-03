# -*- coding: utf-8 -*-
"""采样结论：几何修改 / 边界修改 / 容差内 的划分。"""
import copy
import random

import synth_snapshot as syn
from amd.diff import classify, result as R, sampled
from amd.geom.fingerprint import compute_derived
from amd.model.snapshot import MeshData, NodeRecord
from test_deviation import hole, plane, with_mask
from test_meshdist_subdiv import grid_mesh

DEV = sampled.make_deviation()


def node(s, kind="surface", **kw):
    return compute_derived(NodeRecord((0,), ("n",), kind, surfaces=[s] if s is not None else [], **kw))


def run(a, b):
    return classify.classify_pair(a, b, 0.01, None, DEV)


def test_moved_cv_is_geometry_modified():
    a = syn.rand_surface(random.Random(1), 8, 7, 3, 3)
    b = copy.deepcopy(a)
    x, y, z, w = b.cv(3, 3)
    b.set_cv(3, 3, (x, y, z + 0.5, w))
    it = run(node(a), node(b))
    assert it.status == R.GEOMETRY_MODIFIED and 0.05 < it.max_dev <= 0.5 and not it.flags
    assert it.metrics["samples"] > 0 and it.metrics["base_rms"] <= it.max_dev


def test_reparameterized_is_within_tol():
    a = syn.rand_surface(random.Random(2), 8, 7, 3, 3)
    b = syn.insert_knot_u(copy.deepcopy(a), 2.37)
    it = run(node(a), node(b))
    assert it.status == R.WITHIN_TOL and it.reparameterized and it.max_dev < 1e-6 and not it.proven


def test_reversed_is_within_tol_with_flipped_flag():
    a = syn.rand_surface(random.Random(3), 8, 7, 3, 3)
    it = run(node(a), node(syn.reverse_u(copy.deepcopy(a))))
    assert it.status == R.WITHIN_TOL and it.flags == [R.NORMAL_FLIPPED]


def test_hole_changed_is_trim_modified():
    it = run(node(with_mask(plane(), hole(0.5, 0.5, 0.2))), node(with_mask(plane(), hole(0.5, 0.5, 0.2005))))
    assert it.status == R.TRIM_MODIFIED and abs(it.max_dev - 0.05) < 0.005 and R.NEEDS_REVIEW not in it.flags
    assert abs(it.metrics["boundary_max"] - it.max_dev) < 1e-12


def test_hole_changed_below_tolerance_is_within_tol():
    it = run(node(with_mask(plane(), hole(0.5, 0.5, 0.2))), node(with_mask(plane(), hole(0.5, 0.5, 0.20003))))
    assert it.status == R.WITHIN_TOL and it.max_dev < 0.01


def test_area_mismatch_is_trim_modified_needing_review():
    a = with_mask(plane(), hole(0.5, 0.5, 0.2), area=8743.0)
    b = with_mask(plane(), hole(0.5, 0.5, 0.2), area=8741.0)
    it = sampled.classify_metrics(node(a), node(b), sampled.deviation_surfaces([a], node(a).global_matrix, [b], node(b).global_matrix),
                                  sampled.DevConfig(), False)
    assert it.status == R.TRIM_MODIFIED and R.NEEDS_REVIEW in it.flags


def mesh_node(z=0.0, n=8):
    V, T = grid_mesh(n, z=lambda x, y: z)
    return compute_derived(NodeRecord((0,), ("n",), "shell", mesh=MeshData(V.ravel().tolist(), T.ravel().tolist())))


def test_shell_meshes():
    assert run(mesh_node(), mesh_node()).status == R.UNCHANGED
    it = run(mesh_node(), mesh_node(0.5, 5))
    assert it.status == R.GEOMETRY_MODIFIED and abs(it.max_dev - 0.5) < 1e-9 and "近似" in it.note and not it.flags
    it = run(mesh_node(), mesh_node(0.015, 5))
    assert it.status == R.GEOMETRY_MODIFIED and it.flags == [R.NEEDS_REVIEW]
    assert run(mesh_node(), mesh_node(0.004, 5)).status == R.WITHIN_TOL


def test_subdiv_cases():
    a = syn.cube_subdiv()
    na = compute_derived(NodeRecord((0,), ("n",), "subdiv", subdiv=a))
    b = copy.deepcopy(a)
    b.verts[0] += 0.3
    it = run(na, compute_derived(NodeRecord((0,), ("n",), "subdiv", subdiv=b)))
    assert it.status == R.GEOMETRY_MODIFIED and abs(it.max_dev - 0.3) < 1e-12
