# -*- coding: utf-8 -*-
"""快照（Snapshot）：一个 .wire 文件被提取出来之后的全部数据（开发方案第 4.5、6.1、10.2 节）。

提取进程（alias_io）负责把 Alias 的各种约定换算成这里的**统一约定**，后面的计算、配对、
报告都只认这个约定，不再关心 Alias：

- 长度单位一律是毫米。
- NURBS 用**标准形式**：节点向量长度 = 控制点数 + 阶数 + 1；控制点坐标**没有**乘过权重，
  权重单独放在第 4 个分量。周期曲面也展开成这种形式。
- 控制点按 [iu][iv] 的顺序摊平成一维：下标 = (iu * nv + iv) * 4，每个点 4 个数 (x, y, z, w)。
- 控制点存的是节点自身的**局部坐标**；世界坐标 = 局部坐标 × 全局矩阵（行向量约定，
  矩阵按行摊平成 16 个数，平移在第 13–15 个数）。
- NodeKey 是从根开始的兄弟序号路径，例如 (0, 3, 1)；细分曲面节点当作叶子。

只用标准库，兼容 Python 3.9 及以上（alias_io 也要用它）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SCHEMA_VERSION = 3
KINDS = ("group", "surface", "shell", "face", "subdiv", "curve", "mesh", "other")
GEOMETRY_KINDS = ("surface", "shell", "face", "subdiv")          # 第一版参与比较的类型
FORMS = ("open", "closed", "periodic")
IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def transform_point(p, m):
    """行向量约定：p' = p × M。p 是 (x, y, z)，m 是 16 个数。"""
    x, y, z = p[0], p[1], p[2]
    return (x * m[0] + y * m[4] + z * m[8] + m[12],
            x * m[1] + y * m[5] + z * m[9] + m[13],
            x * m[2] + y * m[6] + z * m[10] + m[14])


def matmul(a, b):
    """4×4 矩阵相乘（按行摊平）。行向量约定下，先做 a 再做 b 的合成变换是 a × b。"""
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4))


def translation(dx, dy, dz):
    return IDENTITY[:12] + (float(dx), float(dy), float(dz), 1.0)


@dataclass
class TrimCurve:
    """曲面参数空间（UV）里的一条裁剪曲线，标准 NURBS 形式。cps 每个点是 (u, v, w)。"""
    degree: int
    knots: List[float]
    cps: List[Tuple[float, float, float]]

    def validate(self):
        if self.degree < 1 or len(self.cps) < self.degree + 1:
            raise ValueError("裁剪曲线的控制点数不够")
        if len(self.knots) != len(self.cps) + self.degree + 1:
            raise ValueError("裁剪曲线的节点数应为 控制点数+阶数+1")


@dataclass
class TrimMask:
    """裁剪曲面的“可见区域图”（开发方案第 6.4 节，撒点为主、网格兜底）。

    grid:     每个方向的格子数 G。
    mask:     G*G 个字节，下标 iu*G+iv，1 表示格子中心在可见区域里。格子中心的参数值是
              u0 + (u1-u0)*(iu+0.5)/G，其中 u0、u1 是节点向量的首尾值。
    boundary: 边界点，按 (u, v, u, v, ...) 摊平，参数已归一化到 0..1。相邻两个格子状态不同时，
              在它们之间二分得到。先是沿 U 方向找到的点（按 iv、iu 的顺序），再是沿 V 方向的。
    mesh_area / mesh_tris: Alias 网格化后的面积（世界坐标，平方毫米）和三角形数，取不到时为 None。
    """
    grid: int
    mask: bytes
    boundary: List[float] = field(default_factory=list)
    mesh_area: Optional[float] = None
    mesh_tris: Optional[int] = None

    def active_count(self):
        return sum(1 for b in self.mask if b)

    def validate(self):
        if self.grid < 1 or len(self.mask) != self.grid * self.grid:
            raise ValueError("可见区域图的长度应为 grid*grid")
        if any(b not in (0, 1) for b in self.mask):
            raise ValueError("可见区域图只能是 0 或 1")
        if len(self.boundary) % 2:
            raise ValueError("边界点数组长度应为偶数")


@dataclass
class SurfaceData:
    """一张 NURBS 曲面（标准形式，局部坐标，毫米）。"""
    u_degree: int
    v_degree: int
    nu: int
    nv: int
    u_knots: List[float]
    v_knots: List[float]
    cvs: List[float]                       # 长度 nu*nv*4
    u_form: str = "open"
    v_form: str = "open"
    trimmed: bool = False
    trim_curves: List[TrimCurve] = field(default_factory=list)      # 只有合成数据才有；真实文件读不到
    trim_mask: Optional[TrimMask] = None                             # 真实文件的裁剪数据

    def cv(self, iu, iv):
        o = (iu * self.nv + iv) * 4
        return tuple(self.cvs[o:o + 4])

    def set_cv(self, iu, iv, xyzw):
        o = (iu * self.nv + iv) * 4
        self.cvs[o:o + len(xyzw)] = [float(x) for x in xyzw]

    def points(self):
        """所有控制点的 (x, y, z)。"""
        c = self.cvs
        return [(c[i], c[i + 1], c[i + 2]) for i in range(0, len(c), 4)]

    def validate(self):
        if self.u_degree < 1 or self.v_degree < 1:
            raise ValueError("阶数至少为 1")
        if self.nu < self.u_degree + 1 or self.nv < self.v_degree + 1:
            raise ValueError("控制点数至少为 阶数+1")
        if len(self.u_knots) != self.nu + self.u_degree + 1 or len(self.v_knots) != self.nv + self.v_degree + 1:
            raise ValueError("节点数应为 控制点数+阶数+1")
        if len(self.cvs) != self.nu * self.nv * 4:
            raise ValueError("控制点数组长度应为 nu*nv*4")
        for k in (self.u_knots, self.v_knots):
            if any(b < a for a, b in zip(k, k[1:])) or k[-1] <= k[0]:
                raise ValueError("节点向量必须不减且有长度")
        if any(self.cvs[i] <= 0.0 for i in range(3, len(self.cvs), 4)):
            raise ValueError("权重必须为正")
        if self.u_form not in FORMS or self.v_form not in FORMS:
            raise ValueError("form 只能是 %s" % (FORMS,))
        for t in self.trim_curves:
            t.validate()
        if self.trim_mask is not None:
            self.trim_mask.validate()


@dataclass
class SubdivData:
    """细分曲面的控制笼（局部坐标，毫米）。"""
    verts: List[float]                              # 长度 顶点数*3
    face_counts: List[int]                          # 每个面有几个顶点
    face_indices: List[int]                         # 各个面的顶点下标，首尾相接
    creases: List[Tuple[int, int, float]] = field(default_factory=list)      # (顶点 a, 顶点 b, 权重 0..1)，a < b
    limit_surfaces: List[SurfaceData] = field(default_factory=list)          # 能取到极限曲面时才有
    crease_weight_bag: List[float] = field(default_factory=list)             # Alias 报告的全部折痕权重（排序后），无法逐边对应时用它比较

    def points(self):
        v = self.verts
        return [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]

    def validate(self):
        n = len(self.verts) // 3
        if len(self.verts) % 3 or n == 0:
            raise ValueError("顶点数组长度应为 3 的倍数")
        if sum(self.face_counts) != len(self.face_indices) or any(c < 3 for c in self.face_counts):
            raise ValueError("面的顶点数与下标数组对不上")
        if any(i < 0 or i >= n for i in self.face_indices):
            raise ValueError("面的顶点下标越界")
        for a, b, w in self.creases:
            if not (0 <= a < b < n) or not (0.0 <= w <= 1.0):
                raise ValueError("折痕应为 (a, b, 权重)，a < b，权重在 0 到 1 之间")
        for s in self.limit_surfaces:
            s.validate()


@dataclass
class MeshData:
    """壳或平面整体网格化得到的三角网格（局部坐标，毫米）。Alias 读不到壳里的各张曲面，只能这样比较。"""
    verts: List[float]                     # 长度 顶点数*3
    tris: List[int]                        # 长度 三角形数*3

    def points(self):
        v = self.verts
        return [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]

    def validate(self):
        n = len(self.verts) // 3
        if len(self.verts) % 3 or len(self.tris) % 3:
            raise ValueError("网格的顶点数组和三角形数组长度都应为 3 的倍数")
        if any(i < 0 or i >= n for i in self.tris):
            raise ValueError("三角形的顶点下标越界")


@dataclass
class NodeRecord:
    """结构树里的一个节点。"""
    key: Tuple[int, ...]
    names: Tuple[str, ...]                         # 从根到自己的名称路径
    kind: str
    type_name: str = ""                            # Alias 报告的类型名，只用于诊断
    local_matrix: Tuple[float, ...] = IDENTITY
    global_matrix: Tuple[float, ...] = IDENTITY
    layer: Optional[str] = None
    layer_number: Optional[int] = None
    shader: Optional[str] = None
    visible: bool = True
    has_history: bool = False
    instanced: bool = False
    persistent_id: Optional[str] = None
    surfaces: List[SurfaceData] = field(default_factory=list)      # 曲面、平面 1 张；壳若干张
    subdiv: Optional[SubdivData] = None
    mesh: Optional[MeshData] = None                                # 壳、平面：整体网格化的结果
    fp_world: Optional[str] = None
    fp_local: Optional[str] = None
    bbox_world: Optional[Tuple[float, ...]] = None                 # 控制点的世界包围盒 (xmin,ymin,zmin,xmax,ymax,zmax)
    centroid_world: Optional[Tuple[float, ...]] = None             # 控制点的世界坐标平均值

    @property
    def name(self):
        return self.names[-1] if self.names else ""

    @property
    def path(self):
        return "/".join(self.names)

    @property
    def key_str(self):
        return ".".join(str(i) for i in self.key)

    @property
    def parent_key(self):
        return self.key[:-1]

    def has_geometry(self):
        return bool(self.surfaces) or self.subdiv is not None or self.mesh is not None

    def world_points(self):
        pts = []
        for s in self.surfaces:
            pts.extend(s.points())
        if self.subdiv is not None:
            pts.extend(self.subdiv.points())
        if self.mesh is not None:
            pts.extend(self.mesh.points())
        return [transform_point(p, self.global_matrix) for p in pts]

    def validate(self):
        if self.kind not in KINDS:
            raise ValueError("未知的节点种类 %r" % (self.kind,))
        if not self.key or len(self.key) != len(self.names):
            raise ValueError("NodeKey 和名称路径的层数必须相同且不为空")
        if len(self.local_matrix) != 16 or len(self.global_matrix) != 16:
            raise ValueError("矩阵必须是 16 个数")
        if self.kind == "subdiv" and self.surfaces:
            raise ValueError("细分曲面节点的 NURBS 数据应放在 subdiv.limit_surfaces 里")
        if self.kind in ("surface", "face") and len(self.surfaces) > 1:
            raise ValueError("曲面和平面节点最多只有一张曲面")
        if self.kind in ("group", "curve", "mesh", "other") and self.has_geometry():
            raise ValueError("%s 节点不应带几何数据" % self.kind)
        for s in self.surfaces:
            s.validate()
        if self.subdiv is not None:
            self.subdiv.validate()
        if self.mesh is not None:
            if self.kind not in ("shell", "face"):
                raise ValueError("只有壳和平面节点才带网格数据")
            self.mesh.validate()


@dataclass
class Snapshot:
    """一个文件的快照。meta 里放来源文件名、SHA-256、提取器版本、单位等说明信息。"""
    nodes: List[NodeRecord] = field(default_factory=list)
    meta: Dict[str, object] = field(default_factory=dict)

    def by_key(self):
        return {n.key: n for n in self.nodes}

    def children_of(self, key):
        return [n for n in self.nodes if n.parent_key == tuple(key)]

    def leaves(self, kinds=GEOMETRY_KINDS):
        return [n for n in self.nodes if n.kind in kinds]

    def counts(self):
        out = {}
        for n in self.nodes:
            out[n.kind] = out.get(n.kind, 0) + 1
        return out

    def validate(self):
        seen = set()
        for n in self.nodes:
            n.validate()
            if n.key in seen:
                raise ValueError("NodeKey 重复: %s" % n.key_str)
            seen.add(n.key)
        by = self.by_key()
        for n in self.nodes:
            if len(n.key) > 1:
                p = by.get(n.parent_key)
                if p is None:
                    raise ValueError("节点 %s 的上级不在快照里" % n.key_str)
                if p.kind != "group":
                    raise ValueError("节点 %s 的上级不是组" % n.key_str)
                if tuple(p.names) != tuple(n.names[:-1]):
                    raise ValueError("节点 %s 的名称路径与上级不一致" % n.key_str)
