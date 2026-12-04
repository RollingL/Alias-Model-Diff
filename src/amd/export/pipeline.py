# -*- coding: utf-8 -*-
"""导出的完整流程（开发方案第 8.3 节）：生成计划 → 导出进程剪枝另存 → 另起进程重新提取 → 核对。

不直接碰 Alias：两个子进程都由调用方给的 run_worker 启动（Alias 一次只允许一个进程使用，所以依次进行）。
"""
from __future__ import annotations

import os
import time

from amd.export import plan as P
from amd.model import store


class ExportOutcome(object):
    def __init__(self):
        self.ok, self.error, self.problems, self.notes = False, "", [], []
        self.plan, self.stats, self.check_stats, self.seconds = None, {}, {}, {}
        self.out_path, self.plan_path = "", ""


def _worker_failed(res):
    rc, last, tail = res
    if rc == 0 and last and last.get("event") == "done":
        return ""
    return (last or {}).get("message") or ("工作进程异常退出（退出码 %s）%s" % (rc, (" " + " | ".join(tail[-3:])) if tail else ""))


def run_plan(run_worker, base_args, wire, plan, out_wire, work_dir, on_event=None, tag="diff"):
    """执行一份导出计划并自检。base_args 是传给工作进程的 Alias 参数（安装目录、许可证等）。"""
    out = ExportOutcome()
    out.plan, out.out_path = plan, out_wire
    if not plan.leaves:
        out.error = "没有需要导出的对象"
        return out
    os.makedirs(work_dir, exist_ok=True)
    out.plan_path = os.path.join(os.path.dirname(os.path.abspath(out_wire)), "export_plan_%s.json" % tag)
    with open(out.plan_path, "w", encoding="utf-8") as f:
        f.write(plan.to_json())
    t0 = time.time()
    res = run_worker(["export"] + base_args + ["--wire", wire, "--plan", out.plan_path, "--out", out_wire,
                                               "--work-dir", work_dir], on_event)
    out.seconds["export"] = time.time() - t0
    out.error = _worker_failed(res)
    if out.error:
        return out
    out.stats = res[1]["stats"]
    if out.stats.get("delete_failed"):
        out.notes.append("有节点删除失败: %s" % out.stats["delete_failed"])
    out.notes += out.stats.get("notes") or []
    snap = os.path.join(work_dir, "export_check_%s.amdsnap" % tag)
    t1 = time.time()
    res = run_worker(["extract"] + base_args + ["--wire", out_wire, "--out", snap, "--work-dir", work_dir], on_event)
    out.seconds["check"] = time.time() - t1
    out.error = _worker_failed(res)
    if out.error:
        out.error = "导出文件已生成，但重新打开核对时失败：" + out.error
        return out
    out.check_stats = res[1]["stats"]
    try:
        exported = store.read_snapshot(snap, with_geometry=False)
        out.problems = P.verify_export(plan, exported, out.notes)
    finally:
        if os.path.exists(snap):
            os.remove(snap)
    out.ok = not out.problems
    return out
