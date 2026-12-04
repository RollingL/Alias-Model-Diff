# -*- coding: utf-8 -*-
"""把当前已打开的 .wire 场景提取成快照（开发方案第 10.2 节）。

所有 Alias 的约定都在这里换算成快照的统一约定（见 amd/model/snapshot.py）。依据是探针结论
（docs/probe_report.md）：
- 读出来的长度已经是毫米；控制点 xyz 没有乘权重；逐点遍历的顺序是 V 在外、U 在内。
- 节点向量每个方向比标准长度两端各少一个，补上首尾重复值即可（闭合曲面也一样）。
- 矩阵是行向量写法：世界坐标 = 局部坐标 × 全局矩阵。
- 细分曲面节点当作叶子；read_vertices 给的是世界坐标；折痕用 edges + is_edge_creased 读。
- 对称图层的镜像几何不是独立节点，遍历时不会出现。
- 裁剪：没有边界曲线可读，用 is_point_active 撒点得到可见区域图，再用网格面积兜底（第 6.4 节）。

只读，不修改场景里原有的对象；网格化产生的临时网格节点用完立即删除。只用标准库。
"""
from __future__ import annotations

import math
import time

from amd.geom.fingerprint import compute_derived
from amd.model.snapshot import IDENTITY, MeshData, NodeRecord, SubdivData, SurfaceData, TrimMask, transform_point

EXTRACTOR_VERSION = 2
TRIM_GRIDS = (32, 64, 128)       # 可见格子太少时依次加密
TRIM_MIN_ACTIVE = 8
TRIM_BISECT = 14                 # 二分次数：边界定位到格子宽度的 1/16384
MESH_TOL = 0.01
SHELL_TOL = 0.01              # 壳、平面整体网格化的弦高容差（毫米）


class Options(object):
    def __init__(self, trim_mask=True, trim_mesh=True, subdiv_limit=True, trim_grids=TRIM_GRIDS, shell_mesh=True,
                 shell_tol=SHELL_TOL, shard=None):
        self.trim_mask, self.trim_mesh, self.subdiv_limit, self.trim_grids = trim_mask, trim_mesh, subdiv_limit, trim_grids
        self.shell_mesh, self.shell_tol = shell_mesh, shell_tol
        # shard = (k, n)：几个进程同时读同一个文件时，本进程是第 k 份（共 n 份）。每个进程都把整棵树走一遍，
        # 但只读“轮到自己”的那些几何对象（第 i 个几何对象归第 i % n 份）；组、曲线、相机等不费时的节点都归第 0 份。
        self.shard = shard


def _ename(x):
    n = getattr(x, "name", None)
    return n if isinstance(n, str) else str(x)


def _matrix(node, which):
    fn = node.global_transformation_matrix if which == "global" else node.local_transformation_matrix
    st, m = fn()
    rows = m.to_list() if hasattr(m, "to_list") else [list(r) for r in m]
    return tuple(float(v) for r in rows for v in r)


def invert_affine(m):
    """行向量约定下的仿射矩阵求逆（16 个数）。不可逆时返回 None。"""
    a = [[m[r * 4 + c] for c in range(3)] for r in range(3)]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    if abs(det) < 1e-300:
        return None
    inv = [[0.0] * 3 for _ in range(3)]
    for r in range(3):
        for c in range(3):
            r1, r2, c1, c2 = (c + 1) % 3, (c + 2) % 3, (r + 1) % 3, (r + 2) % 3
            inv[r][c] = (a[r1][c1] * a[r2][c2] - a[r1][c2] * a[r2][c1]) / det
    t = (m[12], m[13], m[14])
    ti = [-(t[0] * inv[0][c] + t[1] * inv[1][c] + t[2] * inv[2][c]) for c in range(3)]
    return (inv[0][0], inv[0][1], inv[0][2], 0.0, inv[1][0], inv[1][1], inv[1][2], 0.0,
            inv[2][0], inv[2][1], inv[2][2], 0.0, ti[0], ti[1], ti[2], 1.0)


def classify(A, node):
    """返回 (种类, 类型名, 取几何用的对象)。用 type() 判断类型，as_*_ptr 只做向下转换。"""
    T = A.AlObjectType
    t = node.type()
    tn = _ename(t)
    if t == T.SurfaceNodeType:
        return "surface", tn, (node if hasattr(node, "surface") else node.as_surface_node_ptr())
    if t == T.ShellNodeType:
        return "shell", tn, node
    if t == T.FaceNodeType:
        return "face", tn, node
    if t == T.CurveNodeType:
        return "curve", tn, node
    if t == T.MeshNodeType:
        return "mesh", tn, node
    try:                      # 细分曲面节点的 type() 是组节点，只能靠能否转换来识别
        sd = node.as_subdiv_ptr()
    except Exception:
        sd = None
    if sd is not None:
        return "subdiv", tn, sd
    if t == T.GroupNodeType:
        return "group", tn, (node if hasattr(node, "child_node") else node.as_group_node_ptr())
    return "other", tn, node


def walk(A):
    """深度优先遍历，产出 (node, key, names, kind, type_name, geom)。细分曲面不向下展开。"""
    frames = [[A.first_dag_node(), 0, (), ()]]
    while frames:
        fr = frames[-1]
        node = fr[0]
        if node is None:
            frames.pop()
            continue
        key = fr[2] + (fr[1],)
        names = fr[3] + (str(node.name),)
        kind, tn, geom = classify(A, node)
        fr[0] = node.next_node()
        fr[1] += 1
        if kind == "group":
            child = geom.child_node()
            if child is not None:
                frames.append([child, 0, key, names])
        yield node, key, names, kind, tn, geom


def read_surface(surf):
    """AlSurface → SurfaceData（标准 NURBS，局部坐标）。"""
    pu, pv = int(surf.u_degree()), int(surf.v_degree())
    nu, nv = int(surf.u_number_of_cvs()), int(surf.v_number_of_cvs())
    ku = [float(k) for k in surf.real_u_knot_vector()]
    kv = [float(k) for k in surf.real_v_knot_vector()]
    if len(ku) != nu + pu - 1 or len(kv) != nv + pv - 1:
        raise ValueError("节点数与预期不符：U %d（应为 %d），V %d（应为 %d）" % (len(ku), nu + pu - 1, len(kv), nv + pv - 1))
    cvs = [0.0] * (nu * nv * 4)
    count = 0
    for cv in surf.iter_cvs_u():              # 顺序：V 在外、U 在内
        if count >= nu * nv:
            raise ValueError("遍历到的控制点比 %d×%d 多" % (nu, nv))
        st, cp = cv.unaffected_position()
        iu, iv = count % nu, count // nu
        o = (iu * nv + iv) * 4
        cvs[o], cvs[o + 1], cvs[o + 2], cvs[o + 3] = float(cp.x), float(cp.y), float(cp.z), float(cp.w)
        count += 1
    if count != nu * nv:
        raise ValueError("遍历到 %d 个控制点，应为 %d×%d" % (count, nu, nv))
    return SurfaceData(pu, pv, nu, nv, [ku[0]] + ku + [ku[-1]], [kv[0]] + kv + [kv[-1]], cvs,
                       _ename(surf.u_form()).lower(), _ename(surf.v_form()).lower(), bool(surf.trimmed()))


def _bisect(active, a, b, fixed, along_u, state_a, n=TRIM_BISECT):
    """a、b 两个参数值处状态不同，二分找到状态变化的位置。"""
    for _ in range(n):
        mid = 0.5 * (a + b)
        s = bool(active(mid, fixed) if along_u else active(fixed, mid))
        if s == state_a:
            a = mid
        else:
            b = mid
    return 0.5 * (a + b)


def trim_mask(surf, u0, u1, v0, v1, grids=TRIM_GRIDS):
    """撒点得到可见区域图和边界点。可见格子太少时自动加密。"""
    active = surf.is_point_active
    du, dv = u1 - u0, v1 - v0
    G, mask = grids[0], b""
    for G in grids:
        us = [u0 + du * (i + 0.5) / G for i in range(G)]
        vs = [v0 + dv * (j + 0.5) / G for j in range(G)]
        mask = bytes(1 if active(u, v) else 0 for u in us for v in vs)
        if sum(mask) >= TRIM_MIN_ACTIVE:
            break
    boundary = []
    for j in range(G):                        # 沿 U 方向
        for i in range(G - 1):
            a, b = mask[i * G + j], mask[(i + 1) * G + j]
            if a != b:
                u = _bisect(active, us[i], us[i + 1], vs[j], True, bool(a))
                boundary.extend(((u - u0) / du, (vs[j] - v0) / dv))
    for i in range(G):                        # 沿 V 方向
        for j in range(G - 1):
            a, b = mask[i * G + j], mask[i * G + j + 1]
            if a != b:
                v = _bisect(active, vs[j], vs[j + 1], us[i], False, bool(a))
                boundary.extend(((us[i] - u0) / du, (v - v0) / dv))
    return TrimMask(G, mask, boundary)


def node_mesh(A, node, tol=MESH_TOL, accurate=False):
    """让 Alias 把节点网格化，返回 (顶点, 三角形)，然后删掉临时网格节点。顶点是世界坐标。取不到返回 (None, None)。"""
    fn = A.tessellate_chord_height_deviation_accurate if accurate else A.tessellate_chord_height_deviation_fast
    st, mnode = fn(node, tol)
    if mnode is None:
        return None, None
    try:
        mn = mnode if hasattr(mnode, "mesh") else mnode.as_mesh_node_ptr()
        mesh = mn.mesh()
        v = [float(x) for x in mesh.vertices()]
        t = [int(x) for x in mesh.triangles()]
    finally:
        mnode.delete_object()
    return v, t


def mesh_area(A, node, tol=MESH_TOL):
    """网格化后的 (面积, 三角形数)。"""
    v, t = node_mesh(A, node, tol)
    if v is None:
        return None, None
    area = 0.0
    for k in range(0, len(t) - 2, 3):
        a, b, c = 3 * t[k], 3 * t[k + 1], 3 * t[k + 2]
        ux, uy, uz = v[b] - v[a], v[b + 1] - v[a + 1], v[b + 2] - v[a + 2]
        wx, wy, wz = v[c] - v[a], v[c + 1] - v[a + 1], v[c + 2] - v[a + 2]
        area += 0.5 * math.sqrt((uy * wz - uz * wy) ** 2 + (uz * wx - ux * wz) ** 2 + (ux * wy - uy * wx) ** 2)
    return area, len(t) // 3


def _xyz(p):
    return tuple(float(c) for c in p)[:3]


def read_subdiv(A, sd, global_matrix, limit=True):
    """AlSubdiv → SubdivData（局部坐标）。返回 (数据, 备注列表)。"""
    notes = []
    inv = invert_affine(global_matrix) or IDENTITY
    world = [float(x) for x in sd.read_vertices()]
    verts = []
    for i in range(0, len(world), 3):
        verts.extend(transform_point(world[i:i + 3], inv))
    counts = [int(x) for x in sd.read_face_vertex_counts()]
    idx = [int(x) for x in sd.read_face_vertex_indices()]
    pos, dup = {}, False
    for i in range(len(world) // 3):
        k = tuple(round(x, 6) for x in world[3 * i:3 * i + 3])
        if k in pos:
            dup = True
        pos.setdefault(k, i)
    bag = sorted(float(c.crease_weight) for c in sd.read_creased_edges())
    weight = bag[0] if bag and bag[0] == bag[-1] else None
    if bag and weight is None:
        notes.append("折痕权重不全相同，无法逐边对应，只比较权重的集合")
    creases, missing = set(), 0
    if bag:
        for e in sd.edges(True):
            if not sd.is_edge_creased(e):
                continue
            a = pos.get(tuple(round(x, 6) for x in _xyz(sd.world_position(e.v1()))))
            b = pos.get(tuple(round(x, 6) for x in _xyz(sd.world_position(e.v2()))))
            if a is None or b is None or a == b:
                missing += 1
            else:
                creases.add((min(a, b), max(a, b)))
        if missing:
            notes.append("有 %d 条折痕边的端点对不上顶点" % missing)
        if dup:
            notes.append("控制笼里有重合的顶点，折痕边的端点可能对应不准")
    w = min(1.0, max(0.0, weight if weight is not None else 1.0))
    data = SubdivData(verts, counts, idx, [(a, b, w) for a, b in sorted(creases)], [], bag)
    if limit:
        try:
            face, n = sd.first_face(), 0
            while face is not None and n < len(counts) and not (hasattr(face, "is_null") and face.is_null()):
                for s in sd.limit_surfaces(face):
                    data.limit_surfaces.append(read_surface(s))
                n += 1
                face = face.next_in_mesh() if hasattr(face, "next_in_mesh") else None
        except Exception as e:
            data.limit_surfaces = []
            notes.append("极限曲面读取失败：%s" % str(e)[:80])
    return data, notes


def _attributes(A, node, rec):
    try:
        lay = node.layer()
        if lay is not None:
            rec.layer, rec.layer_number = str(lay.name), int(lay.number)
    except Exception:
        pass
    try:
        sh = A.node_first_shader(node)
        rec.shader = str(sh.name) if sh is not None else None
    except Exception:
        pass
    try:
        rec.visible = not bool(node.is_display_mode_set(A.AlDisplayModeType.Invisible))
    except Exception:
        pass
    try:
        rec.has_history = bool(A.has_history(node))
    except Exception:
        pass
    try:
        rec.instanced = bool(node.is_instanced())
    except Exception:
        pass


def extract(A, writer, options=None, progress=None):
    """把当前场景写进 writer（SnapshotWriter）。返回统计信息字典。

    分两遍：第一遍遍历并读出全部数据；第二遍才对裁剪曲面做网格化（网格化会临时往场景里加节点，
    不能和遍历同时进行）。progress(done, total, stage) 可选。
    """
    opt = options or Options()
    t0 = time.time()
    stats = {"nodes": 0, "kinds": {}, "trimmed": 0, "errors": 0, "notes": {}, "unsupported": {}, "shell_mesh": {"nodes": 0, "verts": 0, "tris": 0},
             "timing": {"walk": 0.0, "surface": 0.0, "mask": 0.0, "subdiv": 0.0, "mesh": 0.0, "shell": 0.0, "derive": 0.0, "write": 0.0}}
    T = stats["timing"]
    clock = time.perf_counter
    records, pending, shells = [], [], []
    shard_k, shard_n = opt.shard if opt.shard else (0, 1)
    index = geo = 0

    def note(rec, text):
        stats["notes"].setdefault(rec.key_str, []).append(text)

    for node, key, names, kind, tn, geom in walk(A):
        index += 1
        stats["kinds"][kind] = stats["kinds"].get(kind, 0) + 1
        if kind in ("surface", "subdiv", "shell", "face"):
            mine = geo % shard_n == shard_k
            geo += 1
        else:
            mine = shard_k == 0
        if not mine:
            continue
        rec = NodeRecord(key=key, names=names, kind=kind, type_name=tn)
        rec._nid = index
        try:
            rec.local_matrix = _matrix(node, "local")
            rec.global_matrix = _matrix(node, "global")
        except Exception as e:
            stats["errors"] += 1
            note(rec, "读取变换矩阵失败：%s" % str(e)[:80])
        _attributes(A, node, rec)
        try:
            if kind == "surface":
                surf = geom.surface()
                t1 = clock()
                s = read_surface(surf)
                T["surface"] += clock() - t1
                if s.trimmed:
                    stats["trimmed"] += 1
                    if opt.trim_mask:
                        t1 = clock()
                        s.trim_mask = trim_mask(surf, s.u_knots[0], s.u_knots[-1], s.v_knots[0], s.v_knots[-1], opt.trim_grids)
                        T["mask"] += clock() - t1
                        if s.trim_mask.active_count() == 0:
                            note(rec, "裁剪后的可见区域过小，撒点没有取到")
                        if opt.trim_mesh:
                            pending.append((rec, node))
                rec.surfaces = [s]
            elif kind == "subdiv":
                t1 = clock()
                rec.subdiv, ns = read_subdiv(A, geom, rec.global_matrix, opt.subdiv_limit)
                T["subdiv"] += clock() - t1
                for n in ns:
                    note(rec, n)
            elif kind in ("shell", "face"):
                if opt.shell_mesh:
                    shells.append((rec, node))
                else:
                    stats["unsupported"][kind] = stats["unsupported"].get(kind, 0) + 1
        except Exception as e:
            stats["errors"] += 1
            rec.surfaces, rec.subdiv = [], None
            note(rec, "读取几何失败：%s: %s" % (type(e).__name__, str(e)[:100]))
        records.append(rec)
        if progress and len(records) % 500 == 0:
            progress(len(records), 0, "read")
    T["walk"] = time.time() - t0 - T["surface"] - T["mask"] - T["subdiv"]
    t1 = clock()
    for i, (rec, node) in enumerate(pending):
        try:
            m = rec.surfaces[0].trim_mask
            m.mesh_area, m.mesh_tris = mesh_area(A, node)
        except Exception as e:
            stats["errors"] += 1
            note(rec, "网格化失败：%s" % str(e)[:80])
        if progress and (i + 1) % 500 == 0:
            progress(i + 1, len(pending), "mesh")
    T["mesh"] = clock() - t1
    t1 = clock()
    for rec, node in shells:                   # 壳和平面读不到里面的曲面，整体网格化
        try:
            v, t = node_mesh(A, node, opt.shell_tol, True)
            if v is None or not t:
                note(rec, "整体网格化没有结果")
                stats["unsupported"][rec.kind] = stats["unsupported"].get(rec.kind, 0) + 1
                continue
            inv = invert_affine(rec.global_matrix) or IDENTITY
            local = []
            for k in range(0, len(v), 3):
                local.extend(transform_point(v[k:k + 3], inv))
            rec.mesh = MeshData(local, t)
            sm = stats["shell_mesh"]
            sm["nodes"] += 1
            sm["verts"] += len(v) // 3
            sm["tris"] += len(t) // 3
        except Exception as e:
            stats["errors"] += 1
            note(rec, "整体网格化失败：%s" % str(e)[:80])
    T["shell"] = clock() - t1
    t1 = clock()
    for rec in records:
        compute_derived(rec)
    T["derive"] = clock() - t1
    t1 = clock()
    for rec in records:
        writer.add(rec, rec._nid)
    T["write"] = clock() - t1
    stats["nodes"] = index
    stats["written"] = len(records)
    stats["seconds"] = time.time() - t0
    writer.set_meta("extractor_version", EXTRACTOR_VERSION)
    writer.set_meta("stats", stats)
    return stats
