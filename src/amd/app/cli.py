# -*- coding: utf-8 -*-
"""命令行入口。目前有（另有 amd export、amd diag，见各自的函数说明）：

  amd worker extract ...        提取工作进程（内部使用，见 amd/alias_io/worker.py）
  amd diff --old 旧.wire --new 新.wire --out 目录 [--no-export]
                                比较两个版本：两个文件各提取一遍（一个接一个），配对、判定，写出 diff_result.json
                                和一份文本报告 diff_report_part*.txt（含偏差最大的对象名称）。导出还没有实现。
  amd extract-check --wire 文件.wire --out 目录
                                里程碑 M1 的部署机验收：把同一个文件提取两遍，核对两份快照完全相同，
                                并输出一份只有统计数字的文本报告（不含节点名称）。

导出等命令在后面的里程碑加入（见 docs/开发方案.md）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

from amd import textreport
from amd.alias_io import bootstrap
from amd.alias_io import worker as worker_mod
from amd.model import store

try:
    from amd import buildinfo                      # 打包时由 CI 生成
    GIT_COMMIT, BUILD_TIME = buildinfo.GIT_COMMIT, buildinfo.BUILD_TIME
except ImportError:
    GIT_COMMIT, BUILD_TIME = "dev", "-"

VERSION = "0.1.0"


def say(msg=""):
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def _self_cmd():
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "amd.app.cli"]


def run_worker(args, on_event=None, timeout=None, on_start=None):
    """启动提取工作进程，返回 (退出码, 最后一条 done/error 事件, 输出末尾几行)。"""
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if not getattr(sys, "frozen", False):
        src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    p = subprocess.Popen(_self_cmd() + ["worker"] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    if on_start:
        on_start(p)
    last, tail = None, []
    t0 = time.time()
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        if line.startswith("{"):
            try:
                ev = json.loads(line)
            except ValueError:
                ev = None
            if ev:
                if ev.get("event") in ("done", "error"):
                    last = ev
                elif on_event:
                    on_event(ev)
                continue
        if line:
            tail = (tail + [line])[-6:]
        if timeout and time.time() - t0 > timeout:
            p.kill()
            tail.append("超时，已终止")
            break
    return p.wait(), last, tail


def _mask_stats(path):
    """从快照里统计裁剪和细分曲面的数据（只有数字）。"""
    out = {"surfaces": 0, "cvs": 0, "trimmed": 0, "grid": {}, "mask_empty": 0, "boundary_pts": 0, "no_mesh": 0,
           "mesh_tris": 0, "forms": {}, "degrees": {}, "subdivs": 0, "sd_verts": 0, "sd_faces": 0, "sd_creases": 0,
           "sd_limit": 0, "hidden": 0, "history": 0, "instanced": 0, "layers": set(), "shaders": set(),
           "no_geometry": {}, "depth": 0}
    for n in store.iter_nodes(path):
        out["depth"] = max(out["depth"], len(n.key))
        out["hidden"] += 0 if n.visible else 1
        out["history"] += 1 if n.has_history else 0
        out["instanced"] += 1 if n.instanced else 0
        if n.layer is not None:
            out["layers"].add(n.layer)
        if n.shader is not None:
            out["shaders"].add(n.shader)
        if n.kind in ("surface", "shell", "face", "subdiv") and not n.has_geometry():
            out["no_geometry"][n.kind] = out["no_geometry"].get(n.kind, 0) + 1
        for s in n.surfaces:
            out["surfaces"] += 1
            out["cvs"] += s.nu * s.nv
            k = "%s/%s" % (s.u_form, s.v_form)
            out["forms"][k] = out["forms"].get(k, 0) + 1
            k = "%d/%d" % (s.u_degree, s.v_degree)
            out["degrees"][k] = out["degrees"].get(k, 0) + 1
            if s.trimmed:
                out["trimmed"] += 1
                m = s.trim_mask
                if m is None:
                    continue
                out["grid"][str(m.grid)] = out["grid"].get(str(m.grid), 0) + 1
                out["mask_empty"] += 1 if m.active_count() == 0 else 0
                out["boundary_pts"] += len(m.boundary) // 2
                if m.mesh_area is None:
                    out["no_mesh"] += 1
                else:
                    out["mesh_tris"] += m.mesh_tris or 0
        if n.subdiv is not None:
            out["subdivs"] += 1
            out["sd_verts"] += len(n.subdiv.verts) // 3
            out["sd_faces"] += len(n.subdiv.face_counts)
            out["sd_creases"] += len(n.subdiv.creases)
            out["sd_limit"] += len(n.subdiv.limit_surfaces)
    out["layers"], out["shaders"] = len(out["layers"]), len(out["shaders"])
    return out


def _note_summary(notes):
    """把备注按内容归类计数；数字换成 N，不带节点名称。"""
    out = {}
    for texts in (notes or {}).values():
        for t in texts:
            k = re.sub(r"\d+", "N", t)[:90]
            out[k] = out.get(k, 0) + 1
    return out


def _same(a, b):
    """逐个节点比较两份快照，返回 (节点数a, 节点数b, 不同的节点数, 第一处不同的说明)。"""
    na = nb = diff = 0
    first = ""
    ia, ib = store.iter_nodes(a), store.iter_nodes(b)
    while True:
        x, y = next(ia, None), next(ib, None)
        if x is None and y is None:
            break
        na += x is not None
        nb += y is not None
        if x != y:
            diff += 1
            if not first and x is not None and y is not None:
                fields = [f for f in ("key", "kind", "fp_world", "fp_local", "local_matrix", "global_matrix", "layer",
                                      "shader", "visible", "surfaces", "subdiv", "mesh") if getattr(x, f) != getattr(y, f)]
                first = "第 %d 个节点（%s）不同的项: %s" % (na, x.kind, ",".join(fields))
    return na, nb, diff, first


def _unconverged_line():
    from amd.geom import nurbs
    s, f = nurbs.stats_summary(), textreport.fmt
    return ("未收敛的点 %d 个（在曲面边上 %d 个）；最后一步距离减小 中位 %s / 最大 %s mm；参数移动 中位 %s / 最大 %s；"
            "当时距离 中位 %s / 最大 %s mm" % (s["unconverged"], s["on_edge"], f(s["dec"][0], 3), f(s["dec"][1], 3),
                                        f(s["move"][0], 3), f(s["move"][1], 3), f(s["dist"][0], 4), f(s["dist"][1], 4)))


def _kernel_check(c, snap):
    """用真实数据抽样检验计算部分：自己比自己应为 0；平移 0.05 mm 后偏差不应超过 0.05 mm。"""
    try:
        from amd.geom import realcheck
        k = realcheck.kernel_check(snap, progress=lambda n: say("      已检 %d 张" % n))
    except Exception as e:
        c.set("FAIL", "计算自检没能运行：%s: %s" % (type(e).__name__, str(e)[:120]))
        return
    f = textreport.fmt
    ok = (k["errors"] == 0 and k["self_max"] < 1e-6 and k["self_boundary_max"] < 1e-6 and k["shift_over"] == 0
          and k["mesh_self_max"] < 1e-6 and k["hard_max"] <= 0.05 * 1.05 and k["self_normal_max"] < 1e-3)
    clean = k["unconverged"] == 0 and k["hard_over"] == 0 and k["hard_unconverged"] == 0
    c.set("PASS" if ok and clean else ("WARN" if ok else "FAIL"),
          "抽检 %d / %d 张曲面（其中裁剪 %d）；自比最大偏差 %s mm；平移 0.05 后超界 %d 张" % (
              k["tested"], k["surfaces"], k["trimmed_tested"], f(k["self_max"], 3), k["shift_over"]))
    c.fact("平移 0.05 mm 后的偏差范围 %s ~ %s mm；自比边界偏差 %s mm" % (
        f(k["shift_min"] or 0.0, 6), f(k["shift_max"], 6), f(k["self_boundary_max"], 3)))
    c.fact("采样点 %d 个；未收敛 %d 个；点数封顶 %d 张；需复核 %d 张；出错 %d 张 %s" % (
        k["samples"], k["unconverged"], k["capped"], k["review"], k["errors"], json.dumps(k["error_kinds"], sort_keys=True)))
    c.fact("用时 %s 秒（每张比三次）；最慢一张 %s 秒" % (f(k["seconds"], 4), f(k["slowest"], 4)))
    c.fact("自比法线最大夹角 %s 度；“难”模式（换一套起点）平移后超界 %d 张，最大 %s mm，未收敛 %d 个" % (
        f(k["self_normal_max"], 3), k["hard_over"], f(k["hard_max"], 6), k["hard_unconverged"]))
    c.fact(_unconverged_line())
    for cls, cnt in sorted(k["fail_classes"].items(), key=lambda kv: -kv[1])[:20]:
        c.fact("有问题的曲面 %d 张: %s" % (cnt, cls))
    c.fact("Alias 网格面积 / 自算面积（整张可见的裁剪曲面 %d 张）: %s ~ %s" % (
        k["area_ratio_n"], f(k["area_ratio_min"] or 0.0, 5), f(k["area_ratio_max"] or 0.0, 5)))
    c.fact("各个壳网格的包围盒对角线（mm）: %s" % json.dumps(k["mesh_diags"][:20]))
    c.fact("细分曲面 %d 个：极限曲面在局部坐标 %d、世界坐标 %d、节点没有变换 %d、没有极限曲面 %d" % (
        k["subdivs"], k["limit_local"], k["limit_world"], k["limit_identity"], k["limit_none"]))
    c.fact("壳和平面网格 %d 个：三角形 %d 个，总面积 %s mm2，自比最大偏差 %s mm" % (
        k["meshes"], k["mesh_tris"], f(k["mesh_area"], 6), f(k["mesh_self_max"], 3)))


def cmd_extract_check(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if bootstrap.needs_ascii_copy(out):
        say("输出目录不能含中文或空格：%s" % out)
        return 2
    if not os.path.isfile(args.wire):
        say("找不到文件：%s" % args.wire)
        return 2
    rep = textreport.Report("AMD-EXTRACT", "amd %s" % VERSION, GIT_COMMIT, BUILD_TIME)
    mb = os.path.getsize(args.wire) / 2.0 ** 20
    rep.header("文件 %s MB | Python %d.%d.%d" % ((textreport.fmt(mb, 4),) + sys.version_info[:3]))
    c1 = rep.check("E01", "提取")
    c2 = rep.check("E02", "两次提取是否完全相同")
    c3 = rep.check("E03", "数据统计")
    c4 = rep.check("E04", "计算自检（抽样）")
    base = ["extract", "--wire", args.wire, "--work-dir", out, "--alias-dir", args.alias_dir,
            "--product-key", args.product_key, "--product-version", args.product_version]
    if args.fake_module:
        base += ["--fake-module", args.fake_module]
    snaps, stats = [], []
    for i in (1, 2):
        say("[%d/4] 第 %d 次提取 ..." % (i, i))
        p = os.path.join(out, "check_%d.amdsnap" % i)
        state = {"t": 0.0}

        def on_event(ev):
            if time.time() - state["t"] > 2:
                state["t"] = time.time()
                say("      %s %s" % (ev.get("stage"), ev.get("done")))
        rc, last, tail = run_worker(base + ["--out", p], on_event)
        if rc != 0 or not last or last.get("event") != "done":
            c1.set("FAIL", "第 %d 次提取失败（退出码 %s）" % (i, rc))
            c1.detail((last or {}).get("message") or "工作进程没有给出错误说明，可能是 Alias 库内部崩溃")
            c1.detail(tail)
            break
        snaps.append(p)
        stats.append(last["stats"])
    if len(snaps) == 2:
        s = stats[0]
        ok = s["errors"] == 0
        c1.set("PASS" if ok else "WARN", "节点 %d 个，读取出错 %d 处；两次用时 %s / %s 秒，内存峰值 %s MB" % (
            s["nodes"], s["errors"], textreport.fmt(stats[0]["total_seconds"], 4),
            textreport.fmt(stats[1]["total_seconds"], 4), textreport.fmt(max(x["peak_memory_mb"] for x in stats), 5)))
        c1.fact("各类节点数: %s" % json.dumps(s["kinds"], ensure_ascii=False, sort_keys=True))
        c1.fact("打开文件 %s 秒；读取+撒点+网格化+写快照 %s 秒；快照文件 %s MB" % (
            textreport.fmt(s["open_seconds"], 4), textreport.fmt(s["seconds"], 4),
            textreport.fmt(os.path.getsize(snaps[0]) / 2.0 ** 20, 4)))
        c1.fact("各阶段用时（秒）: %s" % json.dumps({k: round(v, 1) for k, v in (s.get("timing") or {}).items()}, sort_keys=True))
        c1.fact("暂不读取几何的节点: %s" % json.dumps(s["unsupported"], ensure_ascii=False, sort_keys=True))
        c1.fact("壳和平面整体网格化: %s" % json.dumps(s.get("shell_mesh") or {}, sort_keys=True))
        for k, v in sorted(_note_summary(s["notes"]).items(), key=lambda kv: -kv[1])[:25]:
            c1.fact("备注 %d 处: %s" % (v, k))
        say("[3/4] 核对两份快照 ...")
        na, nb, diff, first = _same(snaps[0], snaps[1])
        c2.set("PASS" if diff == 0 and na == nb else "FAIL", "节点 %d / %d，不同 %d 个" % (na, nb, diff))
        if first:
            c2.detail(first)
        m = _mask_stats(snaps[0])
        c3.set("PASS", "曲面 %d 张（裁剪 %d），细分曲面 %d 个" % (m["surfaces"], m["trimmed"], m["subdivs"]))
        c3.fact("控制点总数 %d；阶数分布 %s；form 分布 %s" % (
            m["cvs"], json.dumps(dict(sorted(m["degrees"].items(), key=lambda kv: -kv[1])[:8])), json.dumps(m["forms"])))
        c3.fact("裁剪: 撒点网格分布 %s；没有可见点的 %d 张；边界点共 %d 个；没取到网格面积的 %d 张；网格三角形共 %d 个" % (
            json.dumps(m["grid"], sort_keys=True), m["mask_empty"], m["boundary_pts"], m["no_mesh"], m["mesh_tris"]))
        c3.fact("细分曲面: 顶点 %d 面 %d 折痕边 %d 极限曲面片 %d" % (m["sd_verts"], m["sd_faces"], m["sd_creases"], m["sd_limit"]))
        c3.fact("结构: 最大深度 %d；图层 %d 个；材质 %d 种；隐藏 %d；带历史 %d；实例 %d；没读到几何的 %s" % (
            m["depth"], m["layers"], m["shaders"], m["hidden"], m["history"], m["instanced"],
            json.dumps(m["no_geometry"], sort_keys=True)))
        say("[4/4] 计算自检 ...")
        _kernel_check(c4, snaps[0])
        if not args.keep:
            for p in snaps:
                os.remove(p)
    paths = rep.write(out, "extract_check_report")
    say("")
    with open(paths[0], "r", encoding="utf-8") as f:
        say(f.read())
    say("报告: %s" % paths[0])
    say("请用记事本打开它，全选复制，贴回开发会话。")
    return 0


def cmd_parallel_check(args):
    """部署机小测试：Alias 允不允许几个进程错开启动后同时读同一个文件？快多少？结果是否和单进程完全相同？
    只读文件，不修改、不另存。报告里只有数字。"""
    from amd.app import extracting
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if bootstrap.needs_ascii_copy(out):
        say("输出目录不能含中文或空格：%s" % out)
        return 2
    if not os.path.isfile(args.wire):
        say("找不到文件：%s" % args.wire)
        return 2
    f = textreport.fmt
    rep = textreport.Report("AMD-PARALLEL", "amd %s" % VERSION, GIT_COMMIT, BUILD_TIME)
    rep.header("文件 %s MB | CPU %s 线程 | Python %d.%d.%d" % ((f(os.path.getsize(args.wire) / 2.0 ** 20, 4), os.cpu_count()) + sys.version_info[:3]))
    base = ["extract", "--alias-dir", args.alias_dir, "--product-key", args.product_key, "--product-version", args.product_version]
    if args.fake_module:
        base += ["--fake-module", args.fake_module]
    counts = [int(x) for x in args.workers.split(",") if x.strip()]
    tmp = os.path.join(out, "parallel_tmp")
    ref, ref_secs, snaps = None, None, []
    state = {"t": 0.0}

    def on_event(job, k, ev):
        if time.time() - state["t"] > 3:
            state["t"] = time.time()
            say("      [%d] %s %s" % (k + 1, ev.get("stage"), ev.get("done")))
    for i, n in enumerate([1] + counts):
        c = rep.check("P%02d" % (i + 1), "单进程读取（基准）" if n == 1 else "%d 个进程同时读取" % n)
        if n > 1 and ref is None:
            c.set("SKIP", "基准没有成功")
            continue
        say("[%d/%d] %s ..." % (i + 1, len(counts) + 1, c.title))
        snap = os.path.join(out, "parallel_%d.amdsnap" % n)
        job = extracting.Job("", args.wire, snap, n)
        t0 = time.time()
        ok = extracting.extract_files(run_worker, base, [job], tmp, on_event, say)
        secs = time.time() - t0
        if not ok:
            c.set("FAIL", "读取失败（退出码 %s）" % job.rc)
            c.detail(job.error)
            c.detail(job.tail)
            c.detail(job.parallel_error)
            continue
        snaps.append(snap)
        st = job.stats
        timing = json.dumps({k: round(v, 1) for k, v in (st.get("timing") or {}).items()}, sort_keys=True)
        if n == 1:
            ref, ref_secs = snap, secs
            c.set("PASS" if st["errors"] == 0 else "WARN", "节点 %d 个，读取出错 %d 处，用时 %s 秒，内存峰值 %s MB" % (
                st["nodes"], st["errors"], f(secs, 4), f(st.get("peak_memory_mb", 0.0), 5)))
            c.fact("初始化 %s 秒；打开文件完成于 %s 秒；各阶段用时（秒） %s" % (f(st.get("init_seconds", 0.0), 3), f(st["open_seconds"], 4), timing))
            continue
        if job.mode != "parallel":
            c.set("FAIL", "Alias 拒绝了同时读取，已自动改为单进程（用时 %s 秒）" % f(secs, 4))
            c.detail(job.parallel_error)
            break
        na, nb, diff, first = _same(ref, snap)
        same = diff == 0 and na == nb
        c.set("PASS" if same else "FAIL", "用时 %s 秒（单进程 %s 秒，快 %s 倍）；和单进程的结果%s" % (
            f(secs, 4), f(ref_secs, 4), f(ref_secs / max(secs, 1e-9), 3), "完全相同" if same else "不同：%d 个节点" % diff))
        if first:
            c.detail(first)
        c.fact("内存峰值（各进程相加） %s MB；拼接 %s 秒；读取出错 %d 处" % (f(st.get("peak_memory_mb", 0.0), 5), f(st.get("merge_seconds", 0.0), 3), st["errors"]))
        c.fact("各进程 [初始化完成, 打开完成, 总用时（秒）, 写出节点数]: %s" % json.dumps(st.get("shards")))
        c.fact("各阶段用时（秒，各进程相加） %s" % timing)
    for p in snaps:
        if not args.keep and os.path.exists(p):
            os.remove(p)
    try:
        os.rmdir(tmp)
    except OSError:
        pass
    paths = rep.write(out, "parallel_check_report")
    say("")
    with open(paths[0], "r", encoding="utf-8") as fh:
        say(fh.read())
    say("报告: %s" % paths[0])
    say("请用记事本打开它，全选复制，贴回开发会话。")
    return 0


def _extract_pair(args, out, check, cache=None, quantum=1e-6, cfg=None):
    """提取旧、新两个文件。返回 (快照路径列表, 统计列表, 快照键列表)；失败时返回 (None, None, None) 并把原因写进 check。
    cache 是 CacheDir：命中时直接用缓存里的快照；没命中时把新提取的快照放进缓存。不给 cache 时快照放在输出目录。
    没命中缓存的文件用几个进程同时读（amd.app.extracting）；Alias 不允许时自动改为一个接一个地读。"""
    from amd.alias_io import extract as extract_mod
    from amd.app import extracting
    from amd.cache import cache as cache_mod
    from amd.model import store
    base = ["extract", "--alias-dir", args.alias_dir, "--product-key", args.product_key,
            "--product-version", args.product_version]
    if args.fake_module:
        base += ["--fake-module", args.fake_module]
    files = [("旧", args.old, os.path.join(out, "old.amdsnap")), ("新", args.new, os.path.join(out, "new.amdsnap"))]
    state = {"t": 0.0}
    slots, jobs, commits = [None, None], [], {}
    for k, (tag, wire, snap) in enumerate(files):
        key = None
        if cache is not None:
            say("      [%s] 计算文件校验码 ..." % tag)
            sha = cache_mod.file_sha256(wire)
            key = cache_mod.snapshot_key(sha, "%s|%s" % (args.product_version, GIT_COMMIT), extract_mod.EXTRACTOR_VERSION, quantum)
            final = cache.snapshot_path(key)
            hit = cache.lookup(final)
            if hit:
                try:
                    st = dict(store.read_meta(hit).get("stats") or {})
                    st["nodes"], st["errors"]              # 缓存里的快照必须带完整统计，否则当作没命中
                    st.update(cached=True, total_seconds=0.0, peak_memory_mb=0.0)
                    say("      [%s] 这个文件以前读取过，直接用缓存" % tag)
                    slots[k] = (hit, st, key)
                    continue
                except Exception:
                    pass
            if final in commits:                           # 旧、新是同一个文件（内容相同）：读一次就够
                slots[k] = ("same", None, key)
                continue
            commits[final] = True
            snap = cache.prepare(final)
        j = extracting.Job(tag, wire, snap)
        j.slot, j.key = k, key
        jobs.append(j)
    perf = (cfg or {}).get("performance", {})
    setting = getattr(args, "extract_workers", "") or perf.get("extract_workers", "auto")
    counts = extracting.plan_workers([os.path.getsize(j.wire) / 2.0 ** 20 for j in jobs], setting, float(perf.get("max_memory_gb", 45)))
    for j, n in zip(jobs, counts):
        j.workers = n

    def on_event(job, k, ev):
        if time.time() - state["t"] > 2:
            state["t"] = time.time()
            say("      [%s%s] %s %s" % (job.tag, "-%d" % (k + 1) if job.workers > 1 else "", ev.get("stage"), ev.get("done")))
    tmp = os.path.join(out, "extract_tmp")
    ok = extracting.extract_files(run_worker, base, jobs, tmp, on_event, say)
    try:
        os.rmdir(tmp)
    except OSError:
        pass
    if not ok:
        bad = next(j for j in jobs if not j.ok)
        check.set("FAIL", "%s文件提取失败（退出码 %s）" % (bad.tag, bad.rc))
        check.detail(bad.error)
        check.detail(bad.tail)
        if bad.parallel_error:
            check.detail("之前同时读取也失败过: %s" % bad.parallel_error)
        for j in jobs:
            for p in (j.out, j.out + ".part"):
                if os.path.exists(p):
                    os.remove(p)
        return None, None, None
    for j in jobs:
        snap = cache.commit(j.out) if cache is not None else j.out
        j.stats["mode"], j.stats["parallel_error"] = j.mode, j.parallel_error
        slots[j.slot] = (snap, j.stats, j.key)
    for k in range(2):
        if slots[k][0] == "same":
            other = slots[1 - k]
            slots[k] = (other[0], dict(other[1], cached=True, total_seconds=0.0, peak_memory_mb=0.0), slots[k][2])
    return [s_[0] for s_ in slots], [s_[1] for s_ in slots], [s_[2] for s_ in slots]


def _mode_text(s):
    """这个文件是怎么读的。"""
    mode, n = s.get("mode", ""), s.get("workers", 1)
    if mode == "serial-fallback":
        return "同时读取被拒绝，已改为单进程（原因: %s）" % (s.get("parallel_error") or "-")[:160]
    if n > 1:
        return "分成 %d 份同时读取（拼接 %s 秒）" % (n, textreport.fmt(s.get("merge_seconds", 0.0), 3))
    return "单进程读取" + ("（与另一个文件同时进行）" if mode == "parallel" else "")


def _histogram(values, tol):
    """偏差分布（10 档，按容差的倍数分）。"""
    edges = [0.0, 0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 50.0, 100.0, 1000.0]
    counts = [0] * len(edges)
    for v in values:
        k = max(i for i, e in enumerate(edges) if v >= e * tol)
        counts[k] += 1
    labels = ["%g~%g" % (edges[i] * tol, edges[i + 1] * tol) for i in range(len(edges) - 1)] + [">=%g" % (edges[-1] * tol)]
    return "  ".join("%s: %d" % (a, b) for a, b in zip(labels, counts))


def _l3_table(stats):
    """按形状配对的那些对：相似度 × （最大偏差 / 对象大小）的分布，用来校准门槛。"""
    sb, rb = [0.5, 0.6, 0.7, 0.8, 0.9], [0.0, 0.001, 0.01, 0.05, 0.1, 0.2, 0.5]
    rows = []
    for i, lo in enumerate(sb):
        hi = sb[i + 1] if i + 1 < len(sb) else 1.01
        sel = [d / max(z, 1e-9) for s_, d, z, _ in stats if lo <= s_ < hi]
        cnt = [sum(1 for r in sel if r >= rb[k] and (k + 1 == len(rb) or r < rb[k + 1])) for k in range(len(rb))]
        rows.append("相似度%.1f~: %s" % (lo, "/".join(map(str, cnt))))
    return "按形状配对：偏差占对象大小的比例（档位 %s 起）各有几对 | %s" % ("、".join("%g" % r for r in rb), "  ".join(rows))


def _write_reports(args, cfg, rep, res, out):
    """留在部署机上看的网页报告和表格（D07）。"""
    from amd.diff import report as report_mod
    c = rep.check("D07", "网页报告和表格")
    try:
        info = [("旧文件", os.path.basename(args.old)), ("新文件", os.path.basename(args.new)),
                ("距离容差", "%s mm" % textreport.fmt(cfg["tolerance"]["dist_mm"], 4)),
                ("生成时间", time.strftime("%Y-%m-%d %H:%M")), ("程序", "amd %s（%s）" % (VERSION, GIT_COMMIT[:10])),
                ("报告编号", rep.report_id)]
        sections = [("%s %s %s | %s" % (ck.cid, ck.status, ck.title, ck.summary), list(ck.facts))
                    for ck in rep.checks if ck is not c]
        h, v = os.path.join(out, "diff_report.html"), os.path.join(out, "diff_report.csv")
        report_mod.write_html(res, h, info=info, sections=sections)
        report_mod.write_csv(res, v)
        c.set("PASS", "网页报告 %s MB，表格 %s MB，共 %d 行" % (
            textreport.fmt(os.path.getsize(h) / 2.0 ** 20, 3), textreport.fmt(os.path.getsize(v) / 2.0 ** 20, 3), len(res.items)))
        c.fact("网页报告: %s（双击用浏览器打开，不需要联网）" % h)
        c.fact("表格: %s（可以用 Excel 打开）" % v)
    except Exception as e:
        c.fail_with(e, "写报告出错")


def _export(args, cfg, rep, res, snaps, out, selection=None):
    """导出差异文件并自检（D04、D05）；配置里打开了的话再导出“已删除对象”文件（D06）。
    selection 是界面传来的选择：{"manual": [NodeKey 字符串], "adjust": {NodeKey 字符串: 级数}, "parts_file": 路径,
    "export": {导出配置里要改的项}}。"""
    from amd.export import pipeline, plan as P
    from amd.model import store
    from amd.parts import parts as PT
    f = textreport.fmt
    c4, c5 = rep.check("D04", "导出差异文件"), rep.check("D05", "导出文件自检")
    ex = dict(cfg["export"])
    if args.mode:
        ex["mode"] = args.mode
    if args.granularity:
        ex["granularity"] = args.granularity
    if args.deleted_wire:
        ex["export_deleted_wire"] = True
    if args.color:
        ex["tag_diff_color"] = True
    selection = selection or {}
    for k, v in (selection.get("export") or {}).items():
        if k not in ex:
            raise ValueError("不认识的导出选项 %s" % k)
        ex[k] = v
    kt = lambda t: tuple(int(x) for x in t.split("."))
    manual = [kt(k) for k in selection.get("manual") or []]
    adjust = {kt(k): int(v) for k, v in (selection.get("adjust") or {}).items()}
    if selection.get("parts_file"):
        ex["parts_file"] = selection["parts_file"]
    base = ["--alias-dir", args.alias_dir, "--product-key", args.product_key, "--product-version", args.product_version]
    if args.fake_module:
        base += ["--fake-module", args.fake_module]
    work = os.path.join(out, "export_tmp")
    state = {"t": 0.0}

    def on_event(ev):
        if time.time() - state["t"] > 2:
            state["t"] = time.time()
            say("      %s %s" % (ev.get("stage"), ev.get("done")))

    def one(check, check2, wire, plan, name, tag, what):
        target = os.path.join(out, name)
        if os.path.exists(target):
            os.remove(target)
        o = pipeline.run_plan(run_worker, base, wire, plan, target, work, on_event, tag)
        if o.error and not o.stats:
            (check.set("SKIP", o.error) if o.error == "没有需要导出的对象" else check.set("FAIL", o.error))
            if check2 is not None:
                check2.set("SKIP", "没有导出文件")
            return
        st = o.stats
        check.set("PASS" if not st.get("delete_failed") else "WARN", "%s %d 个，文件 %s MB，用时 %s 秒" % (
            what, len(plan.leaves), f(st["output_bytes"] / 2.0 ** 20, 4), f(st["total_seconds"], 4)))
        check.fact("文件: %s" % target)
        check.fact("原有节点 %d 个；保留 %d 个（含上级组）；另外不动的相机灯光等 %d 个；删除 %d 个（其中直接删除 %d 个）；断开构建历史 %d 个（失败 %d）" % (
            st["nodes"], st["kept"], st["protected"], st["deleted_total"], st["deleted_top"], st["history_cut"], st["history_failed"]))
        check.fact("打开 %s 秒；删除 %s 秒；另存 %s 秒；内存峰值 %s MB；着色 %d 个；挂图层 %d 个" % (
            f(st["open_seconds"], 4), f(st["prune_seconds"], 4), f(st["store_seconds"], 4), f(st["peak_memory_mb"], 5),
            st["colored"], st["layered"]))
        tgt = check2 if check2 is not None else check
        for n in o.notes:
            tgt.fact("备注: %s" % n)
        if o.error:
            tgt.set("FAIL", o.error)
        elif o.problems:
            tgt.set("FAIL", "发现 %d 处不一致，导出文件不可信" % len(o.problems))
            tgt.detail(o.problems[:20])
        elif check2 is not None:
            check2.set("PASS", "重新打开导出文件核对：%d 个对象的几何指纹、图层、材质都和原文件相同（用时 %s 秒）" % (
                len(plan.leaves), f(o.seconds.get("check", 0.0), 4)))
        else:
            check.fact("自检通过：%d 个对象的几何指纹、图层、材质都和原文件相同" % len(plan.leaves))

    say("[3/3] 导出差异文件 ...")
    try:
        new_snap = store.read_snapshot(snaps[1], with_geometry=False)
        defs = None
        parts_file = ex.get("parts_file") or ""
        if parts_file and os.path.isfile(parts_file):
            with open(parts_file, "r", encoding="utf-8") as fh:
                defs = PT.PartDefs.from_json(fh.read())
        plan = P.build_plan(new_snap, res, ex, defs, manual, adjust)
        tags = {}
        for t in plan.tags.values():
            tags[t] = tags.get(t, 0) + 1
        stem = os.path.splitext(os.path.basename(args.new))[0]
        one(c4, c5, args.new, plan, stem + "_Diff.wire", "diff", "导出对象")
        c4.fact("导出模式 %s，粒度 %s；导出单位 %d 个；其中新增 %d、修改 %d、其它（待复核、法线翻转或随零件带出） %d" % (
            ex["mode"], ex["granularity"], len(plan.roots), tags.get("ADDED", 0), tags.get("MODIFIED", 0),
            len(plan.leaves) - sum(tags.values())))
    except Exception as e:
        c4.fail_with(e, "导出过程出错")
        if c5.summary == "未运行":
            c5.set("SKIP", "没有导出文件")
    if ex.get("export_deleted_wire"):
        c6 = rep.check("D06", "导出已删除对象文件")
        try:
            old_snap = store.read_snapshot(snaps[0], with_geometry=False)
            stem = os.path.splitext(os.path.basename(args.old))[0]
            say("      导出已删除对象文件 ...")
            one(c6, None, args.old, P.build_deleted_plan(old_snap, res), stem + "_Deleted.wire", "deleted", "已删除对象")
        except Exception as e:
            c6.fail_with(e, "导出过程出错")
    try:
        os.rmdir(work)
    except OSError:
        pass


def cmd_diff(args):
    from amd import config
    from amd.diff import result as R
    from amd.diff import run as diff_run
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if bootstrap.needs_ascii_copy(out):
        say("输出目录不能含中文或空格：%s" % out)
        return 2
    for p in (args.old, args.new):
        if not os.path.isfile(p):
            say("找不到文件：%s" % p)
            return 2
    cfg = config.load(args.config) if args.config else config.from_dict()
    if args.tol:
        cfg["tolerance"]["dist_mm"] = cfg["tolerance"]["boundary_mm"] = float(args.tol)
    rep = textreport.Report("AMD-DIFF", "amd %s" % VERSION, GIT_COMMIT, BUILD_TIME, config.config_hash(cfg))
    f = textreport.fmt
    rep.header("旧文件 %s MB | 新文件 %s MB | 容差 %s mm | Python %d.%d.%d" % (
        (f(os.path.getsize(args.old) / 2.0 ** 20, 4), f(os.path.getsize(args.new) / 2.0 ** 20, 4),
         f(cfg["tolerance"]["dist_mm"], 4)) + sys.version_info[:3]))
    c1, c2, c3 = rep.check("D01", "提取"), rep.check("D02", "配对"), rep.check("D03", "比较结论")
    t0 = time.time()
    say("[1/3] 读取两个文件 ...")
    from amd.cache import cache as cache_mod
    cache = None
    if cfg["cache"]["enabled"] and not args.no_cache:
        cache = cache_mod.CacheDir(args.cache_dir or cfg["cache"]["dir"])
    snaps, stats, keys = _extract_pair(args, out, c1, cache, cfg["tolerance"]["fingerprint_quantum_mm"], cfg)
    if snaps:
        t_extract = time.time() - t0
        c1.set("PASS" if all(s["errors"] == 0 for s in stats) else "WARN",
               "节点 旧 %d / 新 %d 个，读取出错 %d / %d 处，共用时 %s 秒" % (
                   stats[0]["nodes"], stats[1]["nodes"], stats[0]["errors"], stats[1]["errors"], f(t_extract, 4)))
        for tag, s in zip(("旧", "新"), stats):
            c1.fact("%s: 各类节点 %s；%s" % (tag, json.dumps(s["kinds"], sort_keys=True),
                                       "取自缓存，没有重新读取（下面是当初读取时的各阶段用时）" if s.get("cached") else
                                       "用时 %s 秒；内存峰值%s %s MB；%s" % (
                                           f(s["total_seconds"], 4), "（各进程相加）" if s.get("workers", 1) > 1 else "",
                                           f(s["peak_memory_mb"], 5), _mode_text(s))))
            c1.fact("%s: 各阶段用时（秒%s） %s；壳和平面网格 %s" % (
                tag, "，各进程相加" if s.get("workers", 1) > 1 else "", json.dumps({k: round(v, 1) for k, v in (s.get("timing") or {}).items()}, sort_keys=True),
                json.dumps(s.get("shell_mesh") or {}, sort_keys=True)))
        say("[2/3] 配对并比较 ...")
        t1 = time.time()
        res, rpath, from_cache = None, None, False
        if cache is not None:
            rpath = cache.result_path(cache_mod.result_key(keys[0], keys[1], config.config_hash(cfg),
                                                           "%s|%s" % (cache_mod.ALGO_VERSION, GIT_COMMIT)))
            if cache.lookup(rpath):
                try:
                    res, from_cache = R.DiffResult.load(rpath), True
                    say("      这两个文件用同样的设置比较过，直接用上次的结果")
                except Exception:
                    res = None
        if res is None:
            try:
                res = diff_run.diff_snapshots(snaps[0], snaps[1], cfg, lambda a, b: say("      已比较 %d / %d 对" % (a, b)))
            except Exception as e:
                c2.fail_with(e, "比较过程出错")
        if res is not None:
            if not from_cache:
                res.meta["seconds"]["extract"] = round(t_extract, 3)
                if rpath:
                    try:
                        res.save(cache.prepare(rpath))
                        cache.commit(rpath + ".tmp")
                    except OSError:
                        pass
            res.meta["snapshots"] = list(snaps) if cache is not None or args.keep else []
            res.meta["wires"] = {"old": os.path.abspath(args.old), "new": os.path.abspath(args.new)}
            res.meta["tolerance_mm"] = cfg["tolerance"]["dist_mm"]
            res.save(os.path.join(out, "diff_result.json"))
            cnt, lv = res.counts(), res.meta["pair_levels"]
            paired = sum(lv.values())
            c2.set("PASS", "配对 %d 对（指纹相同 %d，同位置同名 %d，整体移动 %d，按形状 %d）；新增 %d，删除 %d" % (
                paired, lv.get("L1", 0), lv.get("L2", 0), lv.get("LM", 0), lv.get("L3", 0), cnt[R.ADDED], cnt[R.DELETED]))
            c2.fact("按形状配上、但差别太大而拆成“删除 + 新增”的: %d 对" % res.meta.get("split_pairs", 0))
            c2.fact(_l3_table(res.meta.get("l3_stats") or []))
            c2.fact("只统计数量、不比较的对象: %s" % json.dumps(res.meta["count_only"], sort_keys=True))
            sec = res.meta.get("seconds") or {}
            c2.fact("比较结果取自缓存，没有重新计算（当初计算时：配对 %s 秒，快速判定 %s 秒，采样计算 %s 秒，配对加比较共 %s 秒，计算进程 %s 个，读取两个文件共 %s 秒）" % (
                f(sec.get("match", 0.0), 4), f(sec.get("fast", 0.0), 4), f(sec.get("sampled", 0.0), 4), f(sec.get("total", 0.0), 4), res.meta.get("workers", 1),
                f(sec.get("extract", 0.0), 4)) if from_cache else
                    "配对用时 %s 秒；快速判定 %s 秒；采样计算 %s 秒；配对加比较共 %s 秒；计算进程 %s 个" % (
                        f(sec.get("match", 0.0), 4), f(sec.get("fast", 0.0), 4), f(sec.get("sampled", 0.0), 4),
                        f(time.time() - t1, 4), res.meta.get("workers", 1)))
            c3.set("PASS", "  ".join("%s %d" % (R.STATUS_ZH[s], cnt[s]) for s in R.STATUSES))
            c3.fact("待复核 %d；仅属性变化 %d；需要采样计算的 %d 对" % (cnt["NEEDS_REVIEW"], cnt["ATTR_ONLY"], res.meta["sampled_pairs"]))
            flags = {}
            for it in res.items:
                for fl in it.flags:
                    flags[fl] = flags.get(fl, 0) + 1
            c3.fact("附加标记: %s" % json.dumps(flags, sort_keys=True))
            c3.fact(_unconverged_line())
            l3 = [it for it in res.items if "按位置和形状配对" in (it.note or "")]
            c3.fact("按形状配对的 %d 对里: %s" % (len(l3), "  ".join(
                "%s %d" % (R.STATUS_ZH[s], sum(1 for it in l3 if it.status == s)) for s in R.STATUSES if any(it.status == s for it in l3))))
            devs = [it.max_dev for it in res.items if it.max_dev is not None and it.status not in (R.UNCHANGED,)]
            c3.fact("偏差分布（毫米，不含未变化的）: %s" % _histogram(devs, cfg["tolerance"]["dist_mm"]))
            notes = {}
            for it in res.items:
                for part in (it.note or "").split("；"):
                    part = re.sub(r"[0-9.]+", "#", part)
                    if part:
                        notes[part] = notes.get(part, 0) + 1
            for k, v in sorted(notes.items(), key=lambda kv: -kv[1])[:15]:
                c3.fact("备注 %d 处: %s" % (v, k))
            top = sorted((it for it in res.items if it.status in R.MODIFIED_STATUSES), key=lambda it: -(it.max_dev or 0.0))[:20]
            rep.add("偏差最大的 %d 个对象" % len(top), [
                "%s | %s%s | 最大偏差 %s mm | %s" % (it.new_path, R.STATUS_ZH[it.status], (" " + ",".join(it.flags)) if it.flags else "",
                                                 f(it.max_dev if it.max_dev is not None else float("nan"), 5), it.note or "-")
                for it in top])
            review = [it for it in res.items if R.NEEDS_REVIEW in it.flags][:15]
            rep.add("待复核的对象（前 %d 个）" % len(review), [
                "%s | %s | 最大偏差 %s mm | %s" % (it.new_path or it.old_path, R.STATUS_ZH[it.status],
                                               f(it.max_dev if it.max_dev is not None else float("nan"), 5), it.note or "-")
                for it in review])
        if res is not None and not args.no_export:
            _export(args, cfg, rep, res, snaps, out)
        if res is not None:
            _write_reports(args, cfg, rep, res, out)
        if cache is None and not args.keep:
            for p in snaps:
                os.remove(p)
        if cache is not None:
            n = cache_mod.trim(cache.root, float(cfg["cache"].get("max_gb", 20)) * 2.0 ** 30, snaps)
            c1.fact("缓存目录 %s%s" % (cache.root, "；清理了 %d 个旧缓存文件" % n if n else ""))
    paths = rep.write(out, "diff_report")
    say("")
    for line in rep.header_lines():
        say(line)
    say("")
    say("报告: %s" % paths[0])
    say("请用记事本打开它，全选复制，贴回开发会话。")
    return 0


def cmd_export(args):
    """按上一次比较的结果再导出一次（界面的“导出”按钮用它）：不重新读取、不重新比较。"""
    from amd import config
    from amd.diff import result as R
    run_dir = os.path.abspath(args.run_dir)
    out = os.path.abspath(args.out or run_dir)
    os.makedirs(out, exist_ok=True)
    if bootstrap.needs_ascii_copy(out):
        say("输出目录不能含中文或空格：%s" % out)
        return 2
    cfg = config.load(args.config) if args.config else config.from_dict()
    rep = textreport.Report("AMD-EXPORT", "amd %s" % VERSION, GIT_COMMIT, BUILD_TIME, config.config_hash(cfg))
    c0 = rep.check("X01", "读取上一次比较的结果")
    res, selection = None, {}
    try:
        res = R.DiffResult.load(os.path.join(run_dir, "diff_result.json"))
        wires, snaps = res.meta.get("wires") or {}, res.meta.get("snapshots") or []
        args.old, args.new = wires.get("old", ""), wires.get("new", "")
        if args.selection:
            with open(args.selection, "r", encoding="utf-8-sig") as fh:
                selection = json.load(fh)
        missing = [p for p in [args.new] + list(snaps) + ([args.old] if args.deleted_wire else []) if not os.path.isfile(p)]
        if len(snaps) != 2 or not args.new:
            c0.set("FAIL", "上一次比较没有留下快照（可能关掉了缓存），请重新检测")
            res = None
        elif missing:
            c0.set("FAIL", "找不到文件（可能被移动或缓存被清理），请重新检测: %s" % missing[0])
            res = None
        else:
            c0.set("PASS", "对象 %d 个" % len(res.items))
    except Exception as e:
        c0.fail_with(e, "读取出错")
        res = None
    if res is not None:
        _export(args, cfg, rep, res, res.meta["snapshots"], out, selection)
    paths = rep.write(out, "export_report")
    say("")
    for ck in rep.checks:
        say("%s %s %s | %s" % (ck.cid, ck.status, ck.title, ck.summary))
    say("")
    say("报告: %s" % paths[0])
    bad = [ck for ck in rep.checks if ck.status == "FAIL"]
    return 1 if bad else 0


def cmd_diag(args):
    """单个对象的诊断：读上一次比较的结果和快照缓存，生成一小段可以贴回来的文字。"""
    from amd import config
    from amd.app import diag
    run_dir = os.path.abspath(args.run_dir)
    cfg = config.load(args.config) if args.config else config.from_dict()
    rep = textreport.Report("AMD-DIAG", "amd %s" % VERSION, GIT_COMMIT, BUILD_TIME, config.config_hash(cfg))
    rep.header("对象: %s" % args.node)
    try:
        lines, err = diag.run(run_dir, args.node, cfg)
    except Exception as e:
        lines, err = None, "%s: %s" % (type(e).__name__, e)
    rep.add("诊断", lines if lines else [err])
    paths = rep.write(run_dir, "diag_report")
    for line in (lines or [err]):
        say(line)
    say("")
    say("报告: %s" % paths[0])
    return 0 if lines else 2


def main(argv=None):
    import multiprocessing
    multiprocessing.freeze_support()          # 打包成 exe 后，并行计算的子进程从这里进入
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                if os.environ.get("AMD_STDOUT_UTF8") == "1":          # 界面读我们的输出时统一用 UTF-8
                    stream.reconfigure(encoding="utf-8", errors="replace")
                else:
                    stream.reconfigure(errors="replace")
            except Exception:
                pass
    if argv[:1] == ["worker"]:
        return worker_mod.main(argv[1:])
    ap = argparse.ArgumentParser(prog="amd", description="Alias Model Diff")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ec = sub.add_parser("extract-check", help="把一个 .wire 提取两遍并核对（部署机验收用）")
    ec.add_argument("--wire", required=True)
    ec.add_argument("--out", required=True, help="输出目录（纯英文路径）")
    ec.add_argument("--alias-dir", default="auto")
    ec.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    ec.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    ec.add_argument("--keep", action="store_true", help="保留两份快照文件")
    ec.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    sub.add_parser("pool-check", help=argparse.SUPPRESS)
    pc = sub.add_parser("parallel-check", help="测试几个进程同时读同一个 .wire 是否可行、快多少（部署机用）")
    pc.add_argument("--wire", required=True)
    pc.add_argument("--out", required=True, help="输出目录（纯英文路径）")
    pc.add_argument("--workers", default="2,4,8", help="要测试的进程数，逗号分隔")
    pc.add_argument("--alias-dir", default="auto")
    pc.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    pc.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    pc.add_argument("--keep", action="store_true")
    pc.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    dg = sub.add_parser("diag", help="上一次比较里某一个对象的详细诊断")
    dg.add_argument("--run-dir", required=True, help="上一次比较的输出目录")
    dg.add_argument("--node", required=True, help="对象的名称路径（可以只给其中一段，只要能唯一确定）")
    dg.add_argument("--config", default="")
    ex = sub.add_parser("export", help="按上一次比较的结果导出（不重新比较）")
    ex.add_argument("--run-dir", required=True, help="上一次比较的输出目录")
    ex.add_argument("--out", default="", help="导出文件放到哪个目录（纯英文路径），默认就是 --run-dir")
    ex.add_argument("--selection", default="", help="界面生成的选择文件（手动勾选、逐项调整、零件文件、导出选项）")
    ex.add_argument("--config", default="")
    ex.add_argument("--mode", default="", choices=["", "all", "added", "modified", "manual"])
    ex.add_argument("--granularity", default="", choices=["", "surface", "part"])
    ex.add_argument("--deleted-wire", action="store_true")
    ex.add_argument("--color", action="store_true")
    ex.add_argument("--alias-dir", default="auto")
    ex.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    ex.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    ex.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    df = sub.add_parser("diff", help="比较两个版本的 .wire")
    df.add_argument("--old", required=True)
    df.add_argument("--new", required=True)
    df.add_argument("--out", required=True, help="输出目录（纯英文路径）")
    df.add_argument("--tol", default="", help="距离容差（毫米），默认 0.01")
    df.add_argument("--config", default="")
    df.add_argument("--no-export", action="store_true", help="只比较，不导出")
    df.add_argument("--mode", default="", choices=["", "all", "added", "modified"], help="导出模式，默认按配置（all）")
    df.add_argument("--granularity", default="", choices=["", "surface", "part"], help="导出粒度，默认按配置（surface）")
    df.add_argument("--deleted-wire", action="store_true", help="另外导出一个只含“已删除对象”的文件（取自旧文件）")
    df.add_argument("--color", action="store_true", help="给新增（绿）和修改（橙）的对象设置诊断色，仅 Alias 的 Multi Color 可见")
    df.add_argument("--alias-dir", default="auto")
    df.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    df.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    df.add_argument("--keep", action="store_true", help="保留两份快照文件")
    df.add_argument("--no-cache", action="store_true", help="不使用缓存，两个文件都重新读取")
    df.add_argument("--extract-workers", default="", help="每个文件用几个进程同时读取，默认按配置（auto）")
    df.add_argument("--cache-dir", default="", help="缓存目录，默认按配置")
    df.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.cmd == "diag":
        return cmd_diag(args)
    if args.cmd == "export":
        return cmd_export(args)
    if args.cmd == "parallel-check":
        return cmd_parallel_check(args)
    if args.cmd == "pool-check":
        from amd.diff import run as diff_run
        ok = diff_run.pool_check()
        say("POOL OK" if ok else "POOL FAIL")
        return 0 if ok else 1
    return cmd_diff(args) if args.cmd == "diff" else cmd_extract_check(args)


if __name__ == "__main__":
    sys.exit(main())
