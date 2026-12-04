# -*- coding: utf-8 -*-
"""提取工作进程的入口（开发方案第 4 节：界面和计算进程不加载 Alias，由这个子进程去做）。

用法:  python -m amd.alias_io.worker extract --wire 文件.wire --out 快照.amdsnap --work-dir 临时目录
       python -m amd.alias_io.worker export --wire 新文件.wire --plan 计划.json --out 导出.wire --work-dir 临时目录

每个进程只处理一个文件。标准输出每行一个 JSON：
  {"event": "progress", "stage": "open" | "read" | "mesh" | "write", "done": 数量, "total": 数量}
  {"event": "done", "stats": {...}}      成功
  {"event": "error", "message": "..."}   失败（同时退出码为 1）
只用标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from amd.alias_io import bootstrap, extract, prune_export
from amd.cache.cache import file_sha256
from amd.model import store


def peak_memory_mb():
    """本进程的内存峰值（MB）。取不到时返回 0。"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                   "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                   "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return max(pmc.PeakWorkingSetSize, pmc.PeakPagefileUsage) / 2.0 ** 20
            return 0.0
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 2.0 ** 20 if sys.platform == "darwin" else r / 1024.0
    except Exception:
        return 0.0


def _emit(**kw):
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def run_extract(args):
    t0 = time.time()
    work = args.work_dir or os.path.dirname(os.path.abspath(args.out))
    path, copied = bootstrap.safe_input_path(args.wire, work, "input_%d.wire" % os.getpid())
    try:
        shard = None
        if args.shard:
            k, n = (int(x) for x in args.shard.split("/"))
            if not 0 <= k < n:
                raise bootstrap.AliasError("--shard 应该是 k/n，且 0 <= k < n")
            shard = (k, n)
            if os.environ.get("AMD_TEST_FAIL_SHARD") == str(k):          # 测试用：模拟 Alias 拒绝这个进程
                raise bootstrap.AliasError("initialize_universe 返回 31（测试模拟）")
        A = bootstrap.start(args.alias_dir, args.product_key, args.product_version, args.fake_module)
        t_init = time.time() - t0
        _emit(event="progress", stage="open", done=0, total=0)          # 到这里 Alias 已经初始化成功，上级可以启动下一个进程
        bootstrap.open_wire(A, path)
        t_open = time.time() - t0
        meta = {"source": os.path.basename(args.wire), "source_sha256": file_sha256(args.wire),
                "source_bytes": os.path.getsize(args.wire), "unit": "mm"}
        tmp = args.out + ".part"
        with store.SnapshotWriter(tmp, meta) as w:
            stats = extract.extract(A, w, extract.Options(trim_mesh=not args.no_mesh, subdiv_limit=not args.no_limit, shard=shard),
                                    lambda done, total, stage: _emit(event="progress", stage=stage, done=done, total=total))
            stats["open_seconds"] = t_open
            stats["init_seconds"] = t_init
            w.set_meta("stats", stats)
        os.replace(tmp, args.out)
    finally:
        if copied and os.path.exists(path):
            os.remove(path)
    stats["total_seconds"] = time.time() - t0
    stats["peak_memory_mb"] = peak_memory_mb()
    _emit(event="done", stats=stats)
    return 0


def run_export(args):
    """剪枝导出：永远只打开副本，原文件不动；先存到纯英文临时路径，成功后再挪到目标位置。"""
    import shutil
    t0 = time.time()
    with open(args.plan, "r", encoding="utf-8") as f:
        plan = json.load(f)
    kt = lambda s: tuple(int(x) for x in s.split("."))
    keep = {kt(r["key"]): r["path"] for r in plan["keep"]}
    tags = {kt(r["key"]): r["tag"] for r in plan["leaves"] if r.get("tag")}
    if not keep:
        raise bootstrap.AliasError("没有需要导出的对象")
    want = (plan.get("source") or {}).get("source_sha256")
    if want and file_sha256(args.wire) != want:
        raise bootstrap.AliasError("这个文件和生成导出计划时用的不是同一个文件（内容不同）")
    work = args.work_dir or os.path.dirname(os.path.abspath(args.out))
    if bootstrap.needs_ascii_copy(work):
        raise bootstrap.AliasError("临时目录 %s 含有中文或空格，Alias 无法使用。" % work)
    os.makedirs(work, exist_ok=True)
    src = os.path.join(work, "export_in_%d.wire" % os.getpid())
    tmp = os.path.join(work, "export_out_%d.wire" % os.getpid())
    shutil.copyfile(args.wire, src)
    try:
        A = bootstrap.start(args.alias_dir, args.product_key, args.product_version, args.fake_module)
        _emit(event="progress", stage="open", done=0, total=0)
        bootstrap.open_wire(A, src)
        t_open = time.time() - t0
        stats = prune_export.prune(A, keep, tags, plan.get("options") or {},
                                   lambda done, total, stage: _emit(event="progress", stage=stage, done=done, total=total))
        _emit(event="progress", stage="store", done=0, total=0)
        t1 = time.time()
        prune_export.save(A, tmp)
        stats["store_seconds"] = time.time() - t1
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        os.replace(tmp, args.out) if os.path.splitdrive(os.path.abspath(tmp))[0] == os.path.splitdrive(os.path.abspath(args.out))[0] \
            else shutil.move(tmp, args.out)
    finally:
        for p in (src, tmp):
            if os.path.exists(p):
                os.remove(p)
    stats["open_seconds"] = t_open
    stats["output_bytes"] = os.path.getsize(args.out)
    stats["total_seconds"] = time.time() - t0
    stats["peak_memory_mb"] = peak_memory_mb()
    _emit(event="done", stats=stats)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="amd.alias_io.worker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("extract", help="把一个 .wire 文件提取成快照")
    ex.add_argument("--wire", required=True)
    ex.add_argument("--out", required=True)
    ex.add_argument("--work-dir", default="")
    ex.add_argument("--alias-dir", default="auto")
    ex.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    ex.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    ex.add_argument("--no-mesh", action="store_true", help="不做网格面积兜底")
    ex.add_argument("--no-limit", action="store_true", help="不读细分曲面的极限曲面")
    ex.add_argument("--shard", default="", help="k/n：几个进程同时读同一个文件时，本进程读第 k 份（共 n 份）")
    ex.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    xp = sub.add_parser("export", help="按导出计划剪枝并另存")
    xp.add_argument("--wire", required=True)
    xp.add_argument("--plan", required=True)
    xp.add_argument("--out", required=True)
    xp.add_argument("--work-dir", default="")
    xp.add_argument("--alias-dir", default="auto")
    xp.add_argument("--product-key", default=bootstrap.DEFAULT_PRODUCT_KEY)
    xp.add_argument("--product-version", default=bootstrap.DEFAULT_PRODUCT_VERSION)
    xp.add_argument("--fake-module", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return run_export(args) if args.cmd == "export" else run_extract(args)
    except Exception as e:
        _emit(event="error", message="%s" % e if isinstance(e, bootstrap.AliasError) else "%s: %s" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
