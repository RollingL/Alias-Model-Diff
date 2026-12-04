# -*- coding: utf-8 -*-
"""提取模块：用假的 alias_api_om 把一个演示场景提取成快照，核对换算后的数据。"""
import json
import math
import os
import subprocess
import sys

import pytest

from amd.alias_io import bootstrap, extract
from amd.geom import nurbs_ref
from amd.model import store
from amd.model.snapshot import transform_point

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(os.path.dirname(HERE), "fakes", "fake_alias_api_om.py")
FAKE_VERSION = "2027.1.0.F"        # 假模块认的版本号（真实的是 2027.0.0.F）


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("extract")
    wire = str(d / "demo.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "40"]) == 0
    with open(wire, "rb") as f:
        before = f.read()
    A = bootstrap.start(product_version=FAKE_VERSION, fake_module=FAKE)
    bootstrap.open_wire(A, wire)
    p = str(d / "demo.amdsnap")
    with store.SnapshotWriter(p, {"source": "demo.wire"}) as w:
        stats = extract.extract(A, w)
    n_after = sum(1 for _ in extract.walk(A))
    with open(wire, "rb") as f:
        assert f.read() == before
    return A, store.read_snapshot(p), stats, n_after, p, wire


def test_snapshot_is_valid_and_complete(snap):
    A, s, stats, n_after, _, _ = snap
    s.validate()
    c = s.counts()
    assert c["surface"] == 40 and c["subdiv"] == 1 and c["group"] == 4 and c["shell"] == 1
    assert stats["nodes"] == len(s.nodes) == n_after          # 临时网格节点都删掉了
    assert stats["errors"] == 0 and stats["unsupported"] == {} and stats["shell_mesh"]["nodes"] == 2
    assert s.meta["extractor_version"] == extract.EXTRACTOR_VERSION and s.meta["stats"]["trimmed"] == stats["trimmed"]
    assert all(n.fp_world and n.fp_local and n.bbox_world for n in s.nodes if n.has_geometry())


def test_surface_matches_alias_evaluation(snap):
    """换算成标准 NURBS 后，自己求值的结果要和 Alias 的 surface_eval_point 一致。"""
    A, s, _, _, _, _ = snap
    nodes = {n.key: n for n in s.nodes}
    checked = 0
    for node, key, names, kind, tn, geom in extract.walk(A):
        if kind != "surface":
            continue
        sd = nodes[key].surfaces[0]
        surf = geom.surface()
        (u0, u1), (v0, v1) = nurbs_ref.domain(sd.u_knots, sd.u_degree), nurbs_ref.domain(sd.v_knots, sd.v_degree)
        for a, b in ((0.13, 0.71), (0.5, 0.5), (0.92, 0.08)):
            u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
            mine = nurbs_ref.surface_point(sd, u, v)
            ref = tuple(A.surface_eval_point(surf, A.UV(u, v)))
            assert math.dist(mine, ref) < 1e-9
        checked += 1
    assert checked == 40


def test_attributes_and_matrices(snap):
    _, s, _, _, _, _ = snap
    surf = [n for n in s.nodes if n.kind == "surface"]
    assert {n.layer for n in surf} == {"Body", "Sym"} and {n.shader for n in surf} == {"paint", None}
    assert sum(1 for n in surf if n.has_history) == 10
    n = surf[0]
    p = n.surfaces[0].points()[0]
    assert transform_point(p, n.global_matrix) != p             # 组上有平移
    assert n.global_matrix[12:15] != (0.0, 0.0, 0.0) and len(n.key) == len(n.names) >= 2


def test_trim_mask_and_mesh_area(snap):
    _, s, stats, _, _, _ = snap
    trimmed = [n.surfaces[0] for n in s.nodes if n.kind == "surface" and n.surfaces[0].trimmed]
    assert len(trimmed) == stats["trimmed"] > 0
    plain = [n.surfaces[0] for n in s.nodes if n.kind == "surface" and not n.surfaces[0].trimmed]
    assert all(x.trim_mask is None for x in plain)
    for sd in trimmed:
        m = sd.trim_mask
        assert m.grid == 32 and len(m.mask) == 32 * 32
        frac = m.active_count() / float(len(m.mask))
        assert abs(frac - math.pi * 0.3 ** 2) < 0.02            # 假模块的可见区域是半径 0.3 的圆
        pts = list(zip(m.boundary[0::2], m.boundary[1::2]))
        assert len(pts) > 40
        assert max(abs(math.hypot(u - 0.5, v - 0.5) - 0.3) for u, v in pts) < 1e-6      # 二分把边界定得很准
        assert m.mesh_area > 0 and m.mesh_tris > 0


def test_subdiv_is_read_in_local_coordinates(snap):
    _, s, _, _, _, _ = snap
    n = [x for x in s.nodes if x.kind == "subdiv"][0]
    sd = n.subdiv
    assert sd.face_counts == [4] and sd.face_indices == [0, 1, 2, 3]
    assert sd.creases == [(0, 1, 0.75)] and sd.crease_weight_bag == [0.75]
    assert sd.points()[2] == (1.0, 1.0, 0.0)
    assert len(sd.limit_surfaces) == 1


def test_extraction_is_repeatable(snap, tmp_path):
    A, s, _, _, p, wire = snap
    A2 = bootstrap.start(product_version=FAKE_VERSION, fake_module=FAKE)
    bootstrap.open_wire(A2, wire)
    p2 = str(tmp_path / "again.amdsnap")
    with store.SnapshotWriter(p2) as w:
        extract.extract(A2, w)
    again = store.read_snapshot(p2)
    assert [(n.key, n.fp_world, n.fp_local) for n in again.nodes] == [(n.key, n.fp_world, n.fp_local) for n in s.nodes]
    assert again.nodes == s.nodes


def test_bootstrap_errors_and_paths(tmp_path):
    with pytest.raises(bootstrap.AliasError):
        bootstrap.start(product_version="wrong", fake_module=FAKE)
    with pytest.raises(bootstrap.AliasError):
        bootstrap.load_module(str(tmp_path / "no_alias_here"))
    src = tmp_path / "中文 目录"
    src.mkdir()
    f = src / "模型 a.wire"
    f.write_bytes(b"x")
    work = str(tmp_path / "work")
    if bootstrap.needs_ascii_copy(work):
        pytest.skip("测试临时目录本身不是纯英文路径")
    path, copied = bootstrap.safe_input_path(str(f), work)
    assert copied and path.endswith("input.wire") and open(path, "rb").read() == b"x"
    plain = tmp_path / "b.wire"
    plain.write_bytes(b"y")
    assert bootstrap.safe_input_path(str(plain), work) == (str(plain), False)


def test_invert_affine():
    m = (0.0, 2.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 3.0, 0.0, 5.0, -7.0, 11.0, 1.0)
    inv = extract.invert_affine(m)
    p = (1.5, -2.5, 4.0)
    q = transform_point(transform_point(p, m), inv)
    assert max(abs(a - b) for a, b in zip(p, q)) < 1e-12
    assert extract.invert_affine((0.0,) * 16) is None


def _worker(args):
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.dirname(HERE)), "src"), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "-m", "amd.alias_io.worker"] + args, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env=env, timeout=300)
    import json
    lines = [json.loads(l) for l in r.stdout.decode("utf-8").splitlines() if l.startswith("{")]
    return r.returncode, lines, r.stdout.decode("utf-8", "replace")


def test_worker_process(tmp_path):
    src = tmp_path / "输入 文件"
    src.mkdir()
    wire = str(src / "演示.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "12"]) == 0
    work = tmp_path / "work"
    work.mkdir()
    out = str(work / "a.amdsnap")
    if bootstrap.needs_ascii_copy(out):
        pytest.skip("测试临时目录本身不是纯英文路径")
    rc, lines, text = _worker(["extract", "--wire", wire, "--out", out, "--work-dir", str(work),
                               "--fake-module", FAKE, "--product-version", FAKE_VERSION])
    assert rc == 0, text
    assert lines[-1]["event"] == "done" and lines[-1]["stats"]["kinds"]["surface"] == 12
    meta = store.read_meta(out)
    assert meta["source"] == "演示.wire" and len(meta["source_sha256"]) == 64 and meta["unit"] == "mm"
    assert sorted(os.listdir(str(work))) == ["a.amdsnap"]          # 临时副本和 .part 都清理掉了
    rc, lines, text = _worker(["extract", "--wire", str(src / "没有.wire"), "--out", out, "--fake-module", FAKE])
    assert rc == 1 and lines[-1]["event"] == "error" and "找不到文件" in lines[-1]["message"]


def test_extract_check_command(tmp_path):
    wire = str(tmp_path / "demo.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "25"]) == 0
    out = str(tmp_path / "out")
    if bootstrap.needs_ascii_copy(out):
        pytest.skip("测试临时目录本身不是纯英文路径")
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.dirname(HERE)), "src"), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "-m", "amd.app.cli", "extract-check", "--wire", wire, "--out", out,
                        "--fake-module", FAKE, "--product-version", FAKE_VERSION],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=300)
    text = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, text
    with open(os.path.join(out, "extract_check_report_part1.txt"), "rb") as f:
        rep = f.read().decode("utf-8")
    assert "E01 PASS" in rep and "E02 PASS" in rep and "E03 PASS" in rep and "E04 PASS" in rep, rep
    assert "不同 0 个" in rep and "曲面 25 张" in rep
    assert "srf_" not in rep and "部件" not in rep              # 报告里不能有节点名称
    assert not [f for f in os.listdir(out) if f.endswith((".amdsnap", ".wire", ".part"))]


def test_diff_command(tmp_path):
    old, new = str(tmp_path / "old.wire"), str(tmp_path / "new.wire")
    assert subprocess.call([sys.executable, FAKE, old, "20"]) == 0
    assert subprocess.call([sys.executable, FAKE, new, "23"]) == 0
    out = str(tmp_path / "out")
    if bootstrap.needs_ascii_copy(out):
        pytest.skip("测试临时目录本身不是纯英文路径")
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.dirname(HERE)), "src"), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "-m", "amd.app.cli", "diff", "--old", old, "--new", new, "--out", out, "--no-export", "--no-cache",
                        "--fake-module", FAKE, "--product-version", FAKE_VERSION],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=300)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace")
    with open(os.path.join(out, "diff_report_part1.txt"), "rb") as f:
        rep = f.read().decode("utf-8")
    assert "D01 PASS" in rep and "D02 PASS" in rep and "D03 PASS" in rep, rep
    assert "新增 3" in rep and "删除 0" in rep and "不比较几何" not in rep
    assert os.path.isfile(os.path.join(out, "diff_result.json"))
    assert not [f for f in os.listdir(out) if f.endswith((".amdsnap", ".wire", ".part", ".tmp"))]


def test_diff_command_exports_and_verifies(tmp_path):
    old, new = str(tmp_path / "old.wire"), str(tmp_path / "new.wire")
    assert subprocess.call([sys.executable, FAKE, old, "23"]) == 0
    assert subprocess.call([sys.executable, FAKE, new, "20"]) == 0
    out = str(tmp_path / "out")
    if bootstrap.needs_ascii_copy(out):
        pytest.skip("测试临时目录本身不是纯英文路径")
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.dirname(HERE)), "src"), PYTHONUTF8="1")

    def run(a, b, *extra):
        r = subprocess.run([sys.executable, "-m", "amd.app.cli", "diff", "--old", a, "--new", b, "--out", out,
                            "--cache-dir", str(tmp_path / "cache"), "--fake-module", FAKE, "--product-version", FAKE_VERSION] + list(extra),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=300)
        assert r.returncode == 0, r.stdout.decode("utf-8", "replace")
        with open(os.path.join(out, "diff_report_part1.txt"), "rb") as f:
            return f.read().decode("utf-8")
    with open(new, "rb") as f:
        before = f.read()
    rep = run(new, old, "--color")                       # 20 → 23：新增 3 个，导出文件里正好是这 3 个
    assert "D04 PASS" in rep and "D05 PASS" in rep and "导出对象 3 个" in rep and "着色 3 个" in rep, rep
    wire = os.path.join(out, "old_Diff.wire")
    assert os.path.isfile(wire) and not os.path.exists(os.path.join(out, "export_tmp"))
    with open(wire, "r", encoding="utf-8") as f:
        doc = json.load(f)

    def leaves(d):
        return [d] if not d["children"] and d.get("surf") else [x for c in d["children"] for x in leaves(c)]
    assert len([x for t in doc["top"] for x in leaves(t)]) == 3
    with open(new, "rb") as f:
        assert f.read() == before                        # 原文件一个字节都没动
    assert "D07 PASS" in rep and "取自缓存" not in rep
    with open(os.path.join(out, "diff_report.html"), "r", encoding="utf-8") as f:
        page = f.read()
    assert "http://" not in page and "https://" not in page and "<link" not in page and " src=" not in page    # 完全离线
    with open(os.path.join(out, "diff_report.csv"), "r", encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    assert lines[0].startswith("类别,") and sum(1 for x in lines if x.startswith("新增,")) == 3
    rep = run(new, old)                                  # 同样的两个文件再来一次：读取和比较都走缓存，结论相同
    assert rep.count("取自缓存，没有重新读取") == 2 and "比较结果取自缓存" in rep and "D05 PASS" in rep and "新增 3" in rep, rep
    r = subprocess.run([sys.executable, "-m", "amd.app.cli", "diag", "--run-dir", out, "--node", "srf_22"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=120)
    text = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0 and "结论: 新增" in text and "U 节点" in text and len(text.splitlines()) <= 64, text
    assert os.path.isfile(os.path.join(out, "diag_report_part1.txt"))
    rep = run(old, new, "--deleted-wire")                # 23 → 20：没有可导出的差异，但可以导出被删掉的 3 个
    assert "D04 SKIP" in rep and "D06 PASS" in rep and "已删除对象 3 个" in rep and "自检通过" in rep, rep
    assert os.path.isfile(os.path.join(out, "old_Deleted.wire"))
