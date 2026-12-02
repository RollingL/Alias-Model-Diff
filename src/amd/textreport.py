# -*- coding: utf-8 -*-
"""回传文本报告：大小预算、按优先级排序、分段（开发方案第 4.1 节）。

部署机上的程序只能靠用户复制粘贴纯文本往回传，所以所有回传报告都走这个模块：
- 每段默认不超过 100 KB，不限行数（2026-12-02 用户决定；原方案是 200 行、16 KB）。
- 内容按优先级排序：抬头 → 各项检查的汇总 → FAIL / WARN 的细节 → 其余数据。
- 放不下时分成多段，每段末尾说明后面还有什么；`--part N` 只是重新取第 N 段，不重新运行。
- 一行太长时在逗号或空格处折行，不丢内容。

只用标准库，兼容 Python 3.9 及以上。探针 probes/amd_probe.py 是单文件程序，里面有一份
同样逻辑的精简实现；这里是正式程序用的版本。
"""
from __future__ import annotations

import json
import math
import os
import time
import traceback

DEFAULT_MAX_BYTES = 100 * 1024
DEFAULT_MAX_LINES = 0            # 0 = 不限行数
MAX_LINE_BYTES = 230
MAX_HEADER_LINES = 8
STATUSES = ("SKIP", "PASS", "WARN", "FAIL")      # 从轻到重

PRIO_SUMMARY = 0
PRIO_ACTION = 1        # 需要用户动手的内容（例如人工检查清单）
PRIO_DETAIL = 2        # FAIL / WARN 的细节
PRIO_DATA = 3
PRIO_EXTRA = 9


def clip_line(text, max_bytes=MAX_LINE_BYTES):
    """把一行截到不超过 max_bytes 个 UTF-8 字节（不切坏多字节字符），换行符换成空格。"""
    text = str(text).replace("\r", " ").replace("\n", " ")
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[: max_bytes - 3]
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    if cut and cut[-1] >= 0xC0:
        cut = cut[:-1]
    return cut.decode("utf-8", "ignore") + "…"


def wrap_line(text, max_bytes=MAX_LINE_BYTES - 6, max_parts=40):
    """把很长的一行在逗号、分号或空格处拆成几行（后续行以 "  ~" 开头），不丢内容。"""
    text = str(text).replace("\r", " ").replace("\n", " ")
    out = []
    while len(text.encode("utf-8")) > max_bytes and len(out) < max_parts - 1:
        n = len(clip_line(text, max_bytes)) - 1
        cut = max(text.rfind(",", 0, n), text.rfind(" ", 0, n), text.rfind(";", 0, n))
        if cut < n // 2:
            cut = n - 1
        out.append(text[: cut + 1])
        text = "  ~" + text[cut + 1:]
    out.append(text)
    return out


def fmt(x, sig=6):
    """数值保留 sig 位有效数字（默认 6 位）；其它类型原样转成字符串。"""
    if isinstance(x, bool) or x is None or isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return str(x)
        return "%.*g" % (sig, x)
    return str(x)


def fmt_seq(xs, sig=6, limit=20):
    """一串数值；超过 limit 个时只给首尾和长度（开发方案第 10.6 节）。"""
    xs = list(xs)
    if len(xs) <= limit:
        return "[" + ",".join(fmt(x, sig) for x in xs) + "]"
    h = limit // 2
    return "[%s, …, %s](共%d个)" % (",".join(fmt(x, sig) for x in xs[:h]), ",".join(fmt(x, sig) for x in xs[-h:]), len(xs))


def short_tb(exc, limit=5):
    """异常堆栈只保留最内层 limit 帧，压缩成两行。"""
    frames = traceback.extract_tb(exc.__traceback__)[-limit:]
    where = ["%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in frames]
    return [("%s: %s" % (type(exc).__name__, exc))[:300], "  @ " + " < ".join(reversed(where))]


def _nbytes(line):
    return len(line.encode("utf-8")) + 2          # 报告文件用 CRLF 换行


def paginate(header, body, max_bytes=DEFAULT_MAX_BYTES, max_lines=DEFAULT_MAX_LINES, part_file="report_part%d.txt"):
    """把报告分成若干段。

    header: 抬头行（每段都重复，最多 8 行；其中的 {part} 会被替换成 "1/3"）。
    body:   [(优先级, 标签, 文本行)]，优先级数字小的排前面，同级保持原顺序。
    返回:   段的列表，每段是行的列表。每一行正文恰好出现一次。
    """
    header = [clip_line(h) for h in header][:MAX_HEADER_LINES]
    items = sorted(enumerate(body), key=lambda t: (t[1][0], t[0]))
    lines = [(tag, clip_line(text)) for _, (_, tag, text) in items]
    room_bytes = max_bytes - sum(_nbytes(h) for h in header) - 24 - 2 * (MAX_LINE_BYTES + 2)
    room_lines = max_lines - len(header) - 2 if max_lines and max_lines > 0 else float("inf")
    if room_lines < 1 or room_bytes < MAX_LINE_BYTES:
        raise ValueError("报告预算太小，放不下抬头")
    pages, cur, used = [], [], 0
    for tag, text in lines:
        nb = _nbytes(text)
        if cur and (len(cur) + 1 > room_lines or used + nb > room_bytes):
            pages.append(cur)
            cur, used = [], 0
        cur.append((tag, text))
        used += nb
    pages.append(cur)
    total, out = len(pages), []
    for i, page in enumerate(pages):
        part = [h.replace("{part}", "%d/%d" % (i + 1, total)) for h in header]
        part.extend(text for _, text in page)
        if i + 1 < total:
            rest = {}
            for later in pages[i + 1:]:
                for tag, _ in later:
                    rest[tag] = rest.get(tag, 0) + 1
            what = " ".join("%s:%d行" % kv for kv in rest.items())
            part.append(clip_line("-- 第 %d/%d 段到此为止。未显示: %s" % (i + 1, total, what)))
            part.append(clip_line("-- 需要更多内容时把 %s 贴回（或运行 --part %d）" % (part_file % (i + 2), i + 2)))
        else:
            part.append("-- 第 %d/%d 段，报告结束 --" % (i + 1, total))
        out.append(part)
    return out


class Check(object):
    """一项检查的结论。status 是 PASS / WARN / FAIL / SKIP 之一。"""

    def __init__(self, cid, title=""):
        self.cid, self.title = cid, title
        self.status, self.summary = "SKIP", "未运行"
        self.facts, self.details = [], []

    def set(self, status, summary):
        if status not in STATUSES:
            raise ValueError("未知状态 %r" % (status,))
        self.status, self.summary = status, str(summary)
        return self

    def worse(self, status):
        """状态只会变重，不会变轻。"""
        if STATUSES.index(status) > STATUSES.index(self.status):
            self.status = status
        return self

    def fact(self, text):
        self.facts.append(str(text))
        return self

    def detail(self, text):
        if isinstance(text, (list, tuple)):
            self.details.extend(str(t) for t in text)
        else:
            self.details.append(str(text))
        return self

    def fail_with(self, exc, what=""):
        """把一个异常记成 FAIL，堆栈只留最内层 5 帧。"""
        self.worse("FAIL")
        tb = short_tb(exc)
        self.detail([(what + ": " if what else "") + tb[0]] + tb[1:])
        return self


class Report(object):
    """一份回传报告。用法:

        rep = Report("AMD-SELFTEST", program="amd 0.1.0", commit="abc123", built="2026-12-02")
        rep.header("Python 3.11 | Windows 11 | 内存 64GB")
        c = rep.check("S01", "原样另存").set("PASS", "全部 UNCHANGED")
        rep.add("偏差最大的对象", ["a/b/c GEOMETRY_MODIFIED 1.25"], priority=PRIO_DATA)
        paths = rep.write(out_dir)
    """

    def __init__(self, kind, program="", commit="", built="", config_hash="", report_id=None):
        self.kind = kind
        self.report_id = report_id or "R-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), (config_hash or "0000")[:4])
        self._header = ["程序 %s 提交 %s 构建 %s 配置 %s" % (program or "?", commit or "?", built or "-", config_hash or "-")]
        self.checks = []
        self._blocks = []

    # ---- 填内容 ----
    def header(self, line):
        self._header.append(str(line))
        return self

    def check(self, cid, title=""):
        c = Check(cid, title)
        self.checks.append(c)
        return c

    def add(self, title, lines, priority=PRIO_DATA, tag=None):
        """加一块自由内容：一个标题行加若干行。"""
        self._blocks.append((priority, tag or title, title, [str(l) for l in lines]))
        return self

    # ---- 生成 ----
    def counts(self):
        return {s: sum(1 for c in self.checks if c.status == s) for s in ("PASS", "WARN", "FAIL", "SKIP")}

    def header_lines(self):
        head = ["=== %s 报告 %s 段 {part} ===" % (self.kind, self.report_id)] + self._header
        if self.checks:
            n = self.counts()
            head = head[: MAX_HEADER_LINES - 1]
            head.append("结果: PASS %d  WARN %d  FAIL %d  SKIP %d  (共 %d 项，生成于 %s)" % (
                n["PASS"], n["WARN"], n["FAIL"], n["SKIP"], len(self.checks), time.strftime("%Y-%m-%d %H:%M")))
        return head[:MAX_HEADER_LINES]

    def body(self, detail_cap=30, facts_cap=40):
        body = []
        if self.checks:
            body.append((PRIO_SUMMARY, "汇总", "[汇总] PASS=通过 WARN=有疑点 FAIL=失败 SKIP=未运行"))
            for c in self.checks:
                body.append((PRIO_SUMMARY, "汇总", "%s %-4s %s | %s" % (c.cid, c.status, c.title, c.summary)))
        for c in self.checks:
            if c.status in ("FAIL", "WARN") and c.details:
                tag = c.cid + "细节"
                body.append((PRIO_DETAIL, tag, "[%s %s 细节]" % (c.cid, c.status)))
                for i, d in enumerate(c.details):
                    prio = PRIO_DETAIL if i < detail_cap else PRIO_EXTRA
                    body.extend((prio, tag, w) for w in wrap_line("  " + d))
        for c in self.checks:
            if c.facts:
                tag = c.cid + "数据"
                body.append((PRIO_DATA, tag, "[%s %s]" % (c.cid, c.title)))
                for i, f in enumerate(c.facts):
                    prio = PRIO_DATA if i < facts_cap else PRIO_EXTRA
                    body.extend((prio, tag, w) for w in wrap_line("  " + f))
        for prio, tag, title, lines in self._blocks:
            body.append((prio, tag, "[%s]" % title))
            for l in lines:
                body.extend((prio, tag, w) for w in wrap_line("  " + l))
        return body

    def render(self, max_bytes=DEFAULT_MAX_BYTES, max_lines=DEFAULT_MAX_LINES, basename="report"):
        return paginate(self.header_lines(), self.body(), max_bytes, max_lines, basename + "_part%d.txt")

    def write(self, out_dir, basename="report", max_bytes=DEFAULT_MAX_BYTES, max_lines=DEFAULT_MAX_LINES):
        """写出 <basename>_partN.txt（CRLF，UTF-8）和 <basename>_lines.json（供 --part 重新分段）。返回各段路径。"""
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, basename + "_lines.json"), "w", encoding="utf-8") as f:
            json.dump({"header": self.header_lines(), "body": self.body()}, f, ensure_ascii=False)
        return write_parts(out_dir, basename, self.render(max_bytes, max_lines, basename))


def write_parts(out_dir, basename, parts):
    paths = []
    for i, lines in enumerate(parts):
        p = os.path.join(out_dir, "%s_part%d.txt" % (basename, i + 1))
        with open(p, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(lines) + "\n")
        paths.append(p)
    n = len(parts) + 1
    while os.path.exists(os.path.join(out_dir, "%s_part%d.txt" % (basename, n))):      # 清掉上一次多出来的段
        os.remove(os.path.join(out_dir, "%s_part%d.txt" % (basename, n)))
        n += 1
    return paths


def reload_parts(out_dir, basename="report", max_bytes=DEFAULT_MAX_BYTES, max_lines=DEFAULT_MAX_LINES):
    """`--part N` 用：从上一次保存的内容重新分段，不重新运行。没有保存的内容时返回 None。"""
    saved = os.path.join(out_dir, basename + "_lines.json")
    if not os.path.isfile(saved):
        return None
    with open(saved, "r", encoding="utf-8") as f:
        s = json.load(f)
    parts = paginate(s["header"], [tuple(b) for b in s["body"]], max_bytes, max_lines, basename + "_part%d.txt")
    write_parts(out_dir, basename, parts)
    return parts
