# -*- coding: utf-8 -*-
"""裁剪数据（开发方案第 6.4 节第 2 条）：可见区域图和边界点的查询。

裁剪数据是提取阶段向 Alias 询问得到的（amd/alias_io/extract.py 的 trim_mask），这里只做查询，
不自己判断点是否在区域内。可见区域图只有格子那么细，所以查询结果分三种：
    +1 肯定可见（所在格子和周围 8 个格子都可见）
    -1 肯定不可见（所在格子和周围 8 个格子都不可见）
     0 靠近边界，说不准（这一带的比较交给边界点）
"""
from __future__ import annotations

import numpy as np

_ON_LINE = 1e-9


class MaskView(object):
    def __init__(self, sd):
        tm = sd.trim_mask
        self.G = G = int(tm.grid)
        self.m = np.frombuffer(bytes(tm.mask), dtype=np.uint8).reshape(G, G).astype(bool)
        self.u0, self.u1 = float(sd.u_knots[0]), float(sd.u_knots[-1])
        self.v0, self.v1 = float(sd.v_knots[0]), float(sd.v_knots[-1])
        pad = np.pad(self.m, 1, mode="edge").astype(np.int32)
        cnt = sum(pad[1 + a:1 + a + G, 1 + b:1 + b + G] for a in (-1, 0, 1) for b in (-1, 0, 1))
        self._state = np.where(cnt == 9, 1, np.where(cnt == 0, -1, 0)).astype(np.int8)
        self.bn = np.asarray(tm.boundary, dtype=float).reshape(-1, 2)           # 归一化的边界点
        self.buv = self.bn * [self.u1 - self.u0, self.v1 - self.v0] + [self.u0, self.v0]
        self.mesh_area = tm.mesh_area

    def _cell(self, u, v):
        G = self.G
        i = np.clip(np.floor((np.asarray(u) - self.u0) / (self.u1 - self.u0) * G).astype(int), 0, G - 1)
        j = np.clip(np.floor((np.asarray(v) - self.v0) / (self.v1 - self.v0) * G).astype(int), 0, G - 1)
        return i, j

    def active(self, u, v):
        """所在格子的中心是否可见。"""
        i, j = self._cell(u, v)
        return self.m[i, j]

    def state(self, u, v):
        i, j = self._cell(u, v)
        return self._state[i, j]

    def active_centres(self):
        """所有可见格子中心的 (u, v)。"""
        i, j = np.nonzero(self.m)
        G = self.G
        return (self.u0 + (self.u1 - self.u0) * (i + 0.5) / G, self.v0 + (self.v1 - self.v0) * (j + 0.5) / G)

    def lines(self):
        """把边界点按网格线分组：{("u", j): 该线上各边界点的 u（升序）, ("v", i): 各边界点的 v}。
        同时返回每个边界点在 self.buv 里的下标，顺序和值一一对应。"""
        G, out = self.G, {}
        fu, fv = self.bn[:, 0] * G - 0.5, self.bn[:, 1] * G - 0.5
        for k in range(self.bn.shape[0]):
            if abs(fv[k] - round(fv[k])) < _ON_LINE:
                key, val = ("u", int(round(fv[k]))), self.bn[k, 0]
            elif abs(fu[k] - round(fu[k])) < _ON_LINE:
                key, val = ("v", int(round(fu[k]))), self.bn[k, 1]
            else:
                continue
            out.setdefault(key, []).append((val, k))
        return {key: ([k for _, k in sorted(v)]) for key, v in out.items()}
