# -*- coding: utf-8 -*-
"""仓库里不能有模型文件、部署机报告原文或大文件。"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def tracked():
    try:
        out = subprocess.check_output(["git", "-C", ROOT, "ls-files", "-z"])
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("不是 git 仓库")
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_no_model_files_or_raw_reports():
    bad = [p for p in tracked() if p.lower().endswith((".wire", ".iges", ".igs", ".step", ".stp", ".exe", ".pyd", ".dll", ".zip"))
           or (os.path.basename(p).lower().startswith(("probe_report", "probe_00_report", "selftest_report", "stubs_part"))
               and p.lower().endswith(".txt"))]   # docs/probe_report.md 只记结论，允许提交
    assert not bad, bad


def test_no_large_files():
    big = [p for p in tracked() if os.path.isfile(os.path.join(ROOT, p)) and os.path.getsize(os.path.join(ROOT, p)) > 1024 * 1024]
    assert not big, big


def test_gitignore_blocks_wire_files():
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
        text = f.read()
    assert "*.wire" in text and "probe_out" in text


def test_probe_is_stdlib_only():
    import ast
    import sys
    with open(os.path.join(ROOT, "probes", "amd_probe.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    allowed = {"amd_probe_buildinfo", "__future__"}
    std = set(getattr(sys, "stdlib_module_names", ())) or None
    if std is None:
        pytest.skip("需要 Python 3.10+ 才能列出标准库")
    assert not (mods - std - allowed), mods - std - allowed
    for banned in ("socket", "urllib", "http", "ssl", "ftplib", "smtplib", "requests"):
        assert banned not in mods, "探针不允许有任何网络访问"
