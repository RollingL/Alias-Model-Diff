# -*- coding: utf-8 -*-
"""probe_00_env.bat：纯 ASCII、CRLF；在 Windows 上用假的安装目录实际运行一遍。"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BAT = os.path.join(ROOT, "probes", "probe_00_env.bat")


@pytest.mark.parametrize("name", ["probe_00_env.bat", "run_probe.bat", "run_probe2.bat", "run_extract_check.bat", "run_diff.bat", "run_diag.bat"])
def test_bat_is_ascii_and_harmless(name):
    with open(os.path.join(ROOT, "probes", name), "rb") as f:
        raw = f.read()
    raw.decode("ascii")          # 纯 ASCII：任何代码页的 Windows 都能正确运行
    assert raw.count(b"\r\n") == raw.count(b"\n") > 10          # 全部是 CRLF 换行
    low = raw.lower()
    for banned in (b"curl", b"invoke-webrequest", b"bitsadmin", b"reg add", b"del /s", b"rmdir", b"format ", b"http"):
        assert banned not in low


@pytest.mark.skipif(sys.platform != "win32", reason="只能在 Windows 上运行 .bat")
def test_bat_runs_on_fake_install(tmp_path):
    root = tmp_path / "Autodesk"
    bind = root / "AliasAutoStudio2027.1" / "bin"
    api = root / "AliasAutoStudio2027.1" / "ODS" / "Common" / "python_api"
    for d in (bind, api / "examples", api / "stubs" / "alias_api_om"):
        d.mkdir(parents=True)
    (bind / "Alias.exe").write_bytes(b"MZ fake")
    (bind / "alias_api_om.pyd").write_bytes(b"\x00\x01junk\x00python311.dll\x00KERNEL32.dll\x00" * 3)
    (bind / "alias_api.pyd").write_bytes(b"\x00python311.dll\x00")
    (bind / "python311.dll").write_bytes(b"x")
    (bind / "python3.dll").write_bytes(b"x")
    (bind / "python.exe").write_bytes(b"x")
    (api / "examples" / "open_model.py").write_text(
        "import alias_api_om as om\nom.set_license_information('966S1', '2027.0.0.F')\nom.initialize_universe()\n")
    (api / "stubs" / "alias_api_om" / "__init__.pyi").write_text("x")
    for i in range(30):          # 很多干扰项：每类只列前几个，报告不会无限变长
        (bind / ("python3%02d.dll" % i)).write_bytes(b"x")
        (bind / ("alias_api_extra%d.pyd" % i)).write_bytes(b"x")
    work = tmp_path / "usb"
    work.mkdir()
    bat = work / "probe_00_env.bat"
    with open(BAT, "rb") as f:
        bat.write_bytes(f.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    env = dict(os.environ, AMD_ROOT=str(root), AMD_NO_PAUSE="1")
    r = subprocess.run(["cmd", "/c", str(bat)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    out = r.stdout.decode("mbcs", "replace")
    assert r.returncode == 0, out
    report = (work / "probe_00_report.txt").read_bytes().decode("mbcs", "replace")
    lines = report.splitlines()
    assert 10 <= len(lines) <= 400 and len(report.encode("utf-8")) < 100 * 1024, report
    assert lines[0] == "=== AMD probe_00 v1 ===", report
    pyd = [l for l in lines if l.startswith("PYD:")]
    assert len(pyd) == 1 and "alias_api_om.pyd" in pyd[0] and pyd[0].rstrip().endswith("needs: python311.dll"), report
    assert any(l.startswith("PYD_DIR_HAS:") and " python311.dll" in l and " python.exe" in l for l in lines), report
    assert any(l.startswith("PYD_ANY:") and "found in total" in l for l in lines), report
    assert any(l.startswith("OPENMODEL:") and "open_model.py" in l for l in lines), report
    assert any(l.startswith("LICLINE:") and "966S1" in l for l in lines), report
    assert any(l.startswith("PYEXE:") and "python.exe" in l for l in lines), report
    assert any(l.startswith("PYDLL:") and "needs:" not in l for l in lines), report
    assert any(l.startswith("STUBS:") and "__init__.pyi" in l for l in lines), report
    assert any(l.startswith("ALIASEXE:") and "Alias.exe" in l for l in lines), report
    assert any(l.startswith("PYAPIDIR:") and "python_api" in l for l in lines), report
    assert any(l.startswith("SYS:") for l in lines) and any(l.startswith("OS:") for l in lines), report
    assert lines[-1].startswith("[cut:") or lines[-1].startswith("[end of report"), report


@pytest.mark.skipif(sys.platform != "win32", reason="只能在 Windows 上运行 .bat")
def test_bat_reports_missing_root(tmp_path):
    work = tmp_path / "usb"
    work.mkdir()
    bat = work / "probe_00_env.bat"
    with open(BAT, "rb") as f:
        bat.write_bytes(f.read())
    env = dict(os.environ, AMD_ROOT=str(tmp_path / "nope"), AMD_NO_PAUSE="1")
    r = subprocess.run(["cmd", "/c", str(bat)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    report = (work / "probe_00_report.txt").read_bytes().decode("mbcs", "replace")
    assert r.returncode == 0 and "NOT FOUND" in report and len(report.splitlines()) <= 40
