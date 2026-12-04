# -*- coding: utf-8 -*-
"""读取 .wire 的调度：几个进程同时读（开发方案第 4.4 节，v1.11）。

Alias 的限制（部署机实测）：两个进程**同时初始化**时第二个会被拒绝（状态码 31）。所以这里让进程错开启动：
前一个初始化成功以后才启动下一个。一个文件可以分成 n 份由 n 个进程同时读，几个文件也可以同时读。

如果 Alias 连“错开启动”也不允许（任何一个进程失败），就自动退回最稳妥的做法：等所有进程结束后，
一个文件接一个文件、每个文件一个进程地重读。调用方不需要关心走的是哪条路，结果里会写明。
"""
from __future__ import annotations

import os
import threading
import time

from amd.model import store

MAX_WORKERS = 8
SMALL_FILE_MB = 20.0             # 比这还小的文件不值得分片


def plan_workers(sizes_mb, setting="auto", max_memory_gb=45.0, cpu=None):
    """每个文件用几个进程。sizes_mb：这次要读的各个文件的大小。setting 是配置 performance.extract_workers。
    auto：按内存和 CPU 估算——每个进程都要把整个文件装进内存，实测约为文件大小的 9–11 倍。"""
    if not sizes_mb:
        return []
    if setting != "auto":
        return [max(1, int(setting))] * len(sizes_mb)
    cpu = cpu or os.cpu_count() or 2
    per_file_cpu = max(1, (cpu - 1) // len(sizes_mb))
    need = sum(0.3 + 11.0 * mb / 1024.0 for mb in sizes_mb)            # 每个文件各开一个进程时的内存（GB）
    by_mem = max(1, int(max_memory_gb / need)) if need > 0 else MAX_WORKERS
    return [1 if mb < SMALL_FILE_MB else max(1, min(MAX_WORKERS, per_file_cpu, by_mem)) for mb in sizes_mb]


def merge_stats(parts, wall):
    """把各个进程的统计合成一份。数量相加；timing 是各进程用时之和（不是实际等待的时间，实际时间见 wall_seconds）。"""
    out = dict(parts[0])
    out["kinds"] = dict(parts[0]["kinds"])                    # 每个进程都走了整棵树，节点种类统计都一样
    out["nodes"] = parts[0]["nodes"]
    for k in ("trimmed", "errors"):
        out[k] = sum(p.get(k, 0) for p in parts)
    out["written"] = sum(p.get("written", 0) for p in parts)
    out["notes"], out["unsupported"] = {}, {}
    out["shell_mesh"] = {"nodes": 0, "verts": 0, "tris": 0}
    out["timing"] = {}
    for p in parts:
        out["notes"].update(p.get("notes") or {})
        for k, v in (p.get("unsupported") or {}).items():
            out["unsupported"][k] = out["unsupported"].get(k, 0) + v
        for k, v in (p.get("shell_mesh") or {}).items():
            out["shell_mesh"][k] = out["shell_mesh"].get(k, 0) + v
        for k, v in (p.get("timing") or {}).items():
            out["timing"][k] = out["timing"].get(k, 0.0) + v
    out["open_seconds"] = max(p.get("open_seconds", 0.0) for p in parts)
    out["seconds"] = max(p.get("seconds", 0.0) for p in parts)
    out["peak_memory_mb"] = sum(p.get("peak_memory_mb", 0.0) for p in parts)
    out["total_seconds"] = out["wall_seconds"] = wall
    out["workers"] = len(parts)
    out["shards"] = [[round(p.get("init_seconds", 0.0), 2), round(p.get("open_seconds", 0.0), 2), round(p.get("total_seconds", 0.0), 2),
                      p.get("written", 0)] for p in parts]          # 每个进程：初始化完成、打开完成、总用时（秒），写出的节点数
    return out


class Job(object):
    """一个要读的文件。"""

    def __init__(self, tag, wire, out, workers=1):
        self.tag, self.wire, self.out, self.workers = tag, wire, out, max(1, int(workers))
        self.ok, self.stats, self.error, self.tail, self.rc = False, None, "", [], None
        self.mode = ""                     # parallel / serial / serial-fallback
        self.parallel_error = ""           # 并行那一次失败的原因（退回单进程后保留下来写进报告）


class _Shard(object):
    def __init__(self, job, k):
        self.job, self.k = job, k
        self.path = job.out if job.workers == 1 else "%s.shard%d" % (job.out, k)
        self.ready, self.done = threading.Event(), threading.Event()
        self.rc, self.last, self.tail, self.proc, self.killed = None, None, [], None, False


def _cleanup(paths):
    for p in paths:
        for q in (p, p + ".part", p + "-journal", p + ".part-journal"):
            try:
                if os.path.exists(q):
                    os.remove(q)
            except OSError:
                pass


def _failure(sh):
    msg = (sh.last or {}).get("message") or "工作进程没有给出错误说明，可能是 Alias 库内部崩溃"
    return "%s（退出码 %s）" % (msg, sh.rc)


def run_parallel(run_worker, base, jobs, tmp_dir, on_event=None, stagger_timeout=600.0):
    """把 jobs 里的文件同时读出来，进程错开启动。全部成功返回 True；否则把已启动的进程都结束掉、清掉半成品，返回 False，
    各 job.parallel_error 里是原因。成功时 job.ok / job.stats 已填好，分片也已经拼成 job.out。"""
    t0 = time.time()
    shards = [_Shard(j, k) for j in jobs for k in range(j.workers)]
    shards.sort(key=lambda s: s.k)                        # 先让每个文件都有一个进程跑起来，再逐步加
    failed = threading.Event()

    def work(sh):
        args = base + ["--work-dir", tmp_dir, "--wire", sh.job.wire, "--out", sh.path]
        if sh.job.workers > 1:
            args += ["--shard", "%d/%d" % (sh.k, sh.job.workers)]

        def ev(e):
            if e.get("stage") == "open":
                sh.ready.set()
            if on_event:
                on_event(sh.job, sh.k, e)
        try:
            sh.rc, sh.last, sh.tail = run_worker(args, ev, on_start=lambda p: setattr(sh, "proc", p))
        except Exception as e:                            # 启动不了进程之类
            sh.rc, sh.last = -1, {"event": "error", "message": "%s: %s" % (type(e).__name__, e)}
        if sh.rc != 0 or not sh.last or sh.last.get("event") != "done":
            failed.set()
        sh.done.set()
        sh.ready.set()

    threads = []
    for sh in shards:
        if failed.is_set():
            break
        t = threading.Thread(target=work, args=(sh,), daemon=True)
        t.start()
        threads.append((t, sh))
        sh.ready.wait(stagger_timeout)                    # 等它初始化成功（或失败）再启动下一个
    while any(t.is_alive() for t, _ in threads):
        if failed.is_set():                               # 有一个失败：其余的不用等了
            for _, sh in threads:
                if sh.proc is not None and not sh.done.is_set():
                    sh.killed = True
                    try:
                        sh.proc.kill()
                    except OSError:
                        pass
        time.sleep(0.05)
    started = [sh for _, sh in threads]
    if failed.is_set() or len(started) != len(shards):
        bad = [sh for sh in started if not sh.killed and (sh.rc != 0 or not sh.last or sh.last.get("event") != "done")]
        why = "；".join("%s第 %d 个进程: %s" % (sh.job.tag, sh.k + 1, _failure(sh)) for sh in bad[:3]) or "没有全部启动"
        for j in jobs:
            j.parallel_error = why
        _cleanup([sh.path for sh in shards])
        return False
    for j in jobs:
        mine = [sh for sh in shards if sh.job is j]
        parts = [sh.last["stats"] for sh in mine]
        wall = time.time() - t0
        if j.workers > 1:
            try:
                meta = {k: v for k, v in store.read_meta(mine[0].path).items() if k not in ("schema_version", "node_count", "stats")}
                tm = time.time()
                n = store.merge_shards([sh.path for sh in mine], j.out + ".part", meta)
                if n != parts[0]["nodes"]:
                    raise ValueError("拼起来有 %d 个节点，应该是 %d 个" % (n, parts[0]["nodes"]))
                stats = merge_stats(parts, wall)
                stats["merge_seconds"] = time.time() - tm
                w = store.sqlite3.connect(j.out + ".part")
                w.execute("INSERT OR REPLACE INTO meta VALUES ('stats', ?)", (store.json.dumps(stats, ensure_ascii=False),))
                w.commit()
                w.close()
                os.replace(j.out + ".part", j.out)
            except Exception as e:
                for x in jobs:
                    x.parallel_error = "分片拼接失败：%s: %s" % (type(e).__name__, e)
                _cleanup([sh.path for sh in shards] + [x.out for x in jobs])
                return False
            finally:
                _cleanup([sh.path for sh in mine])
        else:
            stats = dict(parts[0])
            stats["workers"], stats["wall_seconds"] = 1, wall
        j.ok, j.stats, j.mode = True, stats, "parallel"
    return True


def run_serial(run_worker, base, job, tmp_dir, on_event=None):
    """一个进程读一个文件（最稳妥的做法）。"""
    ev = (lambda e: on_event(job, 0, e)) if on_event else None
    job.rc, last, job.tail = run_worker(base + ["--work-dir", tmp_dir, "--wire", job.wire, "--out", job.out], ev)
    if job.rc == 0 and last and last.get("event") == "done":
        job.ok, job.stats = True, dict(last["stats"])
        job.stats["workers"] = 1
    else:
        job.ok, job.error = False, (last or {}).get("message") or "工作进程没有给出错误说明，可能是 Alias 库内部崩溃"
        _cleanup([job.out])
    return job.ok


def extract_files(run_worker, base, jobs, tmp_dir, on_event=None, say=None):
    """读取 jobs 里的全部文件。先试并行；不行就一个接一个地读。返回是否全部成功。"""
    say = say or (lambda text: None)
    os.makedirs(tmp_dir, exist_ok=True)
    if not jobs:
        return True
    total = sum(j.workers for j in jobs)
    if total > 1:
        say("      用 %d 个进程同时读取（%s）" % (total, "，".join("%s文件 %d 个" % (j.tag, j.workers) for j in jobs)))
        if run_parallel(run_worker, base, jobs, tmp_dir, on_event):
            return True
        say("      同时读取没有成功，改为一个接一个地读：%s" % jobs[0].parallel_error[:200])
    for j in jobs:
        j.mode = "serial-fallback" if total > 1 else "serial"
        if not run_serial(run_worker, base, j, tmp_dir, on_event):
            return False
    return True
