# -*- coding: utf-8 -*-
import os
import random

import pytest

from amd import textreport as T


def test_defaults_follow_user_decision():
    assert T.DEFAULT_MAX_BYTES == 100 * 1024 and T.DEFAULT_MAX_LINES == 0


def test_clip_wrap_fmt():
    assert len(T.clip_line("中" * 500).encode("utf-8")) <= T.MAX_LINE_BYTES
    text = "名单: " + ",".join("节点%d" % i for i in range(300))
    parts = T.wrap_line(text)
    assert "".join(p[3:] if i else p for i, p in enumerate(parts)) == text
    assert all(len(p.encode("utf-8")) <= T.MAX_LINE_BYTES for p in parts)
    assert T.fmt(0.123456789) == "0.123457" and T.fmt(True) == "True" and T.fmt(float("nan")) == "nan"
    assert T.fmt_seq(range(5)) == "[0,1,2,3,4]"
    assert T.fmt_seq([float(i) for i in range(100)], limit=4) == "[0,1, …, 98,99](共100个)"


@pytest.mark.parametrize("max_bytes,max_lines", [(100 * 1024, 0), (4096, 0), (100 * 1024, 30), (3000, 20)])
def test_paginate_budget_and_completeness(max_bytes, max_lines):
    rng = random.Random(3)
    body = [(rng.choice([0, 2, 3, 9]), "T%d" % (i % 3), "行%d " % i + "数据," * rng.randint(0, 80)) for i in range(400)]
    parts = T.paginate(["=== X 段 {part} ===", "h2"], body, max_bytes, max_lines)
    seen = []
    for i, lines in enumerate(parts):
        assert sum(len(l.encode("utf-8")) + 2 for l in lines) <= max_bytes
        assert not max_lines or len(lines) <= max_lines
        assert lines[0] == "=== X 段 %d/%d ===" % (i + 1, len(parts))
        seen.extend(lines[2:-2] if i + 1 < len(parts) else lines[2:-1])
    assert seen == [T.clip_line(t) for _, _, t in sorted(body, key=lambda b: b[0])]
    if max_bytes == 100 * 1024 and not max_lines:
        assert len(parts) == 1          # 默认上限下，这种规模的报告一段就够


def test_report_end_to_end(tmp_path):
    rep = T.Report("AMD-SELFTEST", program="amd 0.1", commit="abc", built="today", config_hash="1234abcd")
    rep.header("Python 3.11 | 内存 64GB")
    rep.check("S01", "原样另存").set("PASS", "全部 UNCHANGED").fact("曲面 20 张")
    c = rep.check("S05", "移动控制点").set("PASS", "x")
    try:
        raise RuntimeError("坏了")
    except RuntimeError as e:
        c.fail_with(e, "计算偏差")
    rep.check("S09", "新增").set("WARN", "有疑点")
    rep.add("偏差最大的对象", ["a/b GEOMETRY_MODIFIED 1.25"])
    assert rep.counts() == {"PASS": 1, "WARN": 1, "FAIL": 1, "SKIP": 0}
    paths = rep.write(str(tmp_path), "selftest")
    raw = open(paths[0], "rb").read()
    lines = raw.decode("utf-8").splitlines()
    assert b"\r\n" in raw and len(paths) == 1
    assert lines[0].startswith("=== AMD-SELFTEST 报告 R-") and lines[0].endswith("段 1/1 ===")
    assert lines.index("[汇总] PASS=通过 WARN=有疑点 FAIL=失败 SKIP=未运行") <= T.MAX_HEADER_LINES
    assert "S05 FAIL 移动控制点 | x" in lines
    i = lines.index("[S05 FAIL 细节]")
    assert lines[i + 1] == "  计算偏差: RuntimeError: 坏了" and "test_textreport.py" in lines[i + 2]
    assert i < lines.index("[S01 原样另存]") < lines.index("[偏差最大的对象]")
    assert "[S09 WARN 细节]" not in lines          # 没有细节就不输出空块
    parts = T.reload_parts(str(tmp_path), "selftest", max_bytes=100 * 1024, max_lines=12)
    assert len(parts) > 1 and os.path.isfile(str(tmp_path / "selftest_part2.txt"))
    assert len(T.reload_parts(str(tmp_path), "selftest")) == 1 and not os.path.exists(str(tmp_path / "selftest_part2.txt"))
    assert T.reload_parts(str(tmp_path), "nothing") is None


def test_check_rules():
    c = T.Check("X").set("WARN", "a").worse("PASS")
    assert c.status == "WARN"
    with pytest.raises(ValueError):
        c.set("OK", "b")
    with pytest.raises(ValueError):
        T.paginate(["h"] * 3, [(0, "a", "b")], max_bytes=300)
