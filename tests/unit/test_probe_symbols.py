# -*- coding: utf-8 -*-
"""探针的符号清单必须和 docs/api_notes.md 一致，探针用到的接口必须都登记过。"""
import inspect
import os
import re

import amd_probe as P
import fake_alias_api_om as F
import sync_probe_symbols as S

NAMES = {s for s, _, _ in P.API_SYMBOLS}
OWNERS = {s.rpartition(".")[0] for s in NAMES} - {""}       # 登记过成员的类，类本身也算登记过


def test_probe_block_is_in_sync_with_api_notes():
    old, new = S.expected_probe_text()
    assert old == new, "请运行 python tools/sync_probe_symbols.py"


def test_symbol_table_shape():
    assert len(P.API_SYMBOLS) > 150 and len(NAMES) == len(P.API_SYMBOLS)
    assert {lv for _, lv, _ in P.API_SYMBOLS} == {"必需", "可选", "探测"}
    assert len(P.DOC_MODULE_FUNCTIONS) > 150 and len(P.DOC_CLASSES) > 200
    for cls in ("AlSurface", "AlShell", "AlDagNode", "AlSubdiv"):
        assert P.DOC_MEMBERS[cls]
    v = dict((s, v) for s, _, v in P.API_SYMBOLS)
    assert v["retrieve"] == [("file_name",)] and v["AlSurface.u_degree"] == [()] and v["AlLayer.number"] is None
    assert len(v["store"]) == 3


def test_every_module_level_api_used_by_probe_is_registered():
    src = inspect.getsource(P)
    used = set(re.findall(r"\bA\.([A-Za-z_]\w*)", src))
    assert used and not (used - NAMES - OWNERS), "探针用了没登记的接口: %s" % sorted(used - NAMES - OWNERS)
    assert "getattr(A," not in src.replace("getattr(A, owner)", "").replace("getattr(A, n)", "") \
        .replace("getattr(A, cname)", "").replace("getattr(A, ename_)", "").replace("getattr(A, cls_name)", "") \
        .replace('getattr(A, "__file__", "?")', "")


def test_fake_module_only_offers_registered_api():
    """假模块里出现的接口名都必须登记过 —— 防止凭空编接口。"""
    made_up = {"AlObject", "AlCurveNode", "AlMeshNode", "AlSubdivFace"}        # 假模块内部用的基类/占位类
    missing = []
    for name, obj in vars(F).items():
        if name.startswith("_") or getattr(obj, "__module__", None) != F.__name__:
            continue
        if name in made_up:
            continue
        if name not in NAMES and name not in OWNERS:
            missing.append(name)
            continue
        if inspect.isclass(obj) and name.startswith("Al") and not issubclass(obj, (Exception,)) and not hasattr(obj, "__members__"):
            for m, val in vars(obj).items():
                if m.startswith("_"):
                    continue
                owners = [k.__name__ for k in obj.__mro__ if k is not object]
                if not any("%s.%s" % (o, m) in NAMES for o in owners):
                    missing.append("%s.%s" % (name, m))
    assert not missing, "假模块里有没登记的接口: %s" % missing


def test_api_notes_rows_have_source_and_status():
    path = os.path.join(S.ROOT, "docs", "api_notes.md")
    with open(path, encoding="utf-8") as f:
        rows = [l for l in f if re.match(r"^\| `[A-Za-z_]", l)]
    assert len(rows) == len(P.API_SYMBOLS)
    for l in rows:
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        assert cells[-1] in ("待探针确认", "已确认", "不存在", "有出入"), l
        assert "help.autodesk.com" in cells[-2] or "未查到" in cells[-2] or "文档无" in cells[-2], l
