# -*- coding: utf-8 -*-
"""图形界面的入口：打包后就是 AliasModelDiff.exe。

  AliasModelDiff.exe                        正常启动
  AliasModelDiff.exe --self-test 报告.txt    不显示窗口，自己检查一遍（20 万个节点的树、筛选、勾选），把结果写进报告
                                            再加 --run-dir 目录 时，顺便载入那次比较的结果并截一张图；
                                            再加 --diff 旧 新 输出目录 时，通过界面真的检测并导出一次
"""
from __future__ import annotations

import os
import sys
import time
import traceback


def _fix_path():
    if not getattr(sys, "frozen", False):
        src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        if src not in sys.path:
            sys.path.insert(0, src)


def self_test(report, run_dir="", diff=None):
    """返回 0 表示通过。每一行是 “项目: 结果”，方便构建流程里核对。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["AMD_GUI_NO_DIALOG"] = "1"
    lines, ok = [], True
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from amd.app.gui import runner, treedata as T
        from amd.app.gui.window import MainWindow, setup_app
        app = QApplication.instance() or QApplication(sys.argv[:1])
        if os.environ.get("AMD_SELFTEST_DARK"):          # 模拟系统开着深色模式：先给一套深色配色，再看我们能不能扳回浅色
            from PySide6.QtGui import QColor, QPalette
            dark = QPalette(QColor("#202020"))
            for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
                dark.setColor(role, QColor("#ffffff"))
            dark.setColor(QPalette.Base, QColor("#2b2b2b"))
            app.setPalette(dark)
            if os.environ["AMD_SELFTEST_DARK"] == "raw":
                app.setStyleSheet("")
        if os.environ.get("AMD_SELFTEST_DARK") != "raw":
            setup_app(app)
        w = MainWindow()
        w.show()
        t = time.time()
        data = T.synthetic(200000)
        data.run_dir = ""
        lines.append("build_200k_nodes: %d nodes %.2fs" % (len(data), time.time() - t))
        t = time.time()
        w.set_data(data)
        app.processEvents()
        lines.append("show_default_filter: %d shown %.2fs" % (data.nvisible, time.time() - t))
        for name, setup in (("show_everything", lambda: w.cards[T.R.UNCHANGED].setChecked(True)),
                            ("search_text", lambda: w.ed_search.setText("srf_1999"))):
            t = time.time()
            setup()
            w.apply_filter()
            app.processEvents()
            lines.append("%s: %d shown %.2fs" % (name, data.nvisible, time.time() - t))
        w.ed_search.setText("")
        t = time.time()
        w.cb_mode.setCurrentIndex(3)
        app.processEvents()
        lines.append("manual_mode_default_checks: %d checked %.2fs" % (data.nchecked_total(), time.time() - t))
        t = time.time()
        w.tree.expandAll()
        app.processEvents()
        w.tree.scrollToBottom()
        app.processEvents()
        lines.append("expand_all_and_scroll: %.2fs" % (time.time() - t))
        w.cb_mode.setCurrentIndex(0)
        if run_dir:
            d2 = runner.load_run(run_dir, "")
            w.set_data(d2)
            w.cards[T.R.UNCHANGED].setChecked(True)
            w.apply_filter()
            app.processEvents()
            idx = w.model.index_of(next(i for i in range(len(d2)) if d2.item[i] is not None))
            w.tree.setCurrentIndex(idx)
            app.processEvents()
            lines.append("load_run_dir: %d nodes, %d items" % (len(d2), len(d2.result.items)))
            shot = os.path.splitext(report)[0] + ".png"
            lines.append("screenshot: %s" % ("saved" if w.grab().save(shot) else "FAILED"))
        if diff:
            # 真的走一遍“开始检测 → 载入结果 → 导出”：验证打包后界面能找到并启动命令行程序、能读懂它的输出
            from PySide6.QtWidgets import QMessageBox
            for name in ("information", "warning", "question"):
                setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Yes))
            w.data = None
            w.ed_old.setText(diff[0]), w.ed_new.setText(diff[1]), w.ed_out.setText(diff[2])
            w.start_diff()
            t = time.time()
            while (w._busy() or w.data is None) and time.time() - t < 300:
                app.processEvents()
                time.sleep(0.02)
                if not w._busy() and w.data is None and time.time() - t > 2:
                    break
            if w.data is None:
                raise RuntimeError("diff through the GUI failed:\n" + "\n".join(w.run.output[-30:]))
            lines.append("gui_diff: %s %.2fs" % (" ".join("%s=%d" % kv for kv in sorted(w.data.counts().items())), time.time() - t))
            chinese = sum(1 for x in w.run.output if "配对并比较" in x)
            lines.append("gui_reads_utf8_output: %s" % ("yes" if chinese else "NO"))
            w.start_export()
            t = time.time()
            while w._busy() and time.time() - t < 300:
                app.processEvents()
                time.sleep(0.02)
            lines.append("gui_export: %s" % ("ok" if getattr(w, "last_export_ok", False) else "FAILED"))
            if not chinese or not getattr(w, "last_export_ok", False):
                raise RuntimeError("\n".join(w.run.output[-30:]))
        w.close()
        lines.append("GUI SELFTEST OK")
    except Exception:
        ok = False
        lines.append("GUI SELFTEST FAILED")
        lines.append(traceback.format_exc())
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def main(argv=None):
    _fix_path()
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        report = argv[argv.index("--self-test") + 1]
        run_dir = argv[argv.index("--run-dir") + 1] if "--run-dir" in argv else ""
        diff = argv[argv.index("--diff") + 1:argv.index("--diff") + 4] if "--diff" in argv else None
        return self_test(report, run_dir, diff)
    from PySide6.QtWidgets import QApplication
    from amd.app.gui.window import APP_NAME, MainWindow, setup_app
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    setup_app(app)
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
