# -*- coding: utf-8 -*-
"""界面的端到端测试：不显示窗口（offscreen），用假的 Alias 模块把“检测 → 看结果 → 标记零件 → 手动导出 → 诊断”走一遍。
没装 PySide6 的环境自动跳过。"""
import json
import os
import subprocess
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QModelIndex, Qt            # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox            # noqa: E402

from amd.diff import result as R            # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(os.path.dirname(HERE), "fakes", "fake_alias_api_om.py")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(app, tmp_path, monkeypatch):
    monkeypatch.setenv("AMD_APP_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("AMD_FAKE_MODULE", FAKE)
    monkeypatch.setenv("AMD_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("AMD_GUI_NO_DIALOG", "1")
    shown = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: shown.append((_n, a[2])) or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    from amd.app.gui.window import MainWindow
    w = MainWindow()
    w.messages = shown
    w.show()
    yield w
    w.run.cancel()
    w.close()


def test_text_stays_readable_when_windows_is_in_dark_mode(app, tmp_path, monkeypatch):
    """部署机开着深色模式时出现过白字印在白底上。固定用浅色后，每个控件的文字都必须比它的底色深得多。"""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit
    from amd.app.gui import treedata as T
    from amd.app.gui.window import MainWindow, setup_app
    monkeypatch.setenv("AMD_APP_DIR", str(tmp_path / "appdata"))
    old_pal, old_css, old_style = app.palette(), app.styleSheet(), app.style().objectName()
    dark = QPalette(QColor("#202020"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        dark.setColor(role, QColor("#ffffff"))
    app.setPalette(dark)
    try:
        setup_app(app)
        w = MainWindow()
        d = T.synthetic(3000)
        d.run_dir = ""
        w.set_data(d)
        w.show()
        app.processEvents()
        img = w.grab().toImage()

        def dark_and_light(widget):
            """控件区域里最深和最浅的像素亮度：有字的控件应该同时有深色（字）和浅色（底）。"""
            tl = widget.mapTo(w, widget.rect().topLeft())
            vals = [img.pixelColor(tl.x() + x, tl.y() + y).lightness()
                    for x in range(2, widget.width() - 2, 2) for y in range(2, widget.height() - 2, 2)]
            return min(vals), max(vals)

        checked = 0
        for cls in (QLabel, QAbstractButton, QComboBox, QLineEdit):
            for x in w.findChildren(cls):
                text = x.currentText() if isinstance(x, QComboBox) else (x.text() or (x.placeholderText() if isinstance(x, QLineEdit) else ""))
                if not x.isVisible() or not x.isEnabled() or not text.strip() or x.width() < 20 or x.objectName() == "primary":
                    continue
                lo, hi = dark_and_light(x)
                assert hi > 200 and lo < 170, "%s %r 看不清（最深 %d，最浅 %d）" % (cls.__name__, text[:12], lo, hi)
                checked += 1
        assert checked > 25
        for view in (w.tree.viewport(), w.detail.viewport()):
            lo, hi = dark_and_light(view)
            assert hi > 240 and lo < 150
        w.close()
    finally:
        app.setStyle(old_style)
        app.setPalette(old_pal)
        app.setStyleSheet(old_css)


def _wait(app, cond, seconds=60):
    t = time.time()
    while not cond():
        app.processEvents()
        time.sleep(0.01)
        assert time.time() - t < seconds, "等待超时"


def _wires(tmp_path):
    for name, n in (("old.wire", 23), ("new.wire", 30)):
        subprocess.check_call([sys.executable, FAKE, str(tmp_path / name), str(n)])
    return str(tmp_path / "old.wire"), str(tmp_path / "new.wire")


def test_model_is_lazy_and_consistent(app, win):
    from amd.app.gui import treedata as T
    d = T.synthetic(20000)
    d.run_dir = ""
    win.cards[R.UNCHANGED].setChecked(True)            # 全部显示：对象很多时只展开第一层
    win.set_data(d)
    app.processEvents()
    m = win.model
    assert m.rowCount() == len(d.vis_children(-1)) > 0
    top = m.index(0, 0)
    assert "变化" in m.data(top) and m.parent(top) == QModelIndex()
    kid = m.index(0, 0, top)
    assert m.parent(kid).internalId() == top.internalId() and m.rowCount(m.index(0, 1, top)) == 0
    assert len(d._vis_children) < 400            # 只算了展开到的那几个组，没有把 2 万个节点都走一遍
    leaf = next(i for i in range(len(d)) if d.visible[i] and d.item[i] is not None)
    idx = m.index_of(leaf)
    assert m.data(m.index(idx.row(), 1, m.parent(idx))) == R.STATUS_ZH[d.item[leaf].status]
    assert m.data(idx, Qt.CheckStateRole) is None
    win.cb_mode.setCurrentIndex(3)                # 手动选择：出现勾选框，默认勾上有变化的
    assert m.data(m.index_of(leaf), Qt.CheckStateRole) == Qt.Checked and win.export_count() == d.nchecked_total() > 0
    before = d.nchecked_total()
    assert m.setData(m.index_of(leaf), Qt.Unchecked, Qt.CheckStateRole) and d.nchecked_total() == before - 1
    win.cards[R.ADDED].setChecked(False)
    win.apply_filter()
    assert all(d.item[i].status != R.ADDED for i in range(len(d)) if d.visible[i] and d.item[i] is not None)
    win.tree.setCurrentIndex(m.index_of(next(i for i in range(len(d)) if d.visible[i] and d.item[i] is not None)))
    assert "最大偏差" in win.detail.toPlainText()


def test_refuses_bad_inputs(app, win, tmp_path):
    win.ed_old.setText(str(tmp_path / "nope.wire"))
    win.start_diff()
    assert not win.run.running() and "找不到旧版本文件" in win.messages[-1][1]
    old, new = _wires(tmp_path)
    win.ed_old.setText(old)
    win.ed_new.setText(new)
    win.ed_out.setText(str(tmp_path / "有 空格"))
    win.start_diff()
    assert not win.run.running() and "不能含中文或空格" in win.messages[-1][1]


def test_detect_mark_export_and_diag(app, win, tmp_path):
    old, new = _wires(tmp_path)
    out = str(tmp_path / "out")
    win.ed_old.setText(old)
    win.ed_new.setText(new)
    win.ed_out.setText(out)
    win.set_tolerance(0.02)
    win.start_diff()
    assert win.run.running() and not win.bt_start.isEnabled()
    _wait(app, lambda: win.data is not None and not win._busy())
    d = win.data
    cnt = d.counts()
    assert cnt[R.ADDED] == 7 and win.cards[R.ADDED].text().startswith("7")
    assert d.result.meta["tolerance_mm"] == 0.02 and d.result.meta["wires"]["new"] == os.path.abspath(new)
    assert d.nvisible == 7 and win.bt_export.isEnabled() and win.bt_report.isEnabled()
    assert os.path.isfile(os.path.join(out, "diff_report.html"))

    # 标记零件：保存到用户目录，下次载入同一个新文件时还在
    g = next(i for i in range(len(d)) if d.is_group(i) and d.changed[i] > 0)
    win._mark(g, True)
    assert os.path.isfile(d.parts_path) and "〔零件〕" in win.model.data(win.model.index_of(g))

    # 手动导出：只留 2 个对象
    win.cb_mode.setCurrentIndex(3)
    assert d.nchecked_total() == 7
    added = [i for i in range(len(d)) if d.item[i] is not None and d.item[i].status == R.ADDED]
    for i in added[2:]:
        d.set_checked(i, False)
    assert win.export_count() == 2
    win.start_export()
    _wait(app, lambda: not win._busy())
    assert win.last_export_ok, win.run.output
    plan = json.load(open(os.path.join(out, "export_plan_diff.json"), encoding="utf-8"))
    assert len(plan["leaves"]) == 2 and plan["options"]["mode"] == "manual"
    assert os.path.isfile(os.path.join(out, "new_Diff.wire")) and "导出完成" in win.messages[-1][1]

    # 零件级导出：整个零件带出来
    win.cb_mode.setCurrentIndex(0)
    win.cb_gran.setCurrentIndex(1)
    win.start_export()
    _wait(app, lambda: not win._busy())
    assert win.last_export_ok, win.run.output
    plan = json.load(open(os.path.join(out, "export_plan_diff.json"), encoding="utf-8"))
    assert ".".join(map(str, d.key[g])) in plan["roots"] and len(plan["leaves"]) > 7

    # 单个对象诊断
    target = next(i for i in range(len(d)) if d.item[i] is not None and d.item[i].status == R.UNCHANGED)
    win.start_diag(target)
    _wait(app, lambda: not win._busy())
    assert d.name[target] in win.diag_text and "AMD-DIAG" in win.diag_text

    # 重新载入：零件标记还在
    win.load_run(out)
    _wait(app, lambda: win.data is not d and not win._busy())
    assert win.data.is_part(win.data.index[d.key[g]])


def test_part_marks_follow_to_the_next_version(app, win, tmp_path):
    from amd.app.gui import runner
    from amd.parts import parts as PT
    old, new = _wires(tmp_path)
    out = str(tmp_path / "out")
    win.ed_old.setText(old)
    win.ed_new.setText(new)
    win.ed_out.setText(out)
    win.start_diff()
    _wait(app, lambda: win.data is not None and not win._busy())
    d = win.data
    assert not d.parts.parts
    # 假装上一次比较时，在“旧文件”里标记过一个组
    old_sha = d.result.meta["old"]["source_sha256"]
    olds = runner._Snap(d.result.meta["snapshots"][0])
    grp = next(n for n in olds.nodes if n.kind == "group")
    defs = PT.PartDefs()
    defs.mark(grp)
    pdir = os.path.join(os.environ["AMD_APP_DIR"], "AliasModelDiff", "parts")
    os.makedirs(pdir, exist_ok=True)
    with open(runner.parts_file(pdir, old_sha), "w", encoding="utf-8") as f:
        f.write(defs.to_json())
    win.load_run(out)
    _wait(app, lambda: win.data is not d and not win._busy())
    d2 = win.data
    assert len(d2.migrations) == 1 and d2.migrations[0].certain
    assert list(d2.parts.source.values()) == [PT.SOURCE_MEMORY] and os.path.isfile(d2.parts_path)
