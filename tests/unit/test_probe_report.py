# -*- coding: utf-8 -*-
"""报告预算逻辑：每段不超过行数和字节上限，内容不丢、不重复。"""
import random

import pytest

import amd_probe as P


def _body(n, seed=1):
    rng = random.Random(seed)
    body = []
    for i in range(n):
        text = "第%d行 " % i + "".join(rng.choice("abc中文曲面,; ") for _ in range(rng.randint(0, 400)))
        body.append((rng.choice([0, 1, 2, 3, 9]), "T%d" % (i % 4), text))
    return body


HEADER = ["=== 报告 段 {part} ===", "第二行", "第三行"]


def test_clip_line_respects_bytes_and_utf8():
    for text in ("a" * 1000, "中" * 1000, "a中" * 500, "短"):
        out = P.clip_line(text, 230)
        assert len(out.encode("utf-8")) <= 230
        out.encode("utf-8").decode("utf-8")
    assert P.clip_line("x\ny\r\nz") == "x y  z"
    assert P.clip_line("abc") == "abc"


def test_wrap_line_keeps_all_content():
    text = "名单: " + ",".join("AlSurface.method_%d中文" % i for i in range(60))
    parts = P.wrap_line(text, max_parts=50)
    assert len(parts) > 1
    assert all(len(p.encode("utf-8")) <= P.MAX_LINE_BYTES for p in parts)
    assert "".join(p[3:] if i else p for i, p in enumerate(parts)) == text
    assert P.wrap_line("短") == ["短"]
    assert len(P.wrap_line("x" * 5000, max_parts=3)) == 3
    assert P.DEFAULT_MAX_BYTES == 100 * 1024 and P.DEFAULT_MAX_LINES == 0          # 用户 2026-12-02 的决定


@pytest.mark.parametrize("max_lines,max_bytes", [(0, 16384), (200, 16384), (40, 102400), (0, 4096), (25, 3000)])
def test_paginate_budget(max_lines, max_bytes):
    body = _body(300)
    parts = P.paginate(HEADER, body, max_lines, max_bytes)
    assert len(parts) > 1
    seen = []
    for i, lines in enumerate(parts):
        assert not max_lines or len(lines) <= max_lines
        assert sum(len(l.encode("utf-8")) + 2 for l in lines) <= max_bytes      # +2: 按 CRLF 计
        assert lines[0] == "=== 报告 段 %d/%d ===" % (i + 1, len(parts))
        assert lines[1:3] == HEADER[1:]
        tail = 2 if i + 1 < len(parts) else 1
        seen.extend(lines[3:-tail])
        if i + 1 < len(parts):
            assert "未显示" in lines[-2] and "--part %d" % (i + 2) in lines[-1]
        else:
            assert "报告结束" in lines[-1]
    expect = [P.clip_line(t) for _, _, t in sorted(body, key=lambda b: b[0])]
    assert seen == expect          # 不丢、不重复，按优先级稳定排序


def test_paginate_single_part_and_tiny_budget():
    parts = P.paginate(HEADER, [(0, "a", "只有一行")])
    assert len(parts) == 1 and parts[0][0].endswith("1/1 ===") and parts[0][-1].startswith("-- 第 1/1 段")
    assert P.paginate(HEADER, [])[0][-1].startswith("-- 第 1/1 段")
    with pytest.raises(ValueError):
        P.paginate(HEADER, _body(5), max_lines=4)
    assert len(P.paginate(["h%d" % i for i in range(20)], [])[0]) == 9        # 抬头最多 8 行


def test_build_body_order_and_caps():
    checks = [P.Check(cid) for cid in P.CHECK_IDS]
    checks[0].set("PASS", "好")
    checks[1].set("FAIL", "坏")
    for i in range(30):
        checks[1].detail("细节%d" % i)
        checks[1].fact("数据%d" % i)
    checks[2].set("WARN", "疑")           # WARN 但没有细节：不输出细节块
    body = P.build_body(checks, ["[P12 清单]", "  [ ] 1"])
    assert [b for b in body if b[0] == 0][0][2].startswith("[汇总]")
    assert sum(1 for b in body if b[0] == 0) == 16
    assert sum(1 for b in body if b[0] == 1) == 2
    det = [b for b in body if b[0] == 2]
    assert len(det) == 31 and det[0][2] == "[P02 FAIL 细节]"
    assert sum(1 for b in body if b[0] == 3) == 31
    assert sum(1 for b in body if b[0] == 9) == 0
    lines = P.paginate(HEADER, body)[0]
    summary = [l for l in lines if l[:3] in P.CHECK_IDS]
    assert len(summary) == 15 and lines.index(summary[-1]) < lines.index("[P02 FAIL 细节]")


def test_check_worse_and_fmt():
    c = P.Check("P01").set("PASS", "x")
    c.worse("WARN"); c.worse("PASS")
    assert c.status == "WARN"
    c.detail(["a", "b"]); c.detail("c")
    assert c.details == ["a", "b", "c"]
    assert P.fmt(1234.56789) == "1234.57" and P.fmt(1e-12, 3) == "1e-12" and P.fmt(None) == "None" and P.fmt(7) == "7"


def test_short_tb_keeps_innermost_frames():
    def deep(n):
        if n == 0:
            raise ValueError("错了")
        deep(n - 1)
    try:
        deep(20)
    except ValueError as e:
        tb = P.short_tb(e)
    assert tb[0] == "ValueError: 错了" and len(tb) == 2 and tb[1].count("deep") == 5
