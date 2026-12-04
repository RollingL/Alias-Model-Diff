# -*- coding: utf-8 -*-
"""几个进程同时读取同一个文件（假的 Alias 模块）：结果必须和单进程逐个节点相同；Alias 拒绝时自动退回单进程。"""
import json
import os
import subprocess
import sys

import pytest

from amd.app import cli, extracting
from amd.model import store

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(os.path.dirname(HERE), "fakes", "fake_alias_api_om.py")
BASE = ["extract", "--fake-module", FAKE, "--product-version", "2027.1.0.F"]


@pytest.fixture()
def wire(tmp_path):
    p = str(tmp_path / "m.wire")
    subprocess.check_call([sys.executable, FAKE, p, "61"])
    return p


def _nodes(path):
    return list(store.iter_nodes(path))


def test_plan_workers():
    assert extracting.plan_workers([], "auto") == []
    assert extracting.plan_workers([150.0, 86.0], "auto", 45, cpu=128) == [8, 8]
    assert extracting.plan_workers([416.0, 400.0], "auto", 45, cpu=128) == [4, 4]            # 内存不够开 8 个
    assert extracting.plan_workers([150.0, 86.0], "auto", 45, cpu=4) == [1, 1]
    assert extracting.plan_workers([150.0, 0.5], "auto", 45, cpu=128) == [8, 1]              # 小文件不分片
    assert extracting.plan_workers([150.0], 3) == [3]


@pytest.mark.parametrize("n", [2, 5])
def test_shards_merge_to_exactly_the_serial_snapshot(wire, tmp_path, n):
    a, b = extracting.Job("", wire, str(tmp_path / "a.snap"), 1), extracting.Job("", wire, str(tmp_path / "b.snap"), n)
    assert extracting.extract_files(cli.run_worker, BASE, [a], str(tmp_path / "t"))
    assert extracting.extract_files(cli.run_worker, BASE, [b], str(tmp_path / "t"))
    assert a.mode == "serial" and b.mode == "parallel" and b.stats["workers"] == n
    A, B = _nodes(a.out), _nodes(b.out)
    assert len(A) > 60 and A == B
    assert store.read_meta(b.out)["node_count"] == len(A) and store.read_meta(b.out)["stats"]["nodes"] == len(A)
    assert sum(s[3] for s in b.stats["shards"]) == len(A) == b.stats["written"]
    assert b.stats["kinds"] == a.stats["kinds"] and b.stats["errors"] == 0
    assert sorted(os.listdir(str(tmp_path))) == ["a.snap", "b.snap", "m.wire", "t"]          # 分片和半成品都清掉了
    assert os.listdir(str(tmp_path / "t")) == []


def test_falls_back_to_one_process_when_alias_refuses(wire, tmp_path, monkeypatch):
    ref = extracting.Job("", wire, str(tmp_path / "a.snap"), 1)
    assert extracting.extract_files(cli.run_worker, BASE, [ref], str(tmp_path / "t"))
    monkeypatch.setenv("AMD_TEST_FAIL_SHARD", "1")
    said = []
    j1, j2 = extracting.Job("旧", wire, str(tmp_path / "b.snap"), 3), extracting.Job("新", wire, str(tmp_path / "c.snap"), 2)
    assert extracting.extract_files(cli.run_worker, BASE, [j1, j2], str(tmp_path / "t"), say=said.append)
    assert j1.mode == j2.mode == "serial-fallback" and "31" in j1.parallel_error and "改为一个接一个" in said[-1]
    assert _nodes(j1.out) == _nodes(j2.out) == _nodes(ref.out)
    assert sorted(os.listdir(str(tmp_path))) == ["a.snap", "b.snap", "c.snap", "m.wire", "t"]


def test_diff_gives_the_same_result_with_parallel_extraction(wire, tmp_path):
    old = str(tmp_path / "old.wire")
    subprocess.check_call([sys.executable, FAKE, old, "50"])
    counts = []
    for n in ("1", "4"):
        out = str(tmp_path / ("out" + n))
        rc = cli.main(["diff", "--old", old, "--new", wire, "--out", out, "--cache-dir", str(tmp_path / ("cache" + n)),
                       "--extract-workers", n, "--no-export", "--fake-module", FAKE, "--product-version", "2027.1.0.F"])
        assert rc == 0
        d = json.load(open(os.path.join(out, "diff_result.json"), encoding="utf-8"))
        counts.append((d["counts"], [(i["status"], i["new_key"], i["old_key"]) for i in d["items"]]))
        text = open(os.path.join(out, "diff_report_part1.txt"), encoding="utf-8").read()
        assert "D01 PASS" in text and ("分成 4 份同时读取" in text) == (n == "4")
    assert counts[0] == counts[1]


def test_parallel_check_report(wire, tmp_path):
    out = str(tmp_path / "pc")
    assert cli.main(["parallel-check", "--wire", wire, "--out", out, "--workers", "2,3", "--fake-module", FAKE,
                     "--product-version", "2027.1.0.F"]) == 0
    text = open(os.path.join(out, "parallel_check_report_part1.txt"), encoding="utf-8").read()
    assert "P01 PASS" in text and "P02 PASS" in text and "P03 PASS" in text and text.count("完全相同") == 2
    assert not [f for f in os.listdir(out) if f.endswith(".amdsnap")]
