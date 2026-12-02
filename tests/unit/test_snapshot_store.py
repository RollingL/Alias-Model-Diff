# -*- coding: utf-8 -*-
import copy
import sqlite3

import pytest

from amd.geom import fingerprint as F
from amd.model import store
from amd.model.snapshot import (IDENTITY, NodeRecord, Snapshot, SubdivData, SurfaceData, TrimCurve, matmul,
                                transform_point, translation)


def plane(nu=2, nv=2, z=0.0):
    cvs = [x for i in range(nu) for j in range(nv) for x in (10.0 * i, 10.0 * j, z, 1.0)]
    ku = [0.0, 0.0] + [float(i) for i in range(1, nu - 1)] + [float(nu - 1)] * 2
    kv = [0.0, 0.0] + [float(i) for i in range(1, nv - 1)] + [float(nv - 1)] * 2
    return SurfaceData(1, 1, nu, nv, ku, kv, cvs)


def cube():
    v = [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1]
    return SubdivData([float(x) for x in v], [4] * 6, [0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7],
                      [(0, 1, 0.5)], [plane()])


def scene():
    g = translation(100, 0, 0)
    s = plane(3, 2)
    s.trimmed = True
    s.trim_curves.append(TrimCurve(1, [0.0, 0.0, 1.0, 1.0], [(0.1, 0.1, 1.0), (0.9, 0.5, 1.0)]))
    nodes = [
        NodeRecord((0,), ("组 A",), "group", local_matrix=g, global_matrix=g),
        NodeRecord((0, 0), ("组 A", "面#1"), "surface", global_matrix=g, surfaces=[s], layer="Body", layer_number=1,
                   shader="paint", has_history=True, persistent_id="id-1"),
        NodeRecord((0, 1), ("组 A", "壳"), "shell", global_matrix=g, surfaces=[plane(), plane(z=5.0)], visible=False),
        NodeRecord((0, 2), ("组 A", "细分"), "subdiv", global_matrix=g, subdiv=cube()),
        NodeRecord((1,), ("曲线",), "curve"),
    ]
    return Snapshot([F.compute_derived(n) for n in nodes], {"source": "a.wire", "units": "mm"})


def test_matrix_convention():
    t, s = translation(1, 2, 3), (2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 1)
    assert transform_point((1, 1, 1), t) == (2, 3, 4)
    assert transform_point((1, 1, 1), matmul(t, s)) == (4, 6, 8)          # 先平移再放大
    assert transform_point((1, 1, 1), matmul(s, t)) == (3, 4, 5)
    assert matmul(IDENTITY, t) == t


def test_roundtrip_exact(tmp_path):
    snap = scene()
    p = str(tmp_path / "a.amdsnap")
    store.write_snapshot(p, snap)
    back = store.read_snapshot(p)
    assert back.nodes == snap.nodes          # float64 原样往返，一位不差
    assert back.meta["source"] == "a.wire" and back.meta["node_count"] == 5 and back.meta["schema_version"] == 1
    light = list(store.iter_nodes(p, with_geometry=False))
    assert [n.key for n in light] == [n.key for n in snap.nodes] and not any(n.has_geometry() for n in light)
    assert light[1].fp_world == snap.nodes[1].fp_world and light[1].bbox_world == snap.nodes[1].bbox_world
    assert [n.name for n in store.iter_nodes(p, kinds=("shell", "subdiv"))] == ["壳", "细分"]
    assert store.read_node(p, (0, 2)).subdiv == snap.nodes[3].subdiv and store.read_node(p, (9,)) is None
    store.write_snapshot(p, Snapshot([snap.nodes[4]]))          # 覆盖写：旧内容整份作废
    assert len(store.read_snapshot(p).nodes) == 1


def test_schema_version_is_checked(tmp_path):
    p = str(tmp_path / "a.amdsnap")
    store.write_snapshot(p, scene())
    db = sqlite3.connect(p)
    db.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
    db.commit()
    db.close()
    with pytest.raises(ValueError):
        store.read_meta(p)
    with pytest.raises(FileNotFoundError):
        store.read_snapshot(str(tmp_path / "none.amdsnap"))


def test_many_nodes_cross_batch(tmp_path):
    nodes = [NodeRecord((i,), ("n%d" % i,), "surface", surfaces=[plane(z=float(i))]) for i in range(2500)]
    p = str(tmp_path / "big.amdsnap")
    store.write_snapshot(p, Snapshot(nodes))
    assert sum(1 for _ in store.iter_nodes(p)) == 2500 and store.read_node(p, (2499,)).surfaces[0].cv(0, 0)[2] == 2499.0


def test_validation_catches_bad_data():
    snap = scene()
    snap.validate()
    cases = []
    s = plane(); s.u_knots = [0.0, 1.0]; cases.append(NodeRecord((0,), ("a",), "surface", surfaces=[s]))
    s = plane(); s.cvs[3] = 0.0; cases.append(NodeRecord((0,), ("a",), "surface", surfaces=[s]))
    s = plane(); s.cvs.pop(); cases.append(NodeRecord((0,), ("a",), "surface", surfaces=[s]))
    cases.append(NodeRecord((0,), ("a",), "group", surfaces=[plane()]))
    cases.append(NodeRecord((0,), ("a",), "surface", surfaces=[plane(), plane()]))
    cases.append(NodeRecord((0, 1), ("a",), "group"))
    cases.append(NodeRecord((0,), ("a",), "weird"))
    c = cube(); c.face_indices[0] = 99; cases.append(NodeRecord((0,), ("a",), "subdiv", subdiv=c))
    c = cube(); c.creases = [(1, 0, 0.5)]; cases.append(NodeRecord((0,), ("a",), "subdiv", subdiv=c))
    for n in cases:
        with pytest.raises(ValueError):
            n.validate()
    dup = Snapshot([snap.nodes[4], copy.deepcopy(snap.nodes[4])])
    with pytest.raises(ValueError):
        dup.validate()
    with pytest.raises(ValueError):
        Snapshot([snap.nodes[1]]).validate()          # 上级不在快照里


def node(surf=None, g=IDENTITY, **kw):
    return F.compute_derived(NodeRecord((0,), (kw.pop("name", "a"),), "surface", global_matrix=g, surfaces=[surf or plane(3, 3)], **kw))


def test_fingerprint_semantics():
    base = node()
    assert len(base.fp_world) == 40 and base.fp_world == node().fp_world
    # 名称、图层、材质不影响指纹
    assert node(name="b", layer="L", shader="s").fp_world == base.fp_world
    # 整体移动：局部指纹不变，世界指纹变
    moved = node(g=translation(0, 0, 1))
    assert moved.fp_local == base.fp_local and moved.fp_world != base.fp_world
    # 把平移“烘”进控制点：世界指纹相同
    s = plane(3, 3)
    for i in range(2, len(s.cvs), 4):
        s.cvs[i] += 1.0
    assert node(s).fp_world == moved.fp_world and node(s).fp_local != base.fp_local
    # 低于取整单位的抖动不改变指纹，高于的会改变
    s = plane(3, 3); s.cvs[0] += 2e-7
    assert node(s).fp_world == base.fp_world
    s = plane(3, 3); s.cvs[0] += 2e-6
    assert node(s).fp_world != base.fp_world
    # 参数区间整体平移、缩放不改变指纹；权重、裁剪会改变
    s = plane(3, 3); s.u_knots = [5.0 + 3.0 * k for k in s.u_knots]
    assert node(s).fp_world == base.fp_world
    s = plane(3, 3); s.cvs[4 * 4 + 3] = 2.0
    assert node(s).fp_world != base.fp_world
    s = plane(3, 3); s.trimmed = True; s.trim_curves.append(TrimCurve(1, [0, 0, 1, 1], [(0, 0, 1), (1, 1, 1)]))
    assert node(s).fp_world != base.fp_world
    assert F.fingerprint(NodeRecord((0,), ("g",), "group")) is None
    assert base.bbox_world == (0.0, 0.0, 0.0, 20.0, 20.0, 0.0) and base.centroid_world == (10.0, 10.0, 0.0)


def test_subdiv_fingerprint():
    def sd(c):
        return F.compute_derived(NodeRecord((0,), ("s",), "subdiv", subdiv=c))
    base = sd(cube())
    c = cube(); c.verts[0] += 0.5
    assert sd(c).fp_world != base.fp_world and F.topology_fingerprint(c) == F.topology_fingerprint(cube())
    c = cube(); c.creases = [(0, 1, 0.75)]
    assert sd(c).fp_world != base.fp_world
    c = cube(); c.face_counts = [3, 3] + c.face_counts[1:]; c.face_indices = [0, 3, 2, 0, 2, 1] + c.face_indices[4:]
    assert F.topology_fingerprint(c) != F.topology_fingerprint(cube())
