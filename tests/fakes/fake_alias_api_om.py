# -*- coding: utf-8 -*-
"""假的 alias_api_om —— 只用于在没有 Alias 的开发机和 CI 上跑通探针流程。

它**不能**说明真实接口的行为：接口名字和签名按 docs/api_notes.md 里登记的文档写，
而文档没有说明的地方（控制点是否乘过权重、节点向量长度、单位枚举成员等）这里只是
随便选了一种，真实答案以部署机上的探针报告为准。

“.wire” 文件在这里只是一个 JSON 文件。生成一个用于测试的“真实文件”:
    python tests/fakes/fake_alias_api_om.py demo.wire 40
"""
from __future__ import annotations

import enum
import json
import math
import os

__version__ = "fake-0"


# ----------------------------------------------------------------------
# 枚举和数值类型
# ----------------------------------------------------------------------
class AlStatusCode(enum.IntEnum):
    Success = 0
    Failure = 1
    InsufficientMemory = 2
    InvalidArgument = 3
    InvalidObject = 9
    InvalidLicense = 10
    InvalidWireFile = 17


class AlObjectType(enum.Enum):
    GroupNodeType = 1
    SurfaceNodeType = 2
    ShellNodeType = 3
    FaceNodeType = 4
    CurveNodeType = 5
    MeshNodeType = 6
    CameraEyeType = 7          # 占位：代表任何“其它”类型，成员名是编的
    SurfaceType = 20
    ShellType = 21
    SubdivType = 120


class AlCurveFormType(enum.Enum):
    Closed = 0
    Open = 1
    Periodic = 2


class LinearUnit(enum.Enum):
    Centimeters = 6
    Millimeters = 7


class Type(enum.Enum):          # 成员名是编的，真实成员由 P01 列出
    Main = 0
    Construction = 1


class AlDisplayModeType(enum.Enum):
    Invisible = 0
    Template = 1


class AliasOpenModelException(Exception):
    pass


class _Vals(object):
    _f = ()

    def __init__(self, *a):
        if len(a) not in (0, len(self._f)):
            raise TypeError("需要 %d 个参数" % len(self._f))
        for n, v in zip(self._f, a or [0.0] * len(self._f)):
            setattr(self, n, float(v))

    def to_list(self):
        return [getattr(self, n) for n in self._f]

    def __iter__(self):
        return iter(self.to_list())


class Vec3(_Vals):
    _f = ("x", "y", "z")


class Point3(_Vals):
    _f = ("x", "y", "z")


class UV(_Vals):
    _f = ("u", "v")


class ControlPoint(_Vals):
    _f = ("x", "y", "z", "w")


class CurveOnSurfaceControlPoint(_Vals):
    _f = ("u", "v", "w")


class Matrix4(object):
    def __init__(self, rows=None):
        self._m = rows or [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]

    def to_list(self):
        return [list(r) for r in self._m]


class AlTM(object):
    pass


# ----------------------------------------------------------------------
# 内部状态
# ----------------------------------------------------------------------
_S = {"lic": None, "init": False, "top": [], "layers": {}, "shaders": {}}
_GOOD_LIC = ("966S1", "2027.1.0.F")


def _reset():
    _S.update({"lic": None, "init": False, "top": [], "layers": {}, "shaders": {}})


def _need_init():
    if not _S["init"]:
        raise AliasOpenModelException("universe 未初始化")


def _siblings(d):
    p = d.get("_parent")
    return p["children"] if p is not None else _S["top"]


def _global_t(d):
    t = [0.0, 0.0, 0.0]
    while d is not None:
        for i in range(3):
            t[i] += d["t"][i]
        d = d.get("_parent")
    return t


def _node(kind, name):
    return {"kind": kind, "name": name, "t": [0.0, 0.0, 0.0], "layer": 0, "color": [0, 0, 0, 0],
            "hist": False, "children": [], "_parent": None}


def _wrap(d):
    if d is None:
        return None
    cls = {"group": AlGroupNode, "surface": AlSurfaceNode, "shell": AlShellNode, "subdiv": AlSubdivNode,
           "curve": AlCurveNode, "face": AlFaceNode, "mesh": AlMeshNode, "camera": _OtherNode}[d["kind"]]
    w = cls.__new__(cls)
    w._d = d
    return w


# ----------------------------------------------------------------------
# NURBS 求值（独立于探针的实现，递归定义）
# ----------------------------------------------------------------------
def _full(k):
    return [k[0]] + list(k) + [k[-1]]


def _N(i, p, u, U):
    if p == 0:
        if U[i] <= u < U[i + 1]:
            return 1.0
        if u == U[-1] and U[i] < U[i + 1] == U[-1]:
            return 1.0
        return 0.0
    a = b = 0.0
    if U[i + p] != U[i]:
        a = (u - U[i]) / (U[i + p] - U[i]) * _N(i, p - 1, u, U)
    if U[i + p + 1] != U[i + 1]:
        b = (U[i + p + 1] - u) / (U[i + p + 1] - U[i + 1]) * _N(i + 1, p - 1, u, U)
    return a + b


def _eval(s, u, v):
    U, V = _full(s["ku"]), _full(s["kv"])
    x = y = z = w = 0.0
    for i in range(s["nu"]):
        bu = _N(i, s["pu"], u, U)
        if bu == 0.0:
            continue
        for j in range(s["nv"]):
            f = bu * _N(j, s["pv"], v, V)
            c = s["cv"][i][j]
            x += f * c[0] * c[3]; y += f * c[1] * c[3]; z += f * c[2] * c[3]; w += f * c[3]
    return (x / w, y / w, z / w)


_SQ = math.sqrt(0.5)
_CIRC = [(1, 0, 1), (1, 1, _SQ), (0, 1, 1), (-1, 1, _SQ), (-1, 0, 1), (-1, -1, _SQ), (0, -1, 1), (1, -1, _SQ), (1, 0, 1)]
_CIRC_K = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]          # Alias 风格：比标准长度少 2 个


def _surf(pu, pv, ku, kv, cv):
    return {"pu": pu, "pv": pv, "fu": "Open", "fv": "Open", "nu": len(cv), "nv": len(cv[0]),
            "ku": [float(k) for k in ku], "kv": [float(k) for k in kv], "cv": cv, "shader": None, "trim": []}


def _sphere(c, R):
    prof = [(0, -1, 1), (1, -1, _SQ), (1, 0, 1), (1, 1, _SQ), (0, 1, 1)]      # (半径系数, z 系数, 权重)
    cv = [[(c[0] + R * r * cx, c[1] + R * r * cy, c[2] + R * z, w * cw) for (cx, cy, cw) in _CIRC] for (r, z, w) in prof]
    s = _surf(2, 2, [0, 0, 1, 1, 2, 2], _CIRC_K, cv)
    s["fv"] = "Closed"
    return s


def _cylinder(p0, p1, r):
    cv = [[(p[0] + r * cx, p[1] + r * cy, p[2], cw) for (cx, cy, cw) in _CIRC] for p in (p0, p1)]
    s = _surf(1, 2, [0, 1], _CIRC_K, cv)
    s["fv"] = "Closed"
    return s


# ----------------------------------------------------------------------
# 包装类
# ----------------------------------------------------------------------
class AlObject(object):
    _d = None

    def __eq__(self, other):
        return isinstance(other, AlObject) and self._d is other._d

    def __ne__(self, other):
        return not self.__eq__(other)

    __hash__ = None


class AlDagNode(AlObject):
    _type = None

    @property
    def name(self):
        return self._d["name"]

    @name.setter
    def name(self, v):
        self._d["name"] = str(v)

    @property
    def diag_color(self):
        return tuple(self._d["color"])

    @diag_color.setter
    def diag_color(self, v):
        self._d["color"] = [int(x) for x in v]

    def reset_diag_color(self):
        self._d["color"] = [0, 0, 0, 0]

    def type(self):
        return self._type

    def next_node(self):
        sib = _siblings(self._d)
        i = [k for k, x in enumerate(sib) if x is self._d][0]
        return _wrap(sib[i + 1]) if i + 1 < len(sib) else None

    def parent_node(self):
        return _wrap(self._d.get("_parent"))

    def layer(self):
        return _layer(self._d["layer"])

    def set_layer(self, layer):
        self._d["layer"] = layer._d["number"]
        return AlStatusCode.Success

    def is_instanced(self):
        return False

    def delete_object(self):
        sib = _siblings(self._d)
        sib[:] = [x for x in sib if x is not self._d]
        return AlStatusCode.Success

    def set_translation(self, v):
        self._d["t"] = [v.x, v.y, v.z]
        return AlStatusCode.Success

    def _matrix(self, t):
        rows = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
        rows[3][:3] = t
        return AlStatusCode.Success, Matrix4(rows)

    def global_transformation_matrix(self):
        """global_transformation_matrix(self: alias_api_om.AlDagNode) -> tuple[int, alias_api_om.Matrix4]"""
        return self._matrix(_global_t(self._d))

    def local_transformation_matrix(self):
        return self._matrix(list(self._d["t"]))

    def as_group_node_ptr(self):
        return _wrap(self._d) if self._d["kind"] == "group" else None

    def as_surface_node_ptr(self):
        return _wrap(self._d) if self._d["kind"] == "surface" else None

    def as_shell_node_ptr(self):
        return _wrap(self._d) if self._d["kind"] == "shell" else None

    def as_subdiv_ptr(self):
        if self._d["kind"] != "subdiv":
            return None
        s = AlSubdiv()
        s._d = self._d
        return s


class AlGroupNode(AlDagNode):
    _type = AlObjectType.GroupNodeType

    def create(self):
        _need_init()
        self._d = _node("group", "group")
        _S["top"].append(self._d)
        return AlStatusCode.Success

    def child_node(self):
        ch = self._d["children"]
        return _wrap(ch[0]) if ch else None

    def add_child_node(self, node):
        node.delete_object()
        node._d["_parent"] = self._d
        self._d["children"].append(node._d)
        return AlStatusCode.Success


class AlSurfaceNode(AlDagNode):
    _type = AlObjectType.SurfaceNodeType

    def create(self, surface):
        """create(self: alias_api_om.AlSurfaceNode, surface: alias_api_om.AlSurface) -> int"""
        _need_init()
        self._d = _node("surface", "surface")
        self._d["surf"] = surface._s
        _S["top"].append(self._d)
        return AlStatusCode.Success

    def surface(self):
        s = AlSurface()
        s._s, s._d = self._d["surf"], self._d
        return s


class AlShellNode(AlDagNode):
    _type = AlObjectType.ShellNodeType

    def shell(self):
        return AlShell()


class AlCurveNode(AlDagNode):
    _type = AlObjectType.CurveNodeType


class _OtherNode(AlDagNode):          # 占位：相机、灯光等“不是几何也不是组”的节点
    _type = AlObjectType.CameraEyeType


class AlFaceNode(AlDagNode):
    _type = AlObjectType.FaceNodeType


class AlMeshNode(AlDagNode):
    _type = AlObjectType.MeshNodeType

    def mesh(self):
        m = AlMesh()
        m._d = self._d
        return m


class AlMesh(AlObject):
    def vertices(self):
        return list(self._d["mesh"]["v"])

    def triangles(self):
        return list(self._d["mesh"]["t"])

    def uvs(self):
        return list(self._d["mesh"]["uv"])

    def number_of_vertices(self):
        return len(self._d["mesh"]["v"]) // 3

    def number_of_triangles(self):
        return len(self._d["mesh"]["t"]) // 3


class AlSubdivNode(AlDagNode):
    _type = AlObjectType.GroupNodeType     # 文档里没有细分节点类型，这里假设它表现为组节点


class AlShell(AlObject):
    def first_shader(self):
        return None


class AlSurfaceCV(AlObject):
    def __init__(self, s, d, i, j):
        self._s, self._d, self._i, self._j = s, d, i, j

    def u_index(self):
        return self._i

    def v_index(self):
        return self._j

    def unaffected_position(self):
        return AlStatusCode.Success, ControlPoint(*self._s["cv"][self._i][self._j])

    def world_position(self):
        c = self._s["cv"][self._i][self._j]
        t = _global_t(self._d) if self._d is not None else [0, 0, 0]
        return AlStatusCode.Success, ControlPoint(c[0] + t[0], c[1] + t[1], c[2] + t[2], c[3])


class AlCurveOnSurface(AlObject):
    def __init__(self, c):
        self._c = c

    def in_trim(self):
        return 1 if self._c["trim"] else 0

    def degree(self):
        return self._c["p"]

    def form(self):
        return AlCurveFormType.Closed

    def number_of_control_points(self):
        return len(self._c["cps"])

    def control_point(self, index):
        return AlStatusCode.Success, CurveOnSurfaceControlPoint(*self._c["cps"][index])

    def number_of_knots(self):
        return len(self._c["knots"]) - 2 * (self._c["p"] - 1)

    def real_number_of_knots(self):
        return len(self._c["knots"])

    def knot_value(self, index):
        return self._c["knots"][index]


class AlSurface(AlObject):
    _s = None

    def create_sphere(self, center, radius):
        """create_sphere(self: alias_api_om.AlSurface, center: alias_api_om.Vec3, radius: float) -> int"""
        _need_init()
        self._s = _sphere((center.x, center.y, center.z), radius)
        return AlStatusCode.Success

    def create_cylinder(self, start, end, radius):
        _need_init()
        self._s = _cylinder((start.x, start.y, start.z), (end.x, end.y, end.z), radius)
        return AlStatusCode.Success

    def create(self, u_degree, v_degree, u_form, v_form, u_knots, v_knots, u_cvs, v_cvs, control_points):
        _need_init()
        if len(u_knots) != u_cvs + u_degree + 1 or len(v_knots) != v_cvs + v_degree + 1:
            return AlStatusCode.InvalidArgument
        cv = [[tuple(control_points[i][j].to_list()) for j in range(v_cvs)] for i in range(u_cvs)]
        self._s = _surf(u_degree, v_degree, u_knots[1:-1], v_knots[1:-1], cv)
        return AlStatusCode.Success

    def u_degree(self):
        return self._s["pu"]

    def v_degree(self):
        return self._s["pv"]

    def u_form(self):
        return AlCurveFormType[self._s["fu"]]

    def v_form(self):
        return AlCurveFormType[self._s["fv"]]

    def u_number_of_cvs(self):
        return self._s["nu"]

    def v_number_of_cvs(self):
        return self._s["nv"]

    def real_u_knot_vector(self):
        return list(self._s["ku"])

    def real_v_knot_vector(self):
        return list(self._s["kv"])

    def iter_cvs_u(self):
        for j in range(self._s["nv"]):
            for i in range(self._s["nu"]):
                yield AlSurfaceCV(self._s, self._d, i, j)

    def get_cv_pos(self, u_index, v_index):
        return Point3(*self._s["cv"][u_index][v_index][:3])

    def trimmed(self):
        return bool(self._s["trim"])

    def get_curves_on_surface(self):
        return [AlCurveOnSurface(c) for c in self._s["trim"]]

    def is_point_active(self, u, v):
        if not self._s["trim"]:
            return True
        return math.hypot(u - 0.5, v - 0.5) < 0.3

    def assign_shader(self, shader):
        self._s["shader"] = shader._d["name"]
        return AlStatusCode.Success

    def first_shader(self):
        return _shader(self._s["shader"])


class AlSubdivVertex(AlObject):
    def __init__(self, d, i):
        self._d, self._i = d, i

    def position(self):
        return Point3(*self._d["sub"]["verts"][3 * self._i: 3 * self._i + 3])


class AlSubdivEdge(AlObject):
    def __init__(self, d, a, b):
        self._d, self._a, self._b = d, a, b

    def v1(self):
        return AlSubdivVertex(self._d, self._a)

    def v2(self):
        return AlSubdivVertex(self._d, self._b)


class AlSubdivFace(AlObject):
    def __init__(self, d, i):
        self._d, self._i = d, i


class AlCreasedInfo(object):
    face_id = element_id = 0
    crease_weight = 0.0

    def __init__(self, f, e, w):
        self.face_id, self.element_id, self.crease_weight = f, e, w


class AlSubdiv(AlObject):
    def create_from_face_topology(self, vertices, face_vertex_counts, face_vertex_indices, creased_edges):
        _need_init()
        if os.environ.get("FAKE_ALIAS_CRASH") == "subdiv":      # 测试用：模拟库内部崩溃
            os._exit(77)
        if len(vertices) % 3 or sum(face_vertex_counts) != len(face_vertex_indices):
            return AlStatusCode.InvalidArgument
        self._d = _node("subdiv", "subdiv")
        self._d["sub"] = {"verts": [float(v) for v in vertices], "counts": list(face_vertex_counts),
                          "idx": list(face_vertex_indices), "creases": [list(c) for c in creased_edges]}
        _S["top"].append(self._d)
        return AlStatusCode.Success

    def subdiv_node(self):
        return _wrap(self._d)

    def number_of_vertices(self):
        return len(self._d["sub"]["verts"]) // 3

    def number_of_faces(self):
        return len(self._d["sub"]["counts"])

    def number_of_creased_edges(self):
        return len(self._d["sub"]["creases"])

    def read_vertices(self):                  # 探针结论：给出的是世界坐标
        t, v = _global_t(self._d), self._d["sub"]["verts"]
        return [v[i] + t[i % 3] for i in range(len(v))]

    def read_face_vertex_counts(self):
        return list(self._d["sub"]["counts"])

    def read_face_vertex_indices(self):
        return list(self._d["sub"]["idx"])

    def read_creased_edges(self):
        return [AlCreasedInfo(*c) for c in self._d["sub"]["creases"]]

    def _face_edges(self):
        sub, o, out = self._d["sub"], 0, []
        for n in sub["counts"]:
            idx = sub["idx"][o:o + n]
            out.append([(idx[k], idx[(k + 1) % n]) for k in range(n)])
            o += n
        return out

    def edges(self, unique=True):
        seen, out = set(), []
        for fe in self._face_edges():
            for a, b in fe:
                if not unique or frozenset((a, b)) not in seen:
                    seen.add(frozenset((a, b)))
                    out.append(AlSubdivEdge(self._d, a, b))
        return out

    def is_edge_creased(self, edge):
        fe = self._face_edges()
        return any(frozenset(fe[c[0]][c[1]]) == frozenset((edge._a, edge._b)) for c in self._d["sub"]["creases"])

    def first_face(self):
        return AlSubdivFace(self._d, 0)

    def first_vertex(self):
        return AlSubdivVertex(self._d, 0)

    def world_position(self, vertex):
        p, t = vertex.position(), _global_t(self._d)
        return Point3(p.x + t[0], p.y + t[1], p.z + t[2])

    def limit_surfaces(self, face):
        s = AlSurface()
        cv = [[(float(i), float(j), 0.0, 1.0) for j in range(4)] for i in range(4)]
        s._s = _surf(3, 3, [0, 0, 0, 1, 1, 1], [0, 0, 0, 1, 1, 1], cv)
        return [s]


class AlLayer(AlObject):
    @property
    def name(self):
        return self._d["name"]

    @property
    def number(self):
        return self._d["number"]

    @property
    def symmetric(self):
        return self._d["sym"]

    @symmetric.setter
    def symmetric(self, v):
        self._d["sym"] = bool(v)

    def get_assigned_nodes(self):
        out = []

        def rec(lst):
            for d in lst:
                if d["layer"] == self._d["number"] and d["kind"] != "group":
                    out.append(_wrap(d))
                rec(d["children"])
        rec(_S["top"])
        if self._d["sym"]:          # 文档: 对称图层会把镜像出来的几何也算进去
            for w in list(out):
                m = dict(w._d)
                m["name"] = w._d["name"] + "_mirror"
                out.append(_wrap(m))
        return out


class AlShader(AlObject):
    @property
    def name(self):
        return self._d["name"]

    @name.setter
    def name(self, v):
        old = self._d["name"]
        self._d["name"] = str(v)
        _S["shaders"][str(v)] = _S["shaders"].pop(old)


def _layer(num):
    if num not in _S["layers"]:
        _S["layers"][num] = {"number": num, "name": "DefaultLayer" if num == 0 else "L%d" % num, "sym": False}
    w = AlLayer()
    w._d = _S["layers"][num]
    return w


def _shader(name):
    if name is None or name not in _S["shaders"]:
        return None
    w = AlShader()
    w._d = _S["shaders"][name]
    return w


# ----------------------------------------------------------------------
# 模块级函数
# ----------------------------------------------------------------------
def set_license_information(product_key, product_version):
    """set_license_information(product_key: str, product_version: str) -> None"""
    _S["lic"] = (product_key, product_version)


def initialize_universe():
    """initialize_universe() -> int"""
    if _S["lic"] != _GOOD_LIC:
        return AlStatusCode.InvalidLicense
    _S["init"] = True
    return AlStatusCode.Success


def first_dag_node():
    """first_dag_node() -> alias_api_om.AlDagNode"""
    _need_init()
    return _wrap(_S["top"][0]) if _S["top"] else None


def linear_units(type):
    return LinearUnit.Millimeters


def linear_scale(type):
    return 1.0


def create_layer(layer_name):
    _need_init()
    num = max(list(_S["layers"]) + [0]) + 1
    lay = _layer(num)
    lay._d["name"] = layer_name
    return lay


def get_layers():
    _layer(0)
    return [_layer(n) for n in sorted(_S["layers"])]


def create_shader():
    _need_init()
    name = "shader%d" % (len(_S["shaders"]) + 1)
    _S["shaders"][name] = {"name": name}
    return _shader(name)


def node_first_shader(node):
    if node._d["kind"] == "surface":
        return _shader(node._d["surf"]["shader"])
    return None


def has_history(node):
    return bool(node._d["hist"])


def delete_history(node):
    node._d["hist"] = False
    return AlStatusCode.Success


def surface_eval_point(arg0, arg1):
    """surface_eval_point(arg0: alias_api_om.AlSurface, arg1: alias_api_om.UV) -> alias_api_om.Point3"""
    return Point3(*_eval(arg0._s, arg1.u, arg1.v))


def surface_eval_closest_point(arg0, arg1):
    s, best = arg0._s, None
    u0, u1, v0, v1 = s["ku"][0], s["ku"][-1], s["kv"][0], s["kv"][-1]
    for i in range(21):
        for j in range(21):
            u, v = u0 + (u1 - u0) * i / 20.0, v0 + (v1 - v0) * j / 20.0
            q = _eval(s, u, v)
            d = sum((a - b) ** 2 for a, b in zip(q, arg1.to_list()))
            if best is None or d < best[0]:
                best = (d, u, v)
    return UV(best[1], best[2])


def tessellate_chord_height_deviation(node, tolerance):
    """假的网格化：在 20×20 网格上取点，裁剪面只保留中心在可见区域里的格子。输出是局部坐标。"""
    _need_init()
    if "surf" not in node._d:                 # 壳、平面：假模块里没有它们的几何，给一个固定的小方片
        d = _node("mesh", "mesh")
        z = float(len(node._d["name"]))
        d["mesh"] = {"v": [0.0, 0.0, z, 10.0, 0.0, z, 10.0, 10.0, z, 0.0, 10.0, z], "t": [0, 1, 2, 0, 2, 3], "uv": [0.0] * 8}
        _S["top"].append(d)
        return AlStatusCode.Success, _wrap(d)
    s = node._d["surf"]
    surf = node.surface()
    u0, u1, v0, v1 = s["ku"][0], s["ku"][-1], s["kv"][0], s["kv"][-1]
    n, v, uv, t = 20, [], [], []
    for i in range(n + 1):
        for j in range(n + 1):
            u, w = u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n
            v.extend(_eval(s, u, w))
            uv.extend((u, w))
    for i in range(n):
        for j in range(n):
            if surf.is_point_active(u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n):
                a = i * (n + 1) + j
                t += [a, a + 1, a + n + 1, a + 1, a + n + 2, a + n + 1]
    d = _node("mesh", "mesh")
    d["mesh"] = {"v": v, "t": t, "uv": uv}
    _S["top"].append(d)
    return AlStatusCode.Success, _wrap(d)


tessellate_chord_height_deviation_fast = tessellate_chord_height_deviation
tessellate_chord_height_deviation_accurate = tessellate_chord_height_deviation


def _strip(d):
    out = {k: v for k, v in d.items() if k != "_parent"}
    out["children"] = [_strip(c) for c in d["children"]]
    return out


def _adopt(d, parent):
    d["_parent"] = parent
    if "surf" in d:
        d["surf"]["cv"] = [[tuple(c) for c in row] for row in d["surf"]["cv"]]
    for c in d["children"]:
        _adopt(c, d)
    return d


def store(file_name, dag_node=None):
    """store(file_name: str, dag_node: alias_api_om.AlDagNode = None) -> int"""
    _need_init()
    if dag_node is None:
        top = [_strip(d) for d in _S["top"]]
    else:               # 文档: 保存某个节点时会连带保存它的上级节点
        d, sub = dag_node._d, _strip(dag_node._d)
        while d.get("_parent") is not None:
            d = d["_parent"]
            up = {k: v for k, v in d.items() if k not in ("_parent", "children")}
            up["children"] = [sub]
            sub = up
        top = [sub]
    doc = {"magic": "FAKEWIRE", "top": top, "layers": list(_S["layers"].values()), "shaders": list(_S["shaders"].values())}
    try:
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump(doc, f)
    except OSError:
        return AlStatusCode.Failure
    return AlStatusCode.Success


def retrieve(file_name):
    """retrieve(file_name: str) -> int"""
    _need_init()
    try:
        with open(file_name, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return AlStatusCode.InvalidWireFile
    if doc.get("magic") != "FAKEWIRE":
        return AlStatusCode.InvalidWireFile
    for lay in doc["layers"]:
        _S["layers"][lay["number"]] = lay
    for sh in doc["shaders"]:
        _S["shaders"][sh["name"]] = sh
    for d in doc["top"]:
        _S["top"].append(_adopt(d, None))
    return AlStatusCode.Success


# ----------------------------------------------------------------------
# 生成测试用的“真实文件”
# ----------------------------------------------------------------------
def _demo_scene(n_surfaces=40):
    """组里放 n 张曲面（含带裁剪的、有理的、带历史的），外加壳、曲线、细分和对称图层。"""
    _reset()
    set_license_information(*_GOOD_LIC)
    initialize_universe()
    lay = create_layer("Body")
    sym = create_layer("Sym")
    sym.symmetric = True
    sh = create_shader()
    sh.name = "paint"
    circle = {"trim": True, "p": 2, "knots": list(_CIRC_K),
              "cps": [(0.5 + 0.3 * x, 0.5 + 0.3 * y, w) for (x, y, w) in _CIRC]}
    groups = []
    for g in range(4):
        grp = AlGroupNode()
        grp.create()
        grp.name = "部件%d" % g
        grp.set_translation(Vec3(100.0 * g, 0.0, 5.0))
        groups.append(grp)
    for i in range(n_surfaces):
        s = AlSurface()
        if i % 5 == 0:
            s.create_sphere(Vec3(float(i), 0.0, 0.0), 10.0 + i)
        else:
            cv = [[ControlPoint(10.0 * a + i, 10.0 * b, math.sin(a + b + i), 1.0) for b in range(4)] for a in range(4)]
            s.create(3, 3, AlCurveFormType.Open, AlCurveFormType.Open, [0, 0, 0, 0, 1, 1, 1, 1],
                     [0, 0, 0, 0, 1, 1, 1, 1], 4, 4, cv)
            if i % 3 == 0:
                s._s["trim"] = [dict(circle), {"trim": False, "p": 1, "knots": [0, 1], "cps": [(0, 0, 1), (1, 1, 1)]}]
        n = AlSurfaceNode()
        n.create(s)
        n.name = "srf_%d" % (i if i % 7 else 0)        # 故意制造重名
        n._d["hist"] = (i % 4 == 1)
        n.set_layer(sym if i % 9 == 0 else lay)
        if i % 2:
            s.assign_shader(sh)
        groups[i % 4].add_child_node(n)
    for kind, nm in (("shell", "shell_1"), ("curve", "curve_1"), ("face", "face_1"), ("mesh", "mesh_1")):
        d = _node(kind, nm)
        d["_parent"] = groups[0]._d
        groups[0]._d["children"].append(d)
    sd = AlSubdiv()
    sd.create_from_face_topology([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0], [4], [0, 1, 2, 3], [(0, 0, 0.75)])
    sd.subdiv_node().name = "subd_1"
    groups[3].add_child_node(groups[2])        # 嵌套一层


def _main(argv):
    path = argv[1]
    n = int(argv[2]) if len(argv) > 2 else 40
    _demo_scene(n)
    st = store(path)
    _reset()
    return 0 if st == AlStatusCode.Success else 1


if __name__ == "__main__":
    import sys
    sys.exit(_main(sys.argv))
