# -*- coding: utf-8 -*-
"""配置（开发方案第 9 节）。默认值写在这里；amd_config.json 里只需要写想改的项。

- load(path) 把文件内容盖到默认值上，并检查拼写错的键和不合理的值。
- config_hash(cfg) 只对**影响计算结果**的部分做哈希，用于报告抬头和结果缓存的键。
- 值为 "auto" 的项由后面的模块（bootstrap 等）在运行时决定。
只用标准库，兼容 Python 3.9 及以上。
"""
from __future__ import annotations

import copy
import hashlib
import json

DEFAULTS = {
    "alias": {
        "install_dir": "auto",
        "license": {"product_key": "966S1", "product_version": "auto", "license_type": "auto", "license_path": ""},
    },
    "tolerance": {"dist_mm": 0.01, "angle_deg": 0.1, "boundary_mm": 0.01, "fingerprint_quantum_mm": 1e-6},
    "sampling": {"per_span": 4, "max_spacing_mm": 2.0, "refine_band": [0.5, 1.0], "refine_factor": 4},
    "matching": {
        "search_radius_factor": 0.5, "min_score": 0.5, "review_margin": 0.1, "split_ratio": 0.2,
        "weights": {"bbox_iou": 0.30, "centroid": 0.25, "area": 0.20, "axes": 0.10, "name": 0.05, "coarse_dev": 0.10},
        "auto_name_pattern": "^(surface|curve|shell|subdiv|node|group)#?\\d+$",
    },
    "objects": {"compare": ["surface", "shell", "face", "subdiv"], "count_only": ["curve", "mesh", "other"]},
    "export": {
        "mode": "all", "granularity": "surface", "parts_file": "parts.json",
        "export_attr_only_changes": False, "export_normal_flipped": True, "export_needs_review": True,
        "remove_empty_groups": True, "remove_empty_layers": False,
        "tag_diff_color": False, "tag_diff_layers": False, "export_deleted_wire": False,
    },
    "performance": {"parallel_extract": "auto", "extract_workers": "auto", "compute_workers": "auto", "max_memory_gb": 45},
    "textreport": {"max_lines": 0, "max_kb": 100, "coord_sig_digits": 6},
    "cache": {"enabled": True, "dir": "%LOCALAPPDATA%/AliasModelDiff/cache", "max_gb": 20},
}

EXPORT_MODES = ("all", "added", "modified", "manual")
GRANULARITIES = ("surface", "part")
_FREE_KEYS = {("matching", "weights")}             # 这些字典的键必须和默认值完全一致
_RESULT_SECTIONS = ("tolerance", "sampling", "matching", "objects")      # 影响计算结果的部分


class ConfigError(ValueError):
    pass


def defaults():
    return copy.deepcopy(DEFAULTS)


def _merge(base, over, path):
    for k, v in over.items():
        where = path + (k,)
        if k not in base:
            raise ConfigError("配置里有不认识的项: %s" % ".".join(where))
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ConfigError("配置项 %s 应该是一组 {…}" % ".".join(where))
            _merge(base[k], v, where)
        else:
            base[k] = v
    return base


def _num(cfg, section, key, lo=None, hi=None, allow_auto=False, integer=False):
    v = cfg[section][key]
    name = "%s.%s" % (section, key)
    if allow_auto and v == "auto":
        return
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and not isinstance(v, int)):
        raise ConfigError("配置项 %s 应该是%s，现在是 %r" % (name, "整数" if integer else "数字", v))
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ConfigError("配置项 %s = %r 超出合理范围" % (name, v))


def validate(cfg):
    for key in ("dist_mm", "angle_deg", "boundary_mm", "fingerprint_quantum_mm"):
        _num(cfg, "tolerance", key, lo=1e-12)
    if cfg["tolerance"]["fingerprint_quantum_mm"] > cfg["tolerance"]["dist_mm"] / 10.0:
        raise ConfigError("tolerance.fingerprint_quantum_mm 应远小于 dist_mm（至少小 10 倍），否则指纹会把真实修改当成未变化")
    _num(cfg, "sampling", "per_span", lo=1, hi=64, integer=True)
    _num(cfg, "sampling", "max_spacing_mm", lo=1e-6)
    _num(cfg, "sampling", "refine_factor", lo=1, hi=64, integer=True)
    band = cfg["sampling"]["refine_band"]
    if not (isinstance(band, list) and len(band) == 2 and 0 <= band[0] < band[1]):
        raise ConfigError("sampling.refine_band 应该是 [下限, 上限]")
    for key in ("search_radius_factor", "min_score", "review_margin", "split_ratio"):
        _num(cfg, "matching", key, lo=0.0)
    w = cfg["matching"]["weights"]
    if set(w) != set(DEFAULTS["matching"]["weights"]) or abs(sum(w.values()) - 1.0) > 1e-9:
        raise ConfigError("matching.weights 必须包含全部 6 项，而且加起来等于 1")
    if cfg["export"]["mode"] not in EXPORT_MODES:
        raise ConfigError("export.mode 只能是 %s" % "/".join(EXPORT_MODES))
    if cfg["export"]["granularity"] not in GRANULARITIES:
        raise ConfigError("export.granularity 只能是 %s" % "/".join(GRANULARITIES))
    for k, v in cfg["export"].items():
        if isinstance(DEFAULTS["export"][k], bool) and not isinstance(v, bool):
            raise ConfigError("配置项 export.%s 应该是 true 或 false" % k)
    kinds = cfg["objects"]["compare"] + cfg["objects"]["count_only"]
    if len(set(kinds)) != len(kinds):
        raise ConfigError("objects.compare 和 objects.count_only 里不能有重复的类型")
    _num(cfg, "performance", "compute_workers", lo=1, allow_auto=True, integer=True)
    _num(cfg, "performance", "extract_workers", lo=1, hi=64, allow_auto=True, integer=True)
    _num(cfg, "performance", "max_memory_gb", lo=1)
    _num(cfg, "textreport", "max_kb", lo=4, integer=True)
    _num(cfg, "textreport", "max_lines", lo=0, integer=True)
    _num(cfg, "textreport", "coord_sig_digits", lo=3, hi=17, integer=True)
    return cfg


def from_dict(over=None):
    return validate(_merge(defaults(), over or {}, ()))


def load(path=None):
    """读取配置文件；path 为空时返回默认配置。"""
    if not path:
        return from_dict()
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            over = json.load(f)
    except ValueError as e:
        raise ConfigError("配置文件 %s 不是合法的 JSON: %s" % (path, e))
    if not isinstance(over, dict):
        raise ConfigError("配置文件最外层应该是 {…}")
    return from_dict(over)


def config_hash(cfg):
    """影响计算结果的配置的哈希（8 位）。导出选项、缓存目录这些不算在内。"""
    part = {k: cfg[k] for k in _RESULT_SECTIONS}
    return hashlib.sha1(json.dumps(part, sort_keys=True).encode("utf-8")).hexdigest()[:8]
