# -*- coding: utf-8 -*-
"""缓存的键（开发方案第 10.7 节）。键不匹配就整份作废，不尝试兼容旧缓存。

- 快照缓存：源文件 SHA-256 + alias_api_om 版本 + 提取器版本。
- 结果缓存：两份快照的键 + 配置的哈希 + 算法版本。
只用标准库。
"""
from __future__ import annotations

import hashlib
import os

EXTRACTOR_VERSION = 1          # 提取逻辑或快照格式有变化时加 1
ALGO_VERSION = 1               # 配对、分类算法有变化时加 1


def file_sha256(path, chunk=4 * 1024 * 1024, progress=None):
    """整个文件的 SHA-256。500 MB 的文件大约几秒。progress(已读字节, 总字节) 可选。"""
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                progress(done, total)
    return h.hexdigest()


def _key(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:32]


def snapshot_key(source_sha256, alias_version, extractor_version=EXTRACTOR_VERSION, quantum_mm=1e-6):
    """快照里存了按 quantum 算好的指纹，所以 quantum 也是键的一部分。"""
    return _key("snap", source_sha256, alias_version, extractor_version, repr(float(quantum_mm)))


def result_key(old_snapshot_key, new_snapshot_key, cfg_hash, algo_version=ALGO_VERSION):
    return _key("diff", old_snapshot_key, new_snapshot_key, cfg_hash, algo_version)


def default_root(configured=""):
    """缓存目录。配置里的环境变量（例如 %LOCALAPPDATA%）展开不了时，退回到用户主目录下。"""
    root = os.path.expandvars(configured or "")
    if not root or "%" in root or "$" in root:
        root = os.path.join(os.path.expanduser("~"), ".AliasModelDiff", "cache")
    return os.path.abspath(root)


def trim(root, max_bytes, keep=()):
    """缓存超过上限时，从最久没用过的开始删。keep 里的文件不删。返回删掉的文件数。"""
    keep = set(os.path.abspath(k) for k in keep)
    files = []
    try:
        for name in os.listdir(root):
            p = os.path.join(root, name)
            if os.path.isfile(p) and name.startswith(("snap_", "diff_")):
                files.append((os.path.getmtime(p), os.path.getsize(p), p))
    except OSError:
        return 0
    total, removed = sum(f[1] for f in files), 0
    for _, size, p in sorted(files):
        if total <= max_bytes:
            break
        if os.path.abspath(p) in keep:
            continue
        try:
            os.remove(p)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


class CacheDir(object):
    """缓存目录里的文件定位。只管路径，不管内容。"""

    def __init__(self, root, enabled=True):
        self.root = default_root(root)
        self.enabled = enabled

    def snapshot_path(self, key):
        return os.path.join(self.root, "snap_%s.amdsnap" % key)

    def result_path(self, key):
        return os.path.join(self.root, "diff_%s.json" % key)

    def lookup(self, path):
        """命中返回路径，否则返回 None。"""
        if self.enabled and os.path.isfile(path) and os.path.getsize(path) > 0:
            try:
                os.utime(path, None)              # 记下“最近用过”，清理时最后才删
            except OSError:
                pass
            return path
        return None

    def prepare(self, path):
        """写缓存前调用：建目录，返回临时文件路径；写完后用 commit 改名，避免留下写了一半的文件。"""
        os.makedirs(self.root, exist_ok=True)
        return path + ".tmp"

    @staticmethod
    def commit(tmp_path):
        final = tmp_path[:-4]
        os.replace(tmp_path, final)
        return final
