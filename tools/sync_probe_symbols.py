#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 docs/api_notes.md 里登记的 API 符号同步进 probes/amd_probe.py。

用法:
    python tools/sync_probe_symbols.py           # 改写 amd_probe.py 里的 API_SYMBOLS 块
    python tools/sync_probe_symbols.py --check   # 只检查是否一致，不一致时退出码为 1

api_notes.md 是唯一的来源；amd_probe.py 里的清单不要手改。
"""
from __future__ import annotations

import os
import pprint
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTES = os.path.join(ROOT, "docs", "api_notes.md")
PROBE = os.path.join(ROOT, "probes", "amd_probe.py")
BEGIN = "# >>> API_SYMBOLS"
END = "# <<< API_SYMBOLS"
LEVELS = ("必需", "可选", "探测")


def split_top(text, sep=","):
    """按顶层的分隔符切开（括号里的不切）。"""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts


def parse_variants(sig):
    """`(a, b=1) -> int / () -> int` -> [("a", "b"), ()]。不是调用签名时返回 None。"""
    sig = sig.strip()
    if not sig.startswith("("):
        return None
    out = []
    for one in sig.split(" / "):
        one = one.strip()
        if not one.startswith("("):
            return None
        depth, end = 0, -1
        for i, ch in enumerate(one):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end < 0:
            return None
        inner = one[1:end]
        names = [p.split(":")[0].split("=")[0].strip() for p in split_top(inner)]
        out.append(tuple(n for n in names if n))
    return out


def parse_notes(text):
    symbols = []
    seen = set()
    row = re.compile(r"^\|\s*`([A-Za-z_][\w.]*)`\s*\|\s*(.*?)\s*\|\s*(%s)\s*\|" % "|".join(LEVELS))
    for line in text.splitlines():
        m = row.match(line)
        if not m:
            continue
        sym, sig, level = m.group(1), m.group(2).strip().strip("`"), m.group(3)
        if sym in seen:
            raise SystemExit("api_notes.md 里符号重复登记: %s" % sym)
        seen.add(sym)
        symbols.append((sym, level, parse_variants(sig)))
    blocks = {}
    for m in re.finditer(r"```text (doc-[\w-]+)(?: (\w+))?\n(.*?)```", text, re.S):
        kind, arg, body = m.group(1), m.group(2), m.group(3).split()
        if kind == "doc-members":
            blocks.setdefault(kind, {})[arg] = body
        else:
            blocks[kind] = body
    return symbols, blocks.get("doc-module-functions", []), blocks.get("doc-classes", []), blocks.get("doc-members", {})


def render(symbols, funcs, classes, members):
    def wrap(name, value):
        return "%s = %s" % (name, pprint.pformat(value, width=110, compact=True))

    lines = [BEGIN + " (由 tools/sync_probe_symbols.py 根据 docs/api_notes.md 生成，不要手改)",
             "API_SYMBOLS = ["]
    for sym, level, variants in symbols:
        lines.append("    (%r, %r, %r)," % (sym, level, variants))
    lines.append("]")
    lines.append(wrap("DOC_MODULE_FUNCTIONS", funcs))
    lines.append(wrap("DOC_CLASSES", classes))
    lines.append(wrap("DOC_MEMBERS", members))
    lines.append(END)
    return "\n".join(lines)


def expected_probe_text():
    with open(NOTES, "r", encoding="utf-8") as f:
        notes = f.read()
    with open(PROBE, "r", encoding="utf-8") as f:
        probe = f.read()
    a, b = probe.index(BEGIN), probe.index(END) + len(END)
    block = render(*parse_notes(notes))
    return probe, probe[:a] + block + probe[b:]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):      # 英文版 Windows 的控制台打印不了中文时不要崩溃
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    old, new = expected_probe_text()
    if "--check" in argv:
        if old != new:
            print("amd_probe.py 的符号清单与 docs/api_notes.md 不一致，请运行 python tools/sync_probe_symbols.py")
            return 1
        print("一致")
        return 0
    if old != new:
        with open(PROBE, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
        print("已更新 probes/amd_probe.py")
    else:
        print("无需更新")
    return 0


if __name__ == "__main__":
    sys.exit(main())
