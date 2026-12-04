# -*- coding: utf-8 -*-
"""快照的 SQLite 读写（开发方案第 4.5 节）。数组存成小端 float64 / int32 的字节 BLOB。

提取进程一边遍历一边写（SnapshotWriter，每 1000 个节点提交一次）；计算进程可以只读节点
属性而不读几何（iter_nodes(with_geometry=False)），需要某个节点的几何时再单独读。
只用标准库，兼容 Python 3.9 及以上。
"""
from __future__ import annotations

import json
import os
import sqlite3
import struct

from amd.model.snapshot import SCHEMA_VERSION, MeshData, NodeRecord, Snapshot, SubdivData, SurfaceData, TrimCurve, TrimMask

BATCH = 1000

_DDL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE nodes (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, names TEXT NOT NULL, kind TEXT NOT NULL, type_name TEXT,
  local_matrix BLOB, global_matrix BLOB, layer TEXT, layer_number INTEGER, shader TEXT,
  visible INTEGER, has_history INTEGER, instanced INTEGER, persistent_id TEXT,
  fp_world TEXT, fp_local TEXT, bbox_world BLOB, centroid_world BLOB);
CREATE TABLE surfaces (
  node_id INTEGER NOT NULL, owner TEXT NOT NULL, idx INTEGER NOT NULL,
  u_degree INTEGER, v_degree INTEGER, nu INTEGER, nv INTEGER, u_form TEXT, v_form TEXT, trimmed INTEGER,
  u_knots BLOB, v_knots BLOB, cvs BLOB, PRIMARY KEY (node_id, owner, idx));
CREATE TABLE trim_curves (
  node_id INTEGER NOT NULL, surf_idx INTEGER NOT NULL, idx INTEGER NOT NULL, degree INTEGER, knots BLOB, cps BLOB,
  PRIMARY KEY (node_id, surf_idx, idx));
CREATE TABLE trim_masks (
  node_id INTEGER NOT NULL, surf_idx INTEGER NOT NULL, grid INTEGER, mask BLOB, boundary BLOB,
  mesh_area REAL, mesh_tris INTEGER, PRIMARY KEY (node_id, surf_idx));
CREATE TABLE subdivs (
  node_id INTEGER PRIMARY KEY, verts BLOB, face_counts BLOB, face_indices BLOB, crease_edges BLOB, crease_weights BLOB,
  crease_weight_bag BLOB);
CREATE TABLE node_meshes (node_id INTEGER PRIMARY KEY, verts BLOB, tris BLOB);
CREATE INDEX nodes_fp_world ON nodes (fp_world);
CREATE INDEX nodes_kind ON nodes (kind);
"""


def _f(xs):
    xs = list(xs)
    return struct.pack("<%dd" % len(xs), *xs)


def _i(xs):
    xs = list(xs)
    return struct.pack("<%di" % len(xs), *xs)


def _uf(b):
    return list(struct.unpack("<%dd" % (len(b) // 8), b)) if b else []


def _ui(b):
    return list(struct.unpack("<%di" % (len(b) // 4), b)) if b else []


def _opt(xs):
    return _f(xs) if xs is not None else None


class SnapshotWriter(object):
    """边提取边写。用法: with SnapshotWriter(path, meta) as w: w.add(node) ..."""

    def __init__(self, path, meta=None):
        if os.path.exists(path):
            os.remove(path)          # 快照不做增量更新，键不匹配就整份作废（开发方案第 10.7 节）
        self.db = sqlite3.connect(path)
        self.db.executescript(_DDL)
        self.count = 0
        self.set_meta("schema_version", SCHEMA_VERSION)
        for k, v in (meta or {}).items():
            self.set_meta(k, v)

    def set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False)))

    def _surface(self, nid, owner, idx, s):
        self.db.execute("INSERT INTO surfaces VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            nid, owner, idx, s.u_degree, s.v_degree, s.nu, s.nv, s.u_form, s.v_form, int(s.trimmed),
            _f(s.u_knots), _f(s.v_knots), _f(s.cvs)))
        if owner == "node":
            self.db.executemany("INSERT INTO trim_curves VALUES (?,?,?,?,?,?)", [
                (nid, idx, j, t.degree, _f(t.knots), _f(x for cp in t.cps for x in cp)) for j, t in enumerate(s.trim_curves)])
            m = s.trim_mask
            if m is not None:
                self.db.execute("INSERT INTO trim_masks VALUES (?,?,?,?,?,?,?)", (
                    nid, idx, m.grid, bytes(m.mask), _f(m.boundary), m.mesh_area, m.mesh_tris))

    def add(self, n, nid=None):
        """nid：节点在整棵树里的序号（从 1 开始）。分片读取时由调用方给出，这样几份快照可以直接拼起来。"""
        n.validate()
        self.count += 1
        nid = self.count if nid is None else int(nid)
        self.db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            nid, n.key_str, json.dumps(list(n.names), ensure_ascii=False), n.kind, n.type_name,
            _f(n.local_matrix), _f(n.global_matrix), n.layer, n.layer_number, n.shader,
            int(n.visible), int(n.has_history), int(n.instanced), n.persistent_id,
            n.fp_world, n.fp_local, _opt(n.bbox_world), _opt(n.centroid_world)))
        for i, s in enumerate(n.surfaces):
            self._surface(nid, "node", i, s)
        sd = n.subdiv
        if sd is not None:
            self.db.execute("INSERT INTO subdivs VALUES (?,?,?,?,?,?,?)", (
                nid, _f(sd.verts), _i(sd.face_counts), _i(sd.face_indices),
                _i(x for c in sd.creases for x in c[:2]), _f(c[2] for c in sd.creases), _f(sd.crease_weight_bag)))
            for i, s in enumerate(sd.limit_surfaces):
                self._surface(nid, "limit", i, s)
        if n.mesh is not None:
            self.db.execute("INSERT INTO node_meshes VALUES (?,?,?)", (nid, _f(n.mesh.verts), _i(n.mesh.tris)))
        if self.count % BATCH == 0:
            self.db.commit()

    def close(self):
        self.set_meta("node_count", self.count)
        self.db.commit()
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        self.close()
        return False


def write_snapshot(path, snapshot):
    snapshot.validate()
    with SnapshotWriter(path, snapshot.meta) as w:
        for n in snapshot.nodes:
            w.add(n)
    return path


_TABLES = ("nodes", "surfaces", "trim_curves", "trim_masks", "subdivs", "node_meshes")


def merge_shards(paths, out, meta=None):
    """把同一个文件分片读出来的几份快照拼成一份。各片里的节点序号本来就是整棵树里的序号，互不重复，
    所以直接整表拷贝即可（由 SQLite 完成，很快）。返回节点总数。"""
    w = SnapshotWriter(out, meta)
    w.db.commit()
    for k, p in enumerate(paths):
        w.db.execute("ATTACH DATABASE ? AS s%d" % k, (p,))
        for t in _TABLES:
            w.db.execute("INSERT INTO %s SELECT * FROM s%d.%s" % (t, k, t))
        w.db.commit()
        w.db.execute("DETACH DATABASE s%d" % k)
    n, top = w.db.execute("SELECT COUNT(*), MAX(id) FROM nodes").fetchone()
    if n != (top or 0):
        w.db.close()
        os.remove(out)
        raise ValueError("分片快照拼起来不完整：共 %d 个节点，最大序号 %s" % (n, top))
    w.count = n
    w.close()
    return n


def _open(path):
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    ver = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if ver is None or json.loads(ver[0]) != SCHEMA_VERSION:
        db.close()
        raise ValueError("快照格式版本不匹配（需要 %d），请重新提取" % SCHEMA_VERSION)
    return db


def read_meta(path):
    db = _open(path)
    try:
        return {k: json.loads(v) for k, v in db.execute("SELECT key, value FROM meta")}
    finally:
        db.close()


def _load_surfaces(db, nid, owner):
    out = []
    for r in db.execute("SELECT idx,u_degree,v_degree,nu,nv,u_form,v_form,trimmed,u_knots,v_knots,cvs FROM surfaces "
                        "WHERE node_id=? AND owner=? ORDER BY idx", (nid, owner)).fetchall():
        s = SurfaceData(r[1], r[2], r[3], r[4], _uf(r[8]), _uf(r[9]), _uf(r[10]), r[5], r[6], bool(r[7]))
        if owner == "node":
            for t in db.execute("SELECT degree,knots,cps FROM trim_curves WHERE node_id=? AND surf_idx=? ORDER BY idx",
                                (nid, r[0])).fetchall():
                c = _uf(t[2])
                s.trim_curves.append(TrimCurve(t[0], _uf(t[1]), [tuple(c[i:i + 3]) for i in range(0, len(c), 3)]))
            m = db.execute("SELECT grid,mask,boundary,mesh_area,mesh_tris FROM trim_masks WHERE node_id=? AND surf_idx=?",
                           (nid, r[0])).fetchone()
            if m is not None:
                s.trim_mask = TrimMask(m[0], bytes(m[1]), _uf(m[2]), m[3], m[4])
        out.append(s)
    return out


def _node(db, r, with_geometry):
    n = NodeRecord(
        key=tuple(int(x) for x in r[1].split(".")), names=tuple(json.loads(r[2])), kind=r[3], type_name=r[4] or "",
        local_matrix=tuple(_uf(r[5])), global_matrix=tuple(_uf(r[6])), layer=r[7], layer_number=r[8], shader=r[9],
        visible=bool(r[10]), has_history=bool(r[11]), instanced=bool(r[12]), persistent_id=r[13],
        fp_world=r[14], fp_local=r[15], bbox_world=tuple(_uf(r[16])) if r[16] else None,
        centroid_world=tuple(_uf(r[17])) if r[17] else None)
    if with_geometry:
        n.surfaces = _load_surfaces(db, r[0], "node")
        sd = db.execute("SELECT verts,face_counts,face_indices,crease_edges,crease_weights,crease_weight_bag FROM subdivs WHERE node_id=?",
                        (r[0],)).fetchone()
        if sd is not None:
            e, w = _ui(sd[3]), _uf(sd[4])
            n.subdiv = SubdivData(_uf(sd[0]), _ui(sd[1]), _ui(sd[2]), [(e[2 * i], e[2 * i + 1], w[i]) for i in range(len(w))],
                                  _load_surfaces(db, r[0], "limit"), _uf(sd[5]))
        me = db.execute("SELECT verts,tris FROM node_meshes WHERE node_id=?", (r[0],)).fetchone()
        if me is not None:
            n.mesh = MeshData(_uf(me[0]), _ui(me[1]))
    return n


def iter_nodes(path, with_geometry=True, kinds=None):
    """按提取顺序（深度优先）逐个读出节点。with_geometry=False 时不读控制点等大数组。"""
    db = _open(path)
    try:
        sql, args = "SELECT * FROM nodes", ()
        if kinds:
            sql += " WHERE kind IN (%s)" % ",".join("?" * len(kinds))
            args = tuple(kinds)
        for r in db.execute(sql + " ORDER BY id", args).fetchall():
            yield _node(db, r, with_geometry)
    finally:
        db.close()


def iter_outline(path):
    """只读结构树的骨架：逐个给出 (NodeKey, 名称路径, 种类, 图层, 材质)，按提取顺序（上级在前）。界面用它建树，比读整条记录快得多。"""
    db = _open(path)
    try:
        for k, names, kind, layer, shader in db.execute("SELECT key, names, kind, layer, shader FROM nodes ORDER BY id"):
            yield tuple(int(x) for x in k.split(".")), tuple(json.loads(names)), kind, layer, shader
    finally:
        db.close()


class Reader(object):
    """保持数据库连接，按 NodeKey 逐个读节点（带几何）。比较流程要读成千上万个节点，不能每次都重新打开文件。"""

    def __init__(self, path):
        self.db = _open(path)

    def node(self, key):
        r = self.db.execute("SELECT * FROM nodes WHERE key=?", (".".join(str(i) for i in key),)).fetchone()
        return _node(self.db, r, True) if r is not None else None

    def close(self):
        self.db.close()


def read_node(path, key):
    """只读一个节点（带几何）。找不到时返回 None。"""
    db = _open(path)
    try:
        r = db.execute("SELECT * FROM nodes WHERE key=?", (".".join(str(i) for i in key),)).fetchone()
        return _node(db, r, True) if r else None
    finally:
        db.close()


def read_snapshot(path, with_geometry=True):
    meta = read_meta(path)
    return Snapshot(list(iter_nodes(path, with_geometry)), meta)
