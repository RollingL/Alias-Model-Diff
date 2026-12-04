# -*- coding: utf-8 -*-
"""剪枝导出（开发方案第 8.3 节）：用假 Alias 模块验证删除规则。"""
import os
import subprocess
import sys

import pytest

from amd.alias_io import bootstrap, extract, prune_export

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(os.path.dirname(HERE), "fakes", "fake_alias_api_om.py")


@pytest.fixture()
def scene(tmp_path):
    wire = str(tmp_path / "demo.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "12"]) == 0
    A = bootstrap.start(product_version="2027.1.0.F", fake_module=FAKE)
    A._reset()
    A.set_license_information("966S1", "2027.1.0.F")
    A.initialize_universe()
    bootstrap.open_wire(A, wire)
    cams = A._node("group", "Cameras")                  # 顶层的相机组：里面是“其它”类型的节点
    cam = A._node("camera", "Persp")
    cam["_parent"] = cams
    cams["children"].append(cam)
    A._S["top"].append(cams)
    return A, {key: ("/".join(names), kind, node) for node, key, names, kind, tn, geom in extract.walk(A)}


def _paths(A):
    return sorted("/".join(names) + ":" + kind for node, key, names, kind, tn, geom in extract.walk(A))


def test_prune_keeps_only_the_plan_and_never_touches_cameras(scene):
    A, nodes = scene
    leaves = [k for k, v in nodes.items() if v[1] == "surface"]
    pick = [leaves[1], leaves[7]]
    for k in pick:
        nodes[k][2]._d["hist"] = True
    keep = {}
    for k in pick:
        for d in range(1, len(k) + 1):
            keep[k[:d]] = nodes[k[:d]][0]
    st = prune_export.prune(A, keep, {pick[0]: "ADDED", pick[1]: "MODIFIED"}, {"tag_diff_color": True, "tag_diff_layers": True})
    left = _paths(A)
    assert sorted(p for p in left if not p.endswith(":group")) == sorted(
        [nodes[k][0] + ":surface" for k in pick] + ["Cameras/Persp:other"])
    assert sorted(p for p in left if p.endswith(":group")) == sorted(
        set(nodes[k[:d]][0] + ":group" for k in pick for d in range(1, len(k))) | {"Cameras:group"})
    assert st["delete_failed"] == {} and st["history_cut"] == 2 and st["colored"] == 2 and st["layered"] == 2
    assert st["deleted_total"] == len(nodes) - len(keep) - 2 and st["protected"] == 2
    assert tuple(nodes[pick[0]][2].diag_color) == prune_export.COLOR_ADDED
    assert str(nodes[pick[1]][2].layer().name) == prune_export.LAYER_MODIFIED


def test_prune_refuses_a_plan_made_for_another_file(scene):
    A, nodes = scene
    k = next(k for k, v in nodes.items() if v[1] == "surface")
    before = _paths(A)
    with pytest.raises(bootstrap.AliasError, match="对不上"):
        prune_export.prune(A, {k: "somewhere/else"})
    with pytest.raises(bootstrap.AliasError, match="找不到"):
        prune_export.prune(A, {(99, 99): "x/y"})
    assert _paths(A) == before                           # 出错时什么都没删
