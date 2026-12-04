# -*- coding: utf-8 -*-
"""主窗口（开发方案第 10.9 节）。

上面选文件和容差、开始检测；中间左边是新文件的结果树、删除清单和日志，右边是选中对象的详情；
下面是导出设置。检测、导出、单个对象诊断都另起进程（runner.CliRun），界面线程不做耗时的事。
"""
from __future__ import annotations

import html
import json
import os
import time

from PySide6.QtCore import QModelIndex, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableView, QTabWidget, QTextBrowser, QTreeView, QVBoxLayout, QWidget)

from amd import config
from amd.app.gui import runner, treedata as T
from amd.app.gui.qtmodel import STATUS_COLOR, DeletedModel, ResultTreeModel, fmt_num
from amd.diff import result as R
from amd.parts import parts as PT

APP_NAME = "Alias 模型差异检测"
TOL_PRESETS = (0.01, 0.005, 0.02, 0.05, 0.1)
MODES = (("all", "全部差异（新增 + 修改）"), ("added", "仅新增"), ("modified", "仅修改"), ("manual", "手动选择（在结果树里勾选）"))
GRANS = (("surface", "曲面级：只导出有变化的对象"), ("part", "零件级：零件里有变化就导出整个零件"))
KIND_FILTERS = (("", "全部种类"), ("surface", "曲面"), ("shell", "壳"), ("face", "平面"), ("subdiv", "细分曲面"))
FLAG_FILTERS = (("", "全部标记"),) + tuple((f, T.FLAG_ZH[f]) for f in R.FLAGS)

STYLE = """
QWidget { color: #1f2328; }
QMainWindow, QDialog, QMessageBox, QMenu { background: #f4f5f7; }
QMenu::item:selected { background: #2563eb; color: #ffffff; }
QMenu::item:disabled { color: #a0a6ae; }
QToolTip { background: #ffffff; color: #1f2328; border: 1px solid #c3c9d1; }
QTreeView::item:selected, QTableView::item:selected, QListWidget::item:selected { background: #dbe7ff; color: #1f2328; }
QHeaderView::section { background: #eef0f3; color: #1f2328; border: 0; border-right: 1px solid #d9dde3; border-bottom: 1px solid #d9dde3; padding: 4px 6px; }
QTabBar::tab { background: #e6e9ee; color: #1f2328; padding: 6px 14px; border: 1px solid #d9dde3; border-bottom: 0; }
QTabBar::tab:selected { background: #ffffff; font-weight: bold; }
QTabWidget::pane { border: 1px solid #d9dde3; background: #ffffff; }
QComboBox QAbstractItemView { background: #ffffff; color: #1f2328; selection-background-color: #2563eb; selection-color: #ffffff; }
QLineEdit, QPlainTextEdit, QTextBrowser { selection-background-color: #2563eb; selection-color: #ffffff; }
QListWidget { background: #ffffff; border: 1px solid #d9dde3; }
QGroupBox { background: #ffffff; border: 1px solid #d9dde3; border-radius: 6px; margin-top: 10px; padding: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #57606a; }
QPushButton { padding: 5px 14px; border: 1px solid #c3c9d1; border-radius: 4px; background: #ffffff; }
QPushButton:hover { background: #eef2f7; }
QPushButton:disabled { color: #a0a6ae; background: #f0f1f3; }
QPushButton#primary { background: #2563eb; color: #ffffff; border-color: #1d4ed8; font-weight: bold; }
QPushButton#primary:hover { background: #1d4ed8; }
QPushButton#primary:disabled { background: #9db7ef; border-color: #9db7ef; }
QPushButton#card { text-align: left; padding: 6px 12px; border: 2px solid #d9dde3; border-radius: 6px; background: #ffffff; }
QPushButton#card:checked { border-color: #2563eb; background: #eef4ff; }
QLineEdit, QComboBox, QDoubleSpinBox { padding: 4px 6px; border: 1px solid #c3c9d1; border-radius: 4px; background: #ffffff; }
QTreeView, QTableView, QTextBrowser, QPlainTextEdit { background: #ffffff; border: 1px solid #d9dde3; }
QTreeView::item { padding: 2px 0; }
QProgressBar { border: 1px solid #c3c9d1; border-radius: 4px; text-align: center; background: #ffffff; height: 16px; }
QProgressBar::chunk { background: #2563eb; border-radius: 3px; }
QLabel#hint { color: #57606a; }
"""


def setup_app(app):
    """界面固定用浅色显示。Windows 开着深色模式时，Qt 默认会把文字变成白色，而我们的底色是白的，字就看不见了
    （部署机上遇到过）。所以这里明确指定：Fusion 风格、浅色配色、每一种文字和底色。"""
    from PySide6.QtGui import QColor, QFont, QPalette
    app.setStyle("Fusion")
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)          # Qt 6.8 起才有
    except (AttributeError, TypeError):
        pass
    pal = QPalette()
    text, dim, white, back = QColor("#1f2328"), QColor("#a0a6ae"), QColor("#ffffff"), QColor("#f4f5f7")
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        t = dim if group == QPalette.Disabled else text
        for role, c in ((QPalette.Window, back), (QPalette.WindowText, t), (QPalette.Base, white),
                        (QPalette.AlternateBase, QColor("#f7f8fa")), (QPalette.Text, t), (QPalette.Button, white),
                        (QPalette.ButtonText, t), (QPalette.ToolTipBase, white), (QPalette.ToolTipText, text),
                        (QPalette.PlaceholderText, QColor("#8b929c")), (QPalette.Highlight, QColor("#2563eb")),
                        (QPalette.HighlightedText, white), (QPalette.BrightText, QColor("#dc2626")),
                        (QPalette.Link, QColor("#2563eb")), (QPalette.Light, white), (QPalette.Midlight, QColor("#e6e9ee")),
                        (QPalette.Mid, QColor("#c3c9d1")), (QPalette.Dark, QColor("#8b929c")), (QPalette.Shadow, QColor("#57606a"))):
            pal.setColor(group, role, c)
    app.setPalette(pal)
    if os.name == "nt":
        app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(STYLE)


def app_dir():
    """界面自己的设置和零件标记放在哪里（用户目录下，不放在程序文件夹里）。"""
    base = os.environ.get("AMD_APP_DIR") or os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "AliasModelDiff")


def default_out_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "AliasModelDiff_out")
    return os.path.join(os.path.expanduser("~"), "AliasModelDiff_out")


def bad_out_dir(path):
    """输出文件夹不能含中文或空格（Alias 的读写接口不认）。返回原因，没问题返回空字符串。"""
    if not path:
        return "请先填写输出文件夹"
    if any(ord(c) > 126 or c == " " for c in path):
        return "输出文件夹的路径不能含中文或空格（Alias 的接口不认），例如可以用 C:\\AliasModelDiff_out"
    return ""


class PathEdit(QLineEdit):
    """可以把文件直接拖进来的输入框。"""

    def __init__(self, placeholder="", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.setText(os.path.normpath(urls[0].toLocalFile()))
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


class TextDialog(QDialog):
    """显示一段文字，可以一键复制（单个对象的诊断用）。"""

    def __init__(self, title, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        self.edit = QPlainTextEdit(text)
        self.edit.setReadOnly(True)
        self.edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        hint = QLabel("需要把这段文字发给开发会话时，点“复制全部”再粘贴。")
        hint.setObjectName("hint")
        row.addWidget(hint, 1)
        b = QPushButton("复制全部")
        b.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.edit.toPlainText()))
        row.addWidget(b)
        c = QPushButton("关闭")
        c.clicked.connect(self.accept)
        row.addWidget(c)
        lay.addLayout(row)

    def set_text(self, text):
        self.edit.setPlainText(text)


class MigrationDialog(QDialog):
    """上一个版本标记过的零件，在新版本里对应到哪个组不够确定时，请用户逐个确认。"""

    def __init__(self, migrations, parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认零件标记")
        self.resize(760, 420)
        lay = QVBoxLayout(self)
        lab = QLabel("旧版本里标记过的这些零件，在新版本里找到了可能对应的组，但不够确定。\n请勾选确实是同一个零件的，没勾的不会标记。")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.list = QListWidget()
        for m in migrations:
            it = QListWidgetItem("旧：%s\n新：%s\n（%s）" % (m.old_path, m.new_path, m.reason))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            it.setData(Qt.UserRole, m)
            self.list.addItem(it)
        lay.addWidget(self.list)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("确定")
        box.button(QDialogButtonBox.Cancel).setText("都不标记")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def chosen(self):
        return [self.list.item(k).data(Qt.UserRole) for k in range(self.list.count())
                if self.list.item(k).checkState() == Qt.Checked]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 860)
        self.data = None
        self.cfg = config.from_dict()
        self.run = runner.CliRun(self)
        self.run.line.connect(self._log)
        self.run.stage.connect(self._on_stage)
        self.run.progress.connect(self._on_progress)
        self.run.finished.connect(self._on_finished)
        self.task = ""                      # 正在跑的任务：diff / export / diag
        self.loader = None
        self.t_start = 0.0
        self._build()
        self._load_settings()
        self._update_enabled()

    # ================= 搭界面 =================
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(8)
        lay.addWidget(self._build_top())
        lay.addLayout(self._build_cards())
        lay.addWidget(self._build_middle(), 1)
        lay.addWidget(self._build_bottom())
        self.statusBar().showMessage("把旧版本和新版本的 .wire 文件选好（也可以直接拖进输入框），然后点“开始检测”。")

    def _build_top(self):
        box = QGroupBox("检测")
        g = QGridLayout(box)
        g.setHorizontalSpacing(8)
        self.ed_old = PathEdit("旧版本 .wire 文件（可以把文件拖到这里）")
        self.ed_new = PathEdit("新版本 .wire 文件（可以把文件拖到这里）")
        self.ed_out = PathEdit("输出文件夹（纯英文、不带空格的路径）")
        for r, (label, ed, pick) in enumerate((("旧版本文件", self.ed_old, lambda: self._pick_file(self.ed_old)),
                                               ("新版本文件", self.ed_new, lambda: self._pick_file(self.ed_new)),
                                               ("输出文件夹", self.ed_out, self._pick_dir))):
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(ed, r, 1)
            b = QPushButton("浏览…")
            b.clicked.connect(pick)
            g.addWidget(b, r, 2)
        right = QVBoxLayout()
        row = QHBoxLayout()
        row.addWidget(QLabel("容差"))
        self.cb_tol = QComboBox()
        for v in TOL_PRESETS:
            self.cb_tol.addItem("%g mm%s" % (v, "（默认）" if v == 0.01 else ""), v)
        self.cb_tol.addItem("自定义", None)
        self.cb_tol.currentIndexChanged.connect(self._tol_changed)
        row.addWidget(self.cb_tol)
        self.sp_tol = QDoubleSpinBox()
        self.sp_tol.setDecimals(4)
        self.sp_tol.setRange(0.0001, 100.0)
        self.sp_tol.setSingleStep(0.005)
        self.sp_tol.setValue(0.01)
        self.sp_tol.setSuffix(" mm")
        self.sp_tol.setEnabled(False)
        row.addWidget(self.sp_tol)
        right.addLayout(row)
        row = QHBoxLayout()
        self.bt_start = QPushButton("开始检测")
        self.bt_start.setObjectName("primary")
        self.bt_start.clicked.connect(self.start_diff)
        self.bt_cancel = QPushButton("取消")
        self.bt_cancel.clicked.connect(self.cancel)
        row.addWidget(self.bt_start, 1)
        row.addWidget(self.bt_cancel)
        right.addLayout(row)
        self.bt_open = QPushButton("打开上次的结果")
        self.bt_open.setToolTip("不重新检测，直接查看输出文件夹里已有的比较结果")
        self.bt_open.clicked.connect(lambda: self.load_run(self.ed_out.text().strip()))
        right.addWidget(self.bt_open)
        g.addLayout(right, 0, 3, 3, 1)
        g.setColumnStretch(1, 1)
        row = QHBoxLayout()
        self.lb_stage = QLabel("还没有开始")
        self.lb_stage.setObjectName("hint")
        self.lb_stage.setMinimumWidth(300)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        row.addWidget(self.lb_stage)
        row.addWidget(self.bar, 1)
        g.addLayout(row, 3, 0, 1, 4)
        return box

    def _build_cards(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.cards = {}
        for k in T.CARDS:
            b = QPushButton()
            b.setObjectName("card")
            b.setCheckable(True)
            b.setMinimumHeight(54)
            b.setChecked(k in T.DEFAULT_STATUSES)
            b.clicked.connect(lambda _=False, key=k: self._card_clicked(key))
            self.cards[k] = b
            row.addWidget(b, 1)
        self._set_cards(None)
        self.cards[R.DELETED].setToolTip("点这里查看删除清单")
        self.cards["NEEDS_REVIEW"].setToolTip("只看需要人工复核的对象")
        self.cards["ATTR_ONLY"].setToolTip("只看几何没变、只有名称、图层、材质等属性变了的对象")
        return row

    def _build_middle(self):
        split = QSplitter(Qt.Horizontal)
        self.tabs = QTabWidget()
        # --- 结果树 ---
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(6, 6, 6, 6)
        bar = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("按名称筛选")
        self.ed_search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self.apply_filter)
        self.ed_search.textChanged.connect(lambda _: self._search_timer.start())
        bar.addWidget(self.ed_search, 1)
        self.cb_kind = QComboBox()
        for k, zh in KIND_FILTERS:
            self.cb_kind.addItem(zh, k)
        self.cb_kind.currentIndexChanged.connect(self.apply_filter)
        bar.addWidget(self.cb_kind)
        self.cb_flag = QComboBox()
        for k, zh in FLAG_FILTERS:
            self.cb_flag.addItem(zh, k)
        self.cb_flag.currentIndexChanged.connect(self.apply_filter)
        bar.addWidget(self.cb_flag)
        b = QPushButton("全部展开")
        b.clicked.connect(self._expand_all)
        bar.addWidget(b)
        b = QPushButton("全部收起")
        b.clicked.connect(lambda: self.tree.collapseAll())
        bar.addWidget(b)
        v.addLayout(bar)
        self.model = ResultTreeModel()
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.selectionModel().currentChanged.connect(self._tree_current)
        h = self.tree.header()
        h.setStretchLastSection(False)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in ((1, 90), (2, 110), (3, 150), (4, 80)):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
            self.tree.setColumnWidth(c, w)
        v.addWidget(self.tree, 1)
        self.lb_shown = QLabel("")
        self.lb_shown.setObjectName("hint")
        v.addWidget(self.lb_shown)
        self.tabs.addTab(page, "结果树（新文件）")
        # --- 删除清单 ---
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(6, 6, 6, 6)
        self.ed_del = QLineEdit()
        self.ed_del.setPlaceholderText("按路径筛选")
        self.ed_del.setClearButtonEnabled(True)
        v.addWidget(self.ed_del)
        self.del_model = DeletedModel()
        self.ed_del.textChanged.connect(self.del_model.set_text)
        self.tbl_del = QTableView()
        self.tbl_del.setModel(self.del_model)
        self.tbl_del.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_del.verticalHeader().setVisible(False)
        self.tbl_del.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_del.selectionModel().currentChanged.connect(self._del_current)
        v.addWidget(self.tbl_del, 1)
        self.tabs.addTab(page, "删除清单（旧文件）")
        # --- 日志 ---
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.tabs.addTab(self.log, "日志")
        split.addWidget(self.tabs)
        self.detail = QTextBrowser()
        self.detail.setOpenLinks(False)
        self.detail.setHtml(self._empty_detail())
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([820, 500])
        return split

    def _build_bottom(self):
        box = QGroupBox("导出")
        g = QGridLayout(box)
        g.addWidget(QLabel("导出内容"), 0, 0)
        self.cb_mode = QComboBox()
        for k, zh in MODES:
            self.cb_mode.addItem(zh, k)
        self.cb_mode.currentIndexChanged.connect(self._mode_changed)
        g.addWidget(self.cb_mode, 0, 1)
        g.addWidget(QLabel("导出范围"), 0, 2)
        self.cb_gran = QComboBox()
        for k, zh in GRANS:
            self.cb_gran.addItem(zh, k)
        self.cb_gran.currentIndexChanged.connect(self._export_summary)
        g.addWidget(self.cb_gran, 0, 3)
        opts = QHBoxLayout()
        self.ck_attr = QCheckBox("同时导出仅属性变化的对象")
        self.ck_color = QCheckBox("差异着色")
        self.ck_color.setToolTip("新增标绿色、修改标橙色。只在 Alias 的 Multi Color 显示模式下看得到，不会带进 VRED。")
        self.ck_deleted = QCheckBox("另外导出“已删除对象”文件")
        self.ck_deleted.setToolTip("从旧文件里只保留被删除的对象，另存为 <旧文件名>_Deleted.wire")
        for c in (self.ck_attr, self.ck_color, self.ck_deleted):
            c.toggled.connect(self._export_summary)
            opts.addWidget(c)
        opts.addStretch(1)
        g.addLayout(opts, 1, 0, 1, 4)
        self.lb_export = QLabel("")
        self.lb_export.setObjectName("hint")
        self.lb_export.setWordWrap(True)
        g.addWidget(self.lb_export, 2, 0, 1, 4)
        col = QVBoxLayout()
        self.bt_export = QPushButton("导出")
        self.bt_export.setObjectName("primary")
        self.bt_export.clicked.connect(self.start_export)
        col.addWidget(self.bt_export)
        self.bt_report = QPushButton("打开网页报告")
        self.bt_report.clicked.connect(self.open_report)
        col.addWidget(self.bt_report)
        self.bt_folder = QPushButton("打开输出文件夹")
        self.bt_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self._run_dir())))
        col.addWidget(self.bt_folder)
        g.addLayout(col, 0, 4, 3, 1)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        return box

    # ================= 设置 =================
    def _settings_path(self):
        return os.path.join(app_dir(), "gui_settings.json")

    def _load_settings(self):
        s = {}
        try:
            with open(self._settings_path(), "r", encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            pass
        self.ed_old.setText(s.get("old", ""))
        self.ed_new.setText(s.get("new", ""))
        self.ed_out.setText(s.get("out") or default_out_dir())
        self.set_tolerance(float(s.get("tol", 0.01)))

    def _save_settings(self):
        try:
            os.makedirs(app_dir(), exist_ok=True)
            with open(self._settings_path(), "w", encoding="utf-8") as f:
                json.dump({"old": self.ed_old.text(), "new": self.ed_new.text(), "out": self.ed_out.text(),
                           "tol": self.tolerance()}, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def tolerance(self):
        v = self.cb_tol.currentData()
        return float(self.sp_tol.value() if v is None else v)

    def set_tolerance(self, v):
        for k in range(self.cb_tol.count()):
            d = self.cb_tol.itemData(k)
            if d is not None and abs(d - v) < 1e-12:
                self.cb_tol.setCurrentIndex(k)
                return
        self.cb_tol.setCurrentIndex(self.cb_tol.count() - 1)
        self.sp_tol.setValue(v)

    def _tol_changed(self):
        v = self.cb_tol.currentData()
        self.sp_tol.setEnabled(v is None)
        if v is not None:
            self.sp_tol.setValue(v)

    def _pick_file(self, edit):
        start = os.path.dirname(edit.text()) if edit.text() else ""
        p, _ = QFileDialog.getOpenFileName(self, "选择 .wire 文件", start, "Alias 文件 (*.wire);;所有文件 (*)")
        if p:
            edit.setText(os.path.normpath(p))

    def _pick_dir(self):
        p = QFileDialog.getExistingDirectory(self, "选择输出文件夹", self.ed_out.text())
        if p:
            self.ed_out.setText(os.path.normpath(p))

    def _run_dir(self):
        return self.data.run_dir if self.data is not None else self.ed_out.text().strip()

    # ================= 任务：检测 =================
    def _busy(self):
        return self.run.running() or (self.loader is not None and self.loader.isRunning())

    def _update_enabled(self):
        busy = self._busy()
        self.bt_start.setEnabled(not busy)
        self.bt_open.setEnabled(not busy)
        self.bt_cancel.setEnabled(self.run.running())
        has = self.data is not None
        self.bt_export.setEnabled(has and not busy)
        self.bt_report.setEnabled(has and os.path.isfile(os.path.join(self._run_dir(), "diff_report.html")))
        self.bt_folder.setEnabled(os.path.isdir(self._run_dir()))

    def _log(self, text):
        self.log.appendPlainText(text)

    def start_diff(self):
        old, new, out = self.ed_old.text().strip().strip('"'), self.ed_new.text().strip().strip('"'), self.ed_out.text().strip().strip('"')
        for label, p in (("旧版本文件", old), ("新版本文件", new)):
            if not os.path.isfile(p):
                QMessageBox.warning(self, APP_NAME, "找不到%s：\n%s" % (label, p or "（还没有选择）"))
                return
        why = bad_out_dir(out)
        if why:
            QMessageBox.warning(self, APP_NAME, why)
            return
        if os.path.normcase(os.path.abspath(old)) == os.path.normcase(os.path.abspath(new)):
            if QMessageBox.question(self, APP_NAME, "旧版本和新版本选的是同一个文件，结果会是“全部未变化”。仍然继续吗？") != QMessageBox.Yes:
                return
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, "建不了输出文件夹：\n%s" % e)
            return
        self._save_settings()
        self.task = "diff"
        self.t_start = time.time()
        self.log.clear()
        self._log("开始检测：容差 %g mm" % self.tolerance())
        self.tabs.setCurrentWidget(self.log)
        self.bar.setRange(0, 0)
        self.lb_stage.setText("第 1 步 / 共 2 步：读取两个文件（读过的文件会直接用缓存）")
        self.run.start("diff", ["--old", old, "--new", new, "--out", out, "--tol", repr(self.tolerance()), "--no-export"])
        self._update_enabled()

    def cancel(self):
        if self.run.running():
            self._log("正在取消 …")
            self._cancelled = True
            self.run.cancel()

    def _on_stage(self, k, n, text):
        if self.task == "diff":
            self.bar.setRange(0, 0)
            self.lb_stage.setText("第 %d 步 / 共 2 步：%s" % (min(k, 2), "读取两个文件（读过的文件会直接用缓存）" if k == 1 else "配对并比较"))
        elif self.task == "export":
            self.lb_stage.setText("正在导出 …")

    def _on_progress(self, done, total):
        if self.task == "diff" and total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.lb_stage.setText("第 2 步 / 共 2 步：配对并比较（已比较 %d / %d 对）" % (done, total))

    def _on_finished(self, code):
        task, self.task = self.task, ""
        cancelled, self._cancelled = getattr(self, "_cancelled", False), False
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        secs = time.time() - self.t_start
        if cancelled:
            self.lb_stage.setText("已取消")
            self._update_enabled()
            return
        if task == "diff":
            out = self.ed_out.text().strip().strip('"')
            if code == 0 and os.path.isfile(os.path.join(out, "diff_result.json")) and self._result_is_fresh(out):
                self.lb_stage.setText("检测完成，用时 %s，正在载入结果 …" % _dur(secs))
                self.load_run(out, after_diff=True)
            else:
                self.lb_stage.setText("检测没有完成")
                self.tabs.setCurrentWidget(self.log)
                QMessageBox.warning(self, APP_NAME, "检测没有完成。原因见“日志”页；也可以把输出文件夹里的 diff_report_part1.txt 发给开发会话。")
        elif task == "export":
            self._export_done(code, secs)
        elif task == "diag":
            self._diag_done(code)
        self._update_enabled()

    def _result_is_fresh(self, out):
        try:
            return os.path.getmtime(os.path.join(out, "diff_result.json")) >= self.t_start - 2
        except OSError:
            return False

    # ================= 载入结果 =================
    def load_run(self, run_dir, after_diff=False):
        run_dir = (run_dir or "").strip().strip('"')
        if not os.path.isfile(os.path.join(run_dir, "diff_result.json")):
            QMessageBox.information(self, APP_NAME, "这个文件夹里还没有比较结果：\n%s\n\n请先点“开始检测”。" % run_dir)
            return
        self.bar.setRange(0, 0)
        if not after_diff:
            self.lb_stage.setText("正在载入结果 …")
        self.loader = runner.LoadThread(run_dir, os.path.join(app_dir(), "parts"), self)
        self.loader.loaded.connect(self._loaded)
        self.loader.failed.connect(self._load_failed)
        self.loader.finished.connect(self._update_enabled)
        self.loader.start()
        self._update_enabled()

    def _load_failed(self, why):
        self.bar.setRange(0, 100)
        self.lb_stage.setText("载入结果失败")
        QMessageBox.warning(self, APP_NAME, "载入结果失败：\n%s" % why)

    def _loaded(self, data):
        self.set_data(data)
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        cnt = data.counts()
        changed = sum(cnt[s] for s in T.CHANGED)
        self.lb_stage.setText("结果已载入：有变化 %d 个，删除 %d 个，待复核 %d 个" % (changed, cnt[R.DELETED], cnt["NEEDS_REVIEW"]))
        self.statusBar().showMessage("结果文件夹：%s" % data.run_dir)
        w = (data.result.meta.get("wires") or {})
        if w.get("old") and not self.ed_old.text():
            self.ed_old.setText(w["old"])
        if w.get("new") and not self.ed_new.text():
            self.ed_new.setText(w["new"])
        self._handle_migrations(data)

    def set_data(self, data):
        self.data = data
        self.model.set_checkable(self.cb_mode.currentData() == "manual")
        self.model.set_data(data)
        self.del_model.set_items(data.deleted, self.ed_del.text())
        self._set_cards(data.counts())
        self.detail.setHtml(self._empty_detail())
        self.apply_filter()
        self.tabs.setCurrentIndex(0)
        if self.cb_mode.currentData() == "manual":
            data.check_defaults(self._export_cfg())
        self._export_summary()
        self._update_enabled()

    def _handle_migrations(self, data):
        ms = getattr(data, "migrations", None) or []
        if not ms:
            return
        sure = [m for m in ms if m.certain]
        unsure = [m for m in ms if not m.certain and m.new_key is not None]
        lost = [m for m in ms if m.new_key is None]
        self._log("零件标记：从旧版本自动带过来 %d 个，需要确认 %d 个，找不到对应的 %d 个" % (len(sure), len(unsure), len(lost)))
        for m in lost:
            self._log("  找不到对应：%s（%s）" % (m.old_path, m.reason))
        if unsure:
            dlg = MigrationDialog(unsure, self)
            if dlg.exec() == QDialog.Accepted:
                for m in dlg.chosen():
                    i = data.index.get(tuple(m.new_key))
                    if i is not None:
                        data.mark_part(i, PT.SOURCE_MEMORY)
        runner.save_parts(data)
        self.model.refresh()

    # ================= 卡片和筛选 =================
    def _set_cards(self, cnt):
        for k, b in self.cards.items():
            n = "–" if cnt is None else str(cnt[k])
            b.setText("%s\n%s" % (n, T.CARD_ZH[k]))
            b.setStyleSheet("QPushButton#card { color: %s; font-weight: bold; }" % STATUS_COLOR[k])

    def _card_clicked(self, key):
        if key == R.DELETED:
            self.cards[key].setChecked(False)
            self.tabs.setCurrentIndex(1)
            return
        if key in ("NEEDS_REVIEW", "ATTR_ONLY") and self.cards[key].isChecked():
            other = "ATTR_ONLY" if key == "NEEDS_REVIEW" else "NEEDS_REVIEW"
            self.cards[other].setChecked(False)
            if key == "ATTR_ONLY":                    # 仅属性变化的对象都在“未变化 / 容差内”里，顺手把这两类打开
                self.cards[R.UNCHANGED].setChecked(True)
                self.cards[R.WITHIN_TOL].setChecked(True)
        self.tabs.setCurrentIndex(0)
        self.apply_filter()

    def current_filter(self):
        statuses = [s for s in R.STATUSES if s != R.DELETED and self.cards[s].isChecked()]
        kind = self.cb_kind.currentData()
        flag = self.cb_flag.currentData()
        return T.Filter(statuses, [kind] if kind else None, self.cards["NEEDS_REVIEW"].isChecked(),
                        self.cards["ATTR_ONLY"].isChecked(), [flag] if flag else (), self.ed_search.text())

    def apply_filter(self):
        if self.data is None:
            self.lb_shown.setText("")
            return
        n = self.model.set_filter(self.current_filter())
        total = sum(self.data.leaves[r] for r in self.data.roots)
        self.lb_shown.setText("显示 %d 个对象（新文件共 %d 个参与比较的对象）。点上面的数字卡片可以显示或隐藏某一类。" % (n, total))
        if n <= 2000:
            self.tree.expandAll()
        else:
            self.tree.expandToDepth(0)

    def _expand_all(self):
        if self.data is not None and self.data.nvisible > 20000:
            if QMessageBox.question(self, APP_NAME, "当前显示 %d 个对象，全部展开会比较慢。继续吗？" % self.data.nvisible) != QMessageBox.Yes:
                return
        self.tree.expandAll()

    # ================= 详情 =================
    def _empty_detail(self):
        return "<p style='color:#57606a'>在左边选中一个对象，这里会显示它的详细比较结果。</p>"

    def _tree_current(self, cur, _prev=None):
        if self.data is None or not cur.isValid():
            return
        self.detail.setHtml(self.detail_html(cur.internalId()))

    def _del_current(self, cur, _prev=None):
        if cur.isValid():
            it = self.del_model.shown[cur.row()]
            self.detail.setHtml(self._item_html(it, it.old_path.split("/")[-1], None))

    def detail_html(self, i):
        d = self.data
        if d.is_group(i):
            rows = [("路径", d.path(i)), ("里面参与比较的对象", str(d.leaves[i])), ("其中有变化的", str(d.changed[i])),
                    ("其中待复核的", str(d.review[i])),
                    ("零件标记", ("是（%s）" % PT.SOURCE_ZH.get(d.parts.source.get(d.key[i]), "用户标记")) if d.is_part(i) else "否")]
            return _table("组：" + d.name[i], "#1f2328", rows) + "<p style='color:#57606a'>在组上点右键可以“标记为零件”。按零件级导出时，零件里只要有变化，整个零件都会导出。</p>"
        it = d.item[i]
        if it is None:
            return _table(d.name[i], "#57606a", [("路径", d.path(i)), ("种类", T.KIND_ZH.get(d.kind[i], d.kind[i])),
                                                ("说明", "这类对象第一版只统计数量，不参与比较")])
        return self._item_html(it, d.name[i], i)

    def _item_html(self, it, name, i):
        m = it.metrics or {}
        tol = (self.data.result.meta.get("dist_tol") if self.data else None) or self.tolerance()
        rows = [("结论", "<b style='color:%s'>%s</b>" % (STATUS_COLOR[it.status], R.STATUS_ZH[it.status])),
                ("种类", T.KIND_ZH.get(it.kind, it.kind))]
        if it.flags:
            rows.append(("标记", "、".join(T.FLAG_ZH[f] for f in it.flags)))
        if it.max_dev is not None and it.status not in (R.ADDED, R.DELETED):
            rows.append(("最大偏差", "%s mm（容差 %g mm）%s" % (fmt_num(it.max_dev, 6), tol, "，严格证明的上界" if it.proven and it.max_dev else "")))
        for key, zh, unit in (("base_rms", "平均偏差（RMS）", "mm"), ("normal_max", "法线最大夹角", "度"), ("boundary_max", "裁剪边界最大偏差", "mm")):
            if m.get(key) is not None:
                rows.append((zh, "%s %s" % (fmt_num(m[key], 6), unit)))
        if it.new_path:
            rows.append(("新文件里的路径", html.escape(it.new_path)))
        if it.old_path:
            rows.append(("旧文件里的路径", html.escape(it.old_path) if it.old_path != it.new_path else "和新文件相同"))
        if it.confidence is not None and it.old_key is not None and it.new_key is not None:
            rows.append(("配对置信度", "%.0f%%" % (100.0 * it.confidence)))
        if i is not None:
            d = self.data
            if d.layer[i] or d.shader[i]:
                rows.append(("图层 / 材质", "%s / %s" % (html.escape(str(d.layer[i] or "-")), html.escape(str(d.shader[i] or "-")))))
            p, source = d.part_of(i)
            rows.append(("所属零件", "%s（%s）" % (html.escape(d.path(p)), PT.SOURCE_ZH[source]) if p is not None else "没有上级组，自己就是导出单位"))
            root = d.export_root(i, self.cb_gran.currentData())
            adj = d.adjust.get(i, 0)
            rows.append(("导出时带出", html.escape(d.path(root)) + ("（已手动%s %d 级）" % ("向上扩展" if adj > 0 else "收回", abs(adj)) if adj else "")))
        if it.note:
            rows.append(("备注", html.escape(it.note)))
        extra = sorted(k for k in m if k not in ("base_rms", "normal_max", "boundary_max"))
        if extra:
            rows.append(("其它指标", "<br>".join("%s = %s" % (html.escape(k), fmt_num(m[k], 6)) for k in extra)))
        return _table(name, STATUS_COLOR[it.status], rows)

    # ================= 右键菜单 =================
    def _tree_menu(self, pos):
        idx = self.tree.indexAt(pos)
        if not idx.isValid() or self.data is None:
            return
        d, i = self.data, idx.internalId()
        menu = QMenu(self)
        if d.is_group(i):
            if d.is_part(i):
                menu.addAction("取消零件标记", lambda: self._mark(i, False))
            else:
                menu.addAction("标记为零件", lambda: self._mark(i, True))
            if self.model.checkable:
                menu.addSeparator()
                menu.addAction("勾选这个组里显示的全部对象", lambda: self._check(i, True))
                menu.addAction("取消勾选这个组里的对象", lambda: self._check(i, False))
        elif d.item[i] is not None:
            a = menu.addAction("向上扩展一级（导出时多带上一层）", lambda: self._adjust(i, +1))
            a.setEnabled(d.export_root(i, self.cb_gran.currentData()) != d.index.get(d.key[i][:1]))
            a = menu.addAction("收回一级", lambda: self._adjust(i, -1))
            a.setEnabled(d.export_root(i, self.cb_gran.currentData()) != i)
            menu.addSeparator()
            a = menu.addAction("生成该对象的诊断文本", lambda: self.start_diag(i))
            a.setEnabled(not self._busy() and d.item[i].status not in (R.ADDED,))
        menu.addSeparator()
        menu.addAction("复制路径", lambda: QGuiApplication.clipboard().setText(d.path(i)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _mark(self, i, on):
        (self.data.mark_part if on else self.data.unmark_part)(i)
        runner.save_parts(self.data)
        self.model.refresh()
        self._tree_current(self.tree.currentIndex())
        self._export_summary()

    def _check(self, i, on):
        self.data.set_checked(i, on)
        self.model.refresh()
        self._export_summary()

    def _adjust(self, i, delta):
        self.data.adjust_level(i, delta)
        self.model.refresh()
        self._tree_current(self.model.index_of(i))
        self._export_summary()

    # ================= 导出 =================
    def _export_cfg(self):
        ex = dict(self.cfg["export"])
        ex.update(mode=self.cb_mode.currentData(), granularity=self.cb_gran.currentData(),
                  export_attr_only_changes=self.ck_attr.isChecked(), tag_diff_color=self.ck_color.isChecked(),
                  export_deleted_wire=self.ck_deleted.isChecked())
        return ex

    def _mode_changed(self):
        manual = self.cb_mode.currentData() == "manual"
        if self.data is not None and manual and self.data.nchecked_total() == 0:
            self.data.check_defaults(self._export_cfg())
        self.model.set_checkable(manual)
        self.ck_attr.setEnabled(self.cb_mode.currentData() == "all")
        if self.data is not None:
            self.apply_filter()
        self._export_summary()

    def export_count(self):
        """按当前设置会选中多少个对象（不含零件级带出的其它对象）。"""
        if self.data is None:
            return 0
        ex = self._export_cfg()
        mode = ex["mode"]
        if mode == "manual":
            return self.data.nchecked_total()
        cnt = self.data.counts()
        if mode == "added":
            return cnt[R.ADDED]
        if mode == "modified":
            return sum(cnt[s] for s in R.MODIFIED_STATUSES)
        return sum(1 for it in self.data.result.items if R.exported_by_default(it, ex))

    def _export_summary(self, *_):
        if self.data is None:
            self.lb_export.setText("检测完成后，在这里选择要导出哪些对象。导出的是新文件的一个副本，只保留选中的对象，原文件不会被改动。")
            return
        n = self.export_count()
        new = (self.data.result.meta.get("wires") or {}).get("new", "")
        stem = os.path.splitext(os.path.basename(new))[0] or "新文件名"
        text = "将导出 %d 个对象%s，保存为 %s" % (
            n, "（按零件级导出时，同一零件里的其它对象也会一起带出）" if self.cb_gran.currentData() == "part" else "",
            os.path.join(self._run_dir(), stem + "_Diff.wire"))
        if self.cb_mode.currentData() == "manual":
            text += "。在结果树里勾选要导出的对象；勾选一个组等于勾选它下面当前显示的全部对象。"
        if self.data.adjust:
            text += " 有 %d 个对象手动调整过导出范围。" % len(self.data.adjust)
        self.lb_export.setText(text)

    def start_export(self):
        if self.data is None or self._busy():
            return
        if not (self.data.result.meta.get("wires") or {}).get("new"):
            QMessageBox.information(self, APP_NAME, "这份结果是旧版本程序生成的，里面没有记录原文件的位置。请点“开始检测”重新检测一次（文件读过，会很快）。")
            return
        if self.export_count() == 0 and not self.ck_deleted.isChecked():
            QMessageBox.information(self, APP_NAME, "按当前设置没有要导出的对象。")
            return
        run_dir = self.data.run_dir
        runner.save_parts(self.data)
        sel = self.data.selection(self._export_cfg(), getattr(self.data, "parts_path", ""))
        sel_path = os.path.join(run_dir, "export_selection.json")
        with open(sel_path, "w", encoding="utf-8") as f:
            json.dump(sel, f, ensure_ascii=False)
        args = ["--run-dir", run_dir, "--selection", sel_path]
        self.task = "export"
        self.t_start = time.time()
        self._log("")
        self._log("开始导出 …")
        self.bar.setRange(0, 0)
        self.lb_stage.setText("正在导出 …")
        self.run.start("export", args)
        self._update_enabled()

    def _export_done(self, code, secs):
        lines = [x for x in self.run.output if x[:3] in ("X01", "D04", "D05", "D06")]
        ok = code == 0 and any(x.startswith("D05 PASS") for x in lines)
        skipped = any(x.startswith("D04 SKIP") for x in lines)
        self.last_export_ok = ok
        if ok:
            self.lb_stage.setText("导出完成并通过自检，用时 %s" % _dur(secs))
            files = [n for n in sorted(os.listdir(self.data.run_dir)) if n.endswith(("_Diff.wire", "_Deleted.wire"))
                     and os.path.getmtime(os.path.join(self.data.run_dir, n)) >= self.t_start - 2]
            QMessageBox.information(self, APP_NAME, "导出完成，并且已经重新打开导出文件核对过（对象的几何、图层、材质都和原文件一致）。\n\n文件夹：%s\n文件：%s" % (
                self.data.run_dir, "、".join(files) or "（见文件夹）"))
        else:
            self.lb_stage.setText("没有可导出的对象" if skipped and code == 0 else "导出没有成功")
            self.tabs.setCurrentWidget(self.log)
            QMessageBox.warning(self, APP_NAME, "导出没有成功：\n\n%s\n\n详细原因见“日志”页和输出文件夹里的 export_report_part1.txt。" % "\n".join(lines[-4:]))

    def open_report(self):
        p = os.path.join(self._run_dir(), "diff_report.html")
        if os.path.isfile(p):
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    # ================= 单个对象诊断 =================
    def start_diag(self, i):
        it = self.data.item[i]
        self.task = "diag"
        self._diag_title = "诊断：%s" % self.data.name[i]
        self.lb_stage.setText("正在生成诊断文本 …")
        self.bar.setRange(0, 0)
        self.run.start("diag", ["--run-dir", self.data.run_dir, "--node", it.new_path or it.old_path])
        self._update_enabled()

    def _diag_done(self, code):
        self.lb_stage.setText("诊断文本已生成" if code == 0 else "诊断没有成功")
        p = os.path.join(self.data.run_dir, "diag_report_part1.txt")
        text = "\n".join(self.run.output)
        if code == 0 and os.path.isfile(p):
            with open(p, "r", encoding="utf-8-sig") as f:
                text = f.read()
        self.diag_text = text
        if not os.environ.get("AMD_GUI_NO_DIALOG"):
            TextDialog(self._diag_title, text, self).exec()

    def closeEvent(self, e):
        if self.run.running():
            if QMessageBox.question(self, APP_NAME, "任务还在运行，确定要关闭并取消它吗？") != QMessageBox.Yes:
                e.ignore()
                return
            self.run.cancel()
        self._save_settings()
        super().closeEvent(e)


def _dur(s):
    return "%d 秒" % round(s) if s < 90 else "%d 分 %d 秒" % (s // 60, round(s % 60))


def _table(title, color, rows):
    body = "".join("<tr><td style='color:#57606a;padding:4px 14px 4px 0;white-space:nowrap' valign='top'>%s</td>"
                   "<td style='padding:4px 0'>%s</td></tr>" % (k, v) for k, v in rows)
    return "<h3 style='color:%s;margin:4px 0 8px 0'>%s</h3><table cellspacing='0'>%s</table>" % (color, html.escape(title), body)
