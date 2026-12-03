# -*- coding: utf-8 -*-
"""找到并加载 Alias 的 OpenModel Python 模块 alias_api_om，设置许可证并初始化（开发方案第 10.1 节）。

探针结论（docs/probe_report.md）：
- alias_api_om.pyd 在 Alias 安装目录的 bin 下，依赖 Python 3.13；只需把 bin 目录加入 DLL 搜索路径。
- 许可证：set_license_information("966S1", "2027.0.0.F")，只有两个参数；离线可用。
- 含中文或空格的路径不能直接 retrieve / store，要先复制到纯英文路径。

只用标准库。这个模块只在提取和导出的工作进程里使用，界面和计算进程不加载 Alias。
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import sys

DEFAULT_ROOT = r"C:\Program Files\Autodesk"
DEFAULT_PRODUCT_KEY = "966S1"
DEFAULT_PRODUCT_VERSION = "2027.0.0.F"
REQUIRED_PYTHON = (3, 13)


class AliasError(RuntimeError):
    """加载 Alias、许可证或读写文件失败。消息是给用户看的中文说明。"""


def find_pyd(root=DEFAULT_ROOT, max_depth=6):
    """在安装目录下找 alias_api_om*.pyd，返回路径列表（路径短的排前面）。"""
    found = []
    if not os.path.isdir(root):
        return found
    base = root.rstrip("\\/").count(os.sep)
    for dp, dn, fn in os.walk(root):
        if dp.count(os.sep) - base >= max_depth:
            dn[:] = []
        for f in fn:
            lf = f.lower()
            if lf.startswith("alias_api_om") and lf.endswith(".pyd"):
                found.append(os.path.join(dp, f))
    return sorted(found, key=lambda p: (len(p), p))


def load_module(install_dir="auto", fake_module=""):
    """导入 alias_api_om 并返回模块对象。fake_module 只供开发机上的自动测试使用。"""
    if fake_module:
        spec = importlib.util.spec_from_file_location("alias_api_om", fake_module)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["alias_api_om"] = mod
        spec.loader.exec_module(mod)
        return mod
    root = DEFAULT_ROOT if install_dir in ("", "auto", None) else install_dir
    pyds = find_pyd(root)
    if not pyds:
        raise AliasError("在 %s 下没有找到 alias_api_om.pyd。请确认 Alias AutoStudio 2027.1 已安装，"
                         "或在设置里填写 Alias 的安装目录。" % root)
    pyd_dir = os.path.dirname(pyds[0])
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(pyd_dir)
    os.environ["PATH"] = pyd_dir + os.pathsep + os.environ.get("PATH", "")
    if pyd_dir not in sys.path:
        sys.path.insert(0, pyd_dir)
    try:
        return importlib.import_module("alias_api_om")
    except ImportError as e:
        hint = ""
        if sys.version_info[:2] != REQUIRED_PYTHON:
            hint = "（当前 Python 是 %d.%d，Alias 2027.1 需要 %d.%d）" % (sys.version_info[:2] + REQUIRED_PYTHON)
        raise AliasError("无法加载 Alias 的接口库 %s%s：%s" % (pyds[0], hint, e))


def status_name(A, status):
    try:
        return A.AlStatusCode(status).name
    except Exception:
        return str(status)


def is_ok(A, status):
    """状态码一律和 AlStatusCode 枚举比较（开发方案 0.5）。"""
    return status == A.AlStatusCode.Success


def initialize(A, product_key=DEFAULT_PRODUCT_KEY, product_version=DEFAULT_PRODUCT_VERSION):
    A.set_license_information(product_key, product_version)
    st = A.initialize_universe()
    if not is_ok(A, st):
        raise AliasError("Alias 初始化失败（%s）。请确认这台电脑上的 Alias 能正常启动、许可证有效。"
                         % status_name(A, st))
    return A


def start(install_dir="auto", product_key=DEFAULT_PRODUCT_KEY, product_version=DEFAULT_PRODUCT_VERSION, fake_module=""):
    """加载模块、设置许可证、初始化，返回模块对象。"""
    return initialize(load_module(install_dir, fake_module), product_key, product_version)


def needs_ascii_copy(path):
    return any(ord(ch) > 127 or ch == " " for ch in os.path.abspath(path))


def safe_input_path(path, work_dir, name="input.wire"):
    """Alias 读不了带中文或空格的路径：需要时把文件复制到 work_dir（必须是纯英文路径）下再打开。
    返回 (实际要打开的路径, 是否复制过)。原文件永远不会被修改。"""
    if not os.path.isfile(path):
        raise AliasError("找不到文件：%s" % path)
    if not needs_ascii_copy(path):
        return path, False
    if needs_ascii_copy(work_dir):
        raise AliasError("临时目录 %s 含有中文或空格，Alias 无法使用。请在设置里换一个纯英文的临时目录。" % work_dir)
    os.makedirs(work_dir, exist_ok=True)
    dst = os.path.join(work_dir, name)
    shutil.copyfile(path, dst)
    return dst, True


def open_wire(A, path):
    st = A.retrieve(path)
    if not is_ok(A, st):
        raise AliasError("Alias 打不开这个文件（%s）：%s" % (status_name(A, st), path))
