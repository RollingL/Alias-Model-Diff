# -*- coding: utf-8 -*-
import copy
import random

import numpy as np

import synth_snapshot as syn
from amd.geom import meshdist, shell, subdiv
from amd.geom.deviation import DevConfig
from amd.model.snapshot import IDENTITY, MeshData, NodeRecord, SurfaceData, translation


def brute_point_tri(p, a, b, c, n=200):
    best = 1e300
    for i in range(n + 1):
        for j in range(n + 1 - i):
            q = a + (b - a) * (i / n) + (c - a) * (j / n)
            best = min(best, float(np.linalg.norm(p - q)))
    return best


def test_point_triangle_matches_brute_force():
    rng = np.random.default_rng(1)
    for _ in range(40):
        a, b, c, p = rng.normal(size=(4, 3)) * [3, 3, 3]
        d = meshdist.point_triangle(p[None], a[None], b[None], c[None])[0]
        assert abs(d - brute_point_tri(p, a, b, c)) < 0.05


def test_point_triangle_degenerate_does_not_blow_up():
    a = np.zeros((1, 3))
    assert abs(meshdist.point_triangle(np.array([[0.0, 3.0, 4.0]]), a, a, a)[0] - 5.0) < 1e-12


def grid_mesh(n=12, size=100.0, z=lambda x, y: 0.0):
    V, T = [], []
    for i in range(n + 1):
        for j in range(n + 1):
            x, y = size * i / n, size * j / n
            V.append((x, y, z(x, y)))
    for i in range(n):
        for j in range(n):
            a = i * (n + 1) + j
            T += [(a, a + 1, a + n + 2), (a, a + n + 2, a + n + 1)]
    return np.array(V), np.array(T)


def test_mesh_distance_between_offset_planes_with_different_triangulation():
    Va, Ta = grid_mesh(12)
    Vb, Tb = grid_mesh(7, z=lambda x, y: 0.25)
    d, ab, ba = meshdist.mesh_distance(Va, Ta, Vb, Tb)
    assert abs(d - 0.25) < 1e-12 and abs(ab - 0.25) < 1e-12 and abs(ba - 0.25) < 1e-12
    assert abs(meshdist.area(Va, Ta) - 10000.0) < 1e-6


def test_mesh_distance_sees_local_bump():
    Va, Ta = grid_mesh(12)
    Vb, Tb = grid_mesh(12)
    Vb[80, 2] = 1.5
    assert abs(meshdist.mesh_distance(Va, Ta, Vb, Tb)[0] - 1.5) < 1e-9


def node(sd, m=IDENTITY):
    return NodeRecord((0,), ("s",), "subdiv", global_matrix=m, subdiv=sd)


def test_subdiv_identical_and_moved_within_tol():
    a = syn.cube_subdiv()
    assert subdiv.compare_subdiv(node(a), node(copy.deepcopy(a))).case == subdiv.IDENTICAL
    b = copy.deepcopy(a)
    b.verts[5] += 0.004
    r = subdiv.compare_subdiv(node(a), node(b))
    assert r.case == subdiv.MOVED and r.proven and abs(r.max_dev - 0.004) < 1e-12 and r.metrics is None


def test_subdiv_moved_node_uses_world_coordinates():
    a = syn.cube_subdiv()
    r = subdiv.compare_subdiv(node(a), node(copy.deepcopy(a), translation(0, 0, 2.0)))
    assert r.case == subdiv.MOVED and abs(r.vertex_max - 2.0) < 1e-12 and r.proven


def test_subdiv_crease_change():
    a = syn.cube_subdiv()
    b = copy.deepcopy(a)
    b.creases[0] = (b.creases[0][0], b.creases[0][1], 0.9)
    r = subdiv.compare_subdiv(node(a), node(b))
    assert r.case == subdiv.CREASE and r.vertex_max == 0.0 and not r.proven and "折痕变化" in r.notes
    b = copy.deepcopy(a)
    b.crease_weight_bag = [0.3]
    assert subdiv.compare_subdiv(node(a), node(b)).case == subdiv.CREASE


def test_subdiv_topology_change_without_limit_surfaces_is_approximate():
    a = syn.cube_subdiv(40.0)
    b = syn.cube_subdiv(40.0)
    b.verts += [20.0, 20.0, 46.0]                      # 顶面中间加一个顶点，拱起 6 mm
    top = [4, 5, 6, 7]
    b.face_counts = b.face_counts[:1] + [3, 3, 3, 3] + b.face_counts[2:]
    b.face_indices = b.face_indices[:4] + [4, 5, 8, 5, 6, 8, 6, 7, 8, 7, 4, 8] + b.face_indices[8:]
    b.validate()
    r = subdiv.compare_subdiv(node(a), node(b))
    assert r.case == subdiv.TOPOLOGY and r.approx and abs(r.max_dev - 6.0) < 1e-9 and r.vertex_max is None


def bezier_patch(z=0.0, x0=0.0):
    cv = []
    for i in range(4):
        for j in range(4):
            cv += [x0 + 10.0 * i, 10.0 * j, z, 1.0]
    return SurfaceData(3, 3, 4, 4, [0, 0, 0, 0, 1, 1, 1, 1], [0, 0, 0, 0, 1, 1, 1, 1], cv)


def test_subdiv_with_limit_surfaces_measures_actual_deviation():
    a = syn.cube_subdiv()
    a.limit_surfaces = [bezier_patch(0.0, 0.0), bezier_patch(0.0, 30.0)]
    b = copy.deepcopy(a)
    b.verts[2] += 0.9                                   # 顶点动了 0.9，极限曲面实际只动了 0.3
    b.limit_surfaces = [bezier_patch(0.0, 0.0), bezier_patch(0.3, 30.0)]
    r = subdiv.compare_subdiv(node(a), node(b))
    assert r.case == subdiv.MOVED and abs(r.vertex_max - 0.9) < 1e-12
    assert abs(r.max_dev - 0.3) < 1e-9 and r.metrics is not None and not r.proven


def test_limit_matrix_detects_coordinate_space():
    m = translation(500.0, 0.0, 0.0)
    a = syn.cube_subdiv(40.0)
    a.limit_surfaces = [bezier_patch(20.0, 0.0)]        # 局部坐标：要乘矩阵
    assert tuple(subdiv.limit_matrix(node(a, m))) == tuple(m)
    a.limit_surfaces = [bezier_patch(20.0, 500.0)]      # 已经是世界坐标
    assert tuple(subdiv.limit_matrix(node(a, m))) == tuple(IDENTITY)


def test_shell_mesh_nodes_compare_in_world_coordinates():
    Va, Ta = grid_mesh(10)
    Vb, Tb = grid_mesh(6)
    a = NodeRecord((0,), ("a",), "shell", mesh=MeshData(Va.ravel().tolist(), Ta.ravel().tolist()))
    b = NodeRecord((0,), ("a",), "shell", global_matrix=translation(0, 0, 0.4), mesh=MeshData(Vb.ravel().tolist(), Tb.ravel().tolist()))
    a.validate(); b.validate()
    r = shell.compare_mesh_nodes(a, b)
    assert abs(r.max_dev - 0.4) < 1e-12 and r.approx and abs(r.area_old - r.area_new) < 1e-6


def test_mesh_self_distance_is_zero_even_with_sliver_triangles():
    # 细长三角形：重心离自己的三个顶点都很远，早先“找最近几个顶点所连的三角形”的办法会漏掉它
    rng = np.random.default_rng(3)
    V = [(0.0, 0.0, 0.0), (500.0, 0.0, 0.0), (500.0, 0.3, 0.0), (0.0, 0.3, 0.0)]
    T = [(0, 1, 2), (0, 2, 3)]
    for i in range(400):                               # 旁边再放一片很密的小三角形
        x, y = rng.uniform(200, 300), rng.uniform(1.0, 3.0)
        n = len(V)
        V += [(x, y, 0.5), (x + 0.2, y, 0.5), (x, y + 0.2, 0.5)]
        T.append((n, n + 1, n + 2))
    V, T = np.array(V), np.array(T)
    assert meshdist.mesh_distance(V, T, V, T)[0] < 1e-9
    m = meshdist.Mesh(V, T)
    assert abs(m.distance(np.array([[250.0, 0.15, 0.7]]))[0] - 0.7) < 1e-9        # 最近的是细长三角形的中段，离它的顶点很远
