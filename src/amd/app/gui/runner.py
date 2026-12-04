# -*- coding: utf-8 -*-
"""在界面之外另起进程干活（开发方案第 4.3、10.9 节）：界面本身不加载 Alias、不做计算，只启动命令行程序
`amd`（QProcess），一行一行读它的输出来更新进度和日志，所以界面不会卡住。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QThread, Signal

_STAGE = re.compile(r"^\[(\d)/(\d)\]\s*(.*)")
_PAIRS = re.compile(r"已比较 (\d+) / (\d+) 对")


def cli_command():
    """命令行程序怎么启动。打包后是界面程序旁边的 amd\\amd.exe；开发时用当前的 Python。返回 (程序, 参数前缀)。"""
    if getattr(sys, "frozen", False):
        here = os.path.dirname(os.path.abspath(sys.executable))
        for cand in (os.path.join(here, "amd.exe"), os.path.join(here, "amd", "amd.exe"),
                     os.path.join(os.path.dirname(here), "amd", "amd.exe")):
            if os.path.isfile(cand):
                return cand, []
        return os.path.join(os.path.dirname(here), "amd", "amd.exe"), []
    return sys.executable, ["-m", "amd.app.cli"]


def extra_args(command):
    """测试用：环境变量 AMD_FAKE_MODULE 指向假的 Alias 模块时，把它传给命令行；AMD_CACHE_DIR 指定缓存目录。"""
    out = []
    fake = os.environ.get("AMD_FAKE_MODULE", "")
    if fake and command in ("diff", "export"):
        out += ["--fake-module", fake, "--product-version", "2027.1.0.F"]
    cache = os.environ.get("AMD_CACHE_DIR", "")
    if cache and command == "diff":
        out += ["--cache-dir", cache]
    return out


class CliRun(QObject):
    """运行一次 `amd <命令> ...`。信号：line(文字)、stage(第几步, 共几步, 说明)、progress(已完成, 总数)、finished(退出码)。"""
    line = Signal(str)
    stage = Signal(int, int, str)
    progress = Signal(int, int)
    finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self._buf = b""
        self.output = []

    def running(self):
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    def start(self, command, args):
        if self.running():
            raise RuntimeError("上一个任务还没结束")
        prog, prefix = cli_command()
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("AMD_STDOUT_UTF8", "1")
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        if not getattr(sys, "frozen", False):
            src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
            env.insert("PYTHONPATH", src + os.pathsep + env.value("PYTHONPATH", ""))
        self.proc.setProcessEnvironment(env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._error)
        self._buf, self.output, self._ended = b"", [], False
        self.proc.start(prog, prefix + [command] + list(args) + extra_args(command))

    def _read(self):
        self._buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self._buf:
            raw, self._buf = self._buf.split(b"\n", 1)
            self._emit(raw.decode("utf-8", "replace").rstrip("\r"))

    def _emit(self, text):
        self.output.append(text)
        m = _STAGE.match(text.strip())
        if m:
            self.stage.emit(int(m.group(1)), int(m.group(2)), m.group(3))
        m = _PAIRS.search(text)
        if m:
            self.progress.emit(int(m.group(1)), int(m.group(2)))
        self.line.emit(text)

    def _done(self, code, status):
        if self._ended:
            return
        self._ended = True
        self._read()
        if self._buf:
            self._emit(self._buf.decode("utf-8", "replace"))
            self._buf = b""
        self.finished.emit(code if status == QProcess.NormalExit else -1)

    def _error(self, err):
        if err == QProcess.FailedToStart and not self._ended:
            self._ended = True
            self.line.emit("启动失败：找不到命令行程序 %s" % cli_command()[0])
            self.finished.emit(-2)

    def cancel(self):
        """终止任务。Windows 上连同它启动的读取进程一起结束。"""
        if not self.running():
            return
        pid = int(self.proc.processId())
        if os.name == "nt" and pid:
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError:
                pass
        self.proc.kill()


class LoadThread(QThread):
    """在后台读比较结果并建好结果树的数据，读完发 loaded(TreeData) 或 failed(原因)。"""
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, run_dir, parts_dir, parent=None):
        super().__init__(parent)
        self.run_dir, self.parts_dir = run_dir, parts_dir

    def run(self):
        try:
            self.loaded.emit(load_run(self.run_dir, self.parts_dir))
        except Exception as e:
            self.failed.emit("%s: %s" % (type(e).__name__, e))


class _Node(object):
    def __init__(self, key, names, kind):
        self.key, self.kind, self.path = key, kind, "/".join(names)


class _Snap(object):
    def __init__(self, path):
        from amd.model import store
        self.nodes = [_Node(r[0], r[1], r[2]) for r in store.iter_outline(path)]


def parts_file(parts_dir, sha):
    return os.path.join(parts_dir, "parts_%s.json" % (sha or "unknown")[:32])


def load_run(run_dir, parts_dir=""):
    """读一次比较的输出目录，返回 TreeData；顺带把零件标记读回来（没有的话尝试从旧版本的标记迁移）。"""
    from amd.app.gui import treedata as T
    from amd.diff import result as R
    from amd.parts import parts as PT
    path = os.path.join(run_dir, "diff_result.json")
    if not os.path.isfile(path):
        raise FileNotFoundError("这个文件夹里没有比较结果（diff_result.json）：%s" % run_dir)
    res = R.DiffResult.load(path)
    snaps = res.meta.get("snapshots") or []
    if len(snaps) != 2 or not os.path.isfile(snaps[1]):
        raise FileNotFoundError("找不到这次比较留下的缓存（可能被清理了），请重新检测")
    data = T.load(res, snaps[1])
    data.run_dir = run_dir
    data.migrations, data.parts_path = [], ""
    new_sha = (res.meta.get("new") or {}).get("source_sha256")
    old_sha = (res.meta.get("old") or {}).get("source_sha256")
    if parts_dir and new_sha:
        data.parts_path = parts_file(parts_dir, new_sha)
        old_path = parts_file(parts_dir, old_sha)
        if os.path.isfile(data.parts_path):
            with open(data.parts_path, "r", encoding="utf-8") as f:
                data.parts = PT.PartDefs.from_json(f.read())
            data.parts.parts = {k: v for k, v in data.parts.parts.items() if k in data.index}
        elif old_sha and old_sha != new_sha and os.path.isfile(old_path) and os.path.isfile(snaps[0]):
            with open(old_path, "r", encoding="utf-8") as f:
                old_defs = PT.PartDefs.from_json(f.read())
            if old_defs.parts:
                data.parts, data.migrations = PT.migrate(old_defs, res.pairs(), _Snap(snaps[0]), _Snap(snaps[1]))
    return data


def save_parts(data):
    if not getattr(data, "parts_path", ""):
        return
    os.makedirs(os.path.dirname(data.parts_path), exist_ok=True)
    with open(data.parts_path, "w", encoding="utf-8") as f:
        f.write(data.parts.to_json())
