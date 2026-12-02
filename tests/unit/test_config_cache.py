# -*- coding: utf-8 -*-
import json

import pytest

from amd import config as C
from amd.cache import cache as K


def test_defaults_are_valid_and_match_user_decisions():
    cfg = C.load()
    assert cfg["tolerance"]["dist_mm"] == 0.01
    assert cfg["textreport"] == {"max_lines": 0, "max_kb": 100, "coord_sig_digits": 6}
    assert cfg["export"]["export_attr_only_changes"] is False and cfg["export"]["export_normal_flipped"] is True
    assert cfg["objects"]["compare"] == ["surface", "shell", "face", "subdiv"]
    cfg["tolerance"]["dist_mm"] = 5
    assert C.DEFAULTS["tolerance"]["dist_mm"] == 0.01          # 返回的是副本


def test_file_overrides_only_what_it_mentions(tmp_path):
    p = tmp_path / "amd_config.json"
    p.write_text("﻿" + json.dumps({"tolerance": {"dist_mm": 0.05}, "export": {"granularity": "part"}}), encoding="utf-8")
    cfg = C.load(str(p))
    assert cfg["tolerance"]["dist_mm"] == 0.05 and cfg["tolerance"]["angle_deg"] == 0.1
    assert cfg["export"]["granularity"] == "part" and cfg["export"]["mode"] == "all"


@pytest.mark.parametrize("over", [
    {"tolerence": {}}, {"tolerance": {"dist": 1}}, {"tolerance": 3}, {"tolerance": {"dist_mm": -1}},
    {"tolerance": {"dist_mm": "0.01"}}, {"tolerance": {"fingerprint_quantum_mm": 0.005}},
    {"export": {"mode": "everything"}}, {"export": {"granularity": "group"}}, {"export": {"tag_diff_color": 1}},
    {"matching": {"weights": {"bbox_iou": 1.0}}}, {"sampling": {"per_span": 2.5}}, {"sampling": {"refine_band": [1, 0.5]}},
    {"objects": {"count_only": ["surface"]}}, {"performance": {"compute_workers": 0}}, {"textreport": {"max_kb": 1}},
])
def test_bad_config_is_rejected_with_a_clear_error(over):
    with pytest.raises(C.ConfigError):
        C.from_dict(over)


def test_bad_json_file(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(C.ConfigError):
        C.load(str(p))


def test_config_hash_tracks_only_result_affecting_settings():
    base = C.config_hash(C.load())
    assert len(base) == 8 and base == C.config_hash(C.load())
    assert C.config_hash(C.from_dict({"tolerance": {"dist_mm": 0.02}})) != base
    assert C.config_hash(C.from_dict({"export": {"mode": "added"}, "cache": {"enabled": False}})) == base


def test_cache_keys_and_paths(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"x" * 100000)
    seen = []
    sha = K.file_sha256(str(f), chunk=30000, progress=lambda d, t: seen.append((d, t)))
    assert len(sha) == 64 and seen[-1] == (100000, 100000) and len(seen) == 4
    k = K.snapshot_key(sha, "2027.1")
    assert k == K.snapshot_key(sha, "2027.1") and len(k) == 32
    assert len({k, K.snapshot_key(sha, "2027.0"), K.snapshot_key(sha, "2027.1", 2), K.snapshot_key(sha, "2027.1", quantum_mm=1e-5),
                K.snapshot_key("0" * 64, "2027.1")}) == 5
    r = K.result_key(k, k, "abcd1234")
    assert r != K.result_key(k, k, "abcd1235") and r != K.result_key(k, k, "abcd1234", 2)
    cd = K.CacheDir(str(tmp_path / "cache"))
    p = cd.snapshot_path(k)
    assert cd.lookup(p) is None
    tmp = cd.prepare(p)
    open(tmp, "wb").write(b"data")
    assert cd.lookup(p) is None and K.CacheDir.commit(tmp) == p and cd.lookup(p) == p
    assert K.CacheDir(str(tmp_path / "cache"), enabled=False).lookup(p) is None
    assert cd.result_path(r).endswith("diff_%s.json" % r)
