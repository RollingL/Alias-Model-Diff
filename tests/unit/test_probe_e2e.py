# -*- coding: utf-8 -*-
"""用假的 alias_api_om 把探针完整跑一遍：流程不崩溃、报告格式和截断正确。"""
import glob
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PROBE = os.path.join(ROOT, "probes", "amd_probe.py")
FAKE = os.path.join(ROOT, "tests", "fakes", "fake_alias_api_om.py")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


def run(args, env=None):
    r = subprocess.run([sys.executable, PROBE] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=env or ENV, timeout=600)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def read_parts(out):
    parts = []
    for p in sorted(glob.glob(os.path.join(out, "probe_report_part*.txt")),
                    key=lambda s: int(s.rsplit("part", 1)[1][:-4])):
        with open(p, "rb") as f:
            raw = f.read()
        parts.append((raw, raw.decode("utf-8").splitlines()))
    return parts


def statuses(lines):
    return {l[:3]: l.split()[1] for l in lines if l[:1] == "P" and l[1:3].isdigit() and l[3] == " "}


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    d = tmp_path_factory.mktemp("探针 输出")          # 输出目录本身带中文和空格
    wire = str(d / "demo.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "40"]) == 0
    with open(wire, "rb") as f:
        before = f.read()
    out = str(d / "out")
    rc, text = run(["--fake-module", FAKE, "--real-wire", wire, "--out", out])
    with open(wire, "rb") as f:
        assert f.read() == before, "探针不能修改原始文件"
    return rc, text, out, wire


def test_full_run_report(full):
    rc, text, out, _ = full
    assert rc == 0, text
    parts = read_parts(out)
    assert parts
    for raw, lines in parts:
        assert len(raw) <= 100 * 1024
        assert all(len(l.encode("utf-8")) <= 230 for l in lines)
    raw, lines = parts[0]
    assert lines[0].startswith("=== AMD-PROBE 报告 ") and "段 1/%d" % len(parts) in lines[0]
    assert lines.index("[汇总] PASS=通过 WARN=有疑点 FAIL=失败 SKIP=未运行") <= 8          # 抬头不超过 8 行
    st = statuses(lines)
    assert sorted(st) == ["P%02d" % i for i in range(1, 16)]
    assert "FAIL" not in st.values() and "SKIP" not in st.values(), st
    for cid in ("P02", "P03", "P05", "P07", "P08", "P09", "P10", "P11", "P13", "P14", "P15"):
        assert st[cid] == "PASS", (cid, st[cid], text)
    assert st["P12"] == "WARN" and any("[ ] 1." in l for l in lines)        # 人工清单在第一段
    with open(os.path.join(out, "probe_report.txt"), "rb") as f:
        assert f.read() == raw
    assert b"\r\n" in raw          # 记事本友好


def test_repagination_and_part_option(full):
    _, _, out, _ = full
    rc, text = run(["--out", out, "--part", "2", "--max-lines", "40"])
    assert rc == 0 and "段 2/" in text
    parts = read_parts(out)
    assert len(parts) >= 3
    assert all(len(lines) <= 40 for _, lines in parts)
    assert "未显示" in parts[0][1][-2]
    st = statuses(parts[0][1])
    assert len(st) == 15          # 汇总永远在第一段
    rc, text = run(["--out", out, "--part", "99"])
    assert rc == 2
    rc, _ = run(["--out", out, "--part", "1"])          # 恢复默认分段
    assert rc == 0 and len(read_parts(out)) == 1


def test_run_without_real_file_and_with_crash(tmp_path):
    out = str(tmp_path / "out")
    rc, text = run(["--fake-module", FAKE, "--out", out], env=dict(ENV, FAKE_ALIAS_CRASH="subdiv"))
    assert rc == 0, text
    lines = read_parts(out)[0][1]
    st = statuses(lines)
    assert st["P04"] == st["P05"] == st["P06"] == st["P07"] == st["P10"] == "SKIP"
    assert st["P13"] == "WARN" and any("崩溃" in l for l in lines)
    assert st["P03"] == st["P08"] == st["P09"] == st["P11"] == st["P15"] == "PASS"      # 崩溃的一步不影响其余检查


def test_import_failure_and_license_failure(tmp_path):
    out = str(tmp_path / "a")
    rc, text = run(["--alias-dir", str(tmp_path / "nothing"), "--out", out])
    assert rc == 0
    st = statuses(read_parts(out)[0][1])
    assert st["P01"] == "FAIL" and all(st[c] == "SKIP" for c in st if c != "P01")
    out = str(tmp_path / "b")
    rc, text = run(["--fake-module", FAKE, "--product-key", "000A1", "--out", out])
    st = statuses(read_parts(out)[0][1])
    assert rc == 0 and st["P01"] == "WARN" and st["P02"] == "FAIL" and st["P03"] == "SKIP"


def test_missing_real_file_is_reported(tmp_path):
    rc, text = run(["--fake-module", FAKE, "--real-wire", str(tmp_path / "no.wire"), "--out", str(tmp_path / "o")])
    assert rc == 2 and "找不到真实文件" in text


def test_round2_runs_and_reports(tmp_path):
    wire = str(tmp_path / "demo.wire")
    assert subprocess.call([sys.executable, FAKE, wire, "40"]) == 0
    with open(wire, "rb") as f:
        before = f.read()
    out = str(tmp_path / "out")
    rc, text = run(["--fake-module", FAKE, "--real-wire", wire, "--out", out, "--round2",
                    "--product-version", "2027.1.0.F"])
    assert rc == 0, text
    with open(wire, "rb") as f:
        assert f.read() == before
    with open(os.path.join(out, "probe2_report_part1.txt"), "rb") as f:
        raw = f.read()
    assert len(raw) <= 100 * 1024
    rep = raw.decode("utf-8")
    assert "步骤 " not in rep, rep                      # 没有任何一步出错
    assert "exact[e,e+1] = 1" in rep and "repeat_diff = 0" in rep
    assert rep.count("status = {\"Success\": 21}") == 3 and "结束时节点数=49" in rep
    assert not os.path.exists(os.path.join(out, "probe_report_part1.txt"))
