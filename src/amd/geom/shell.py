# -*- coding: utf-8 -*-
"""壳和平面的比较（开发方案第 6.6 节）。Alias 读不到壳里的各张曲面，只能比较整体网格化得到的三角网格。

同一份数据两次网格化的结果相同，所以没变的壳指纹相同，不会走到这里。走到这里的是真的有差别的壳，
这里给出两个网格之间的近似距离；它包含了网格化本身的误差（最多约两倍弦高容差），结论一律标“近似”。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from amd.geom import meshdist


@dataclass
class MeshResult:
    max_dev: float            # 两个方向中较大的距离（毫米，近似）
    old_to_new: float
    new_to_old: float
    area_old: float
    area_new: float
    approx: bool = True


def _world(me, matrix):
    P = np.asarray(me.verts, dtype=float).reshape(-1, 3)
    M = np.asarray(matrix, dtype=float).reshape(4, 4)
    return P @ M[:3, :3] + M[3, :3]


def compare_mesh_nodes(old, new):
    """两个带网格的节点（壳或平面）之间的近似偏差，世界坐标。"""
    va, vb = _world(old.mesh, old.global_matrix), _world(new.mesh, new.global_matrix)
    d, ab, ba = meshdist.mesh_distance(va, old.mesh.tris, vb, new.mesh.tris)
    return MeshResult(d, ab, ba, meshdist.area(va, old.mesh.tris), meshdist.area(vb, new.mesh.tris))
