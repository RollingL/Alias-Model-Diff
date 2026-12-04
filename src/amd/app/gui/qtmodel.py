# -*- coding: utf-8 -*-
"""结果树和删除清单的 Qt 模型（开发方案第 10.9 节）。

结果树用 QAbstractItemModel 按需取数：视图只会问它展开了的那些组，所以 20 万个节点也不卡。
数据全部在 treedata.TreeData 里，这里只负责把它翻译给 Qt。
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractItemModel, QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont

from amd.app.gui import treedata as T
from amd.diff import result as R

STATUS_COLOR = {R.UNCHANGED: "#8b929c", R.WITHIN_TOL: "#5f6773", R.MOVED: "#2563eb", R.GEOMETRY_MODIFIED: "#ea580c",
                R.TRIM_MODIFIED: "#b7791f", R.ADDED: "#16a34a", R.DELETED: "#dc2626",
                "NEEDS_REVIEW": "#9333ea", "ATTR_ONLY": "#0e7490"}
HEADERS = ("名称", "结论", "最大偏差 mm", "标记", "种类")


def fmt_num(x, sig=4):
    return "" if x is None else "%.*g" % (sig, x)


class ResultTreeModel(QAbstractItemModel):
    def __init__(self, data=None, parent=None):
        super().__init__(parent)
        self.d = data
        self.checkable = False
        self._brush = {k: QBrush(QColor(v)) for k, v in STATUS_COLOR.items()}
        self._bold = QFont()
        self._bold.setBold(True)

    # ---- 换数据、换筛选 ----
    def set_data(self, data):
        self.beginResetModel()
        self.d = data
        self.endResetModel()

    def set_filter(self, flt):
        if self.d is None:
            return 0
        self.beginResetModel()
        n = self.d.apply_filter(flt)
        self.endResetModel()
        return n

    def set_checkable(self, on):
        if on != self.checkable:
            self.beginResetModel()
            self.checkable = on
            self.endResetModel()

    def refresh(self):
        """勾选、零件标记之类的显示变了，但结构没变。"""
        self.layoutAboutToBeChanged.emit()
        self.layoutChanged.emit()

    # ---- Qt 接口 ----
    def node(self, index):
        return index.internalId() if index.isValid() else -1

    def index_of(self, i, column=0):
        if i < 0 or self.d is None or not self.d.visible[i]:
            return QModelIndex()
        return self.createIndex(self.d.row_of(i), column, i)

    def index(self, row, column, parent=QModelIndex()):
        if self.d is None or column < 0 or column >= len(HEADERS) or row < 0:
            return QModelIndex()
        if parent.isValid() and parent.column() != 0:
            return QModelIndex()
        kids = self.d.vis_children(self.node(parent))
        if row >= len(kids):
            return QModelIndex()
        return self.createIndex(row, column, kids[row])

    def parent(self, index):
        if not index.isValid() or self.d is None:
            return QModelIndex()
        p = self.d.parent[index.internalId()]
        if p < 0:
            return QModelIndex()
        return self.createIndex(self.d.row_of(p), 0, p)

    def rowCount(self, parent=QModelIndex()):
        if self.d is None or (parent.isValid() and parent.column() != 0):
            return 0
        i = self.node(parent)
        if i >= 0 and not self.d.children[i]:
            return 0
        return len(self.d.vis_children(i))

    def hasChildren(self, parent=QModelIndex()):
        if self.d is None:
            return False
        i = self.node(parent)
        return bool(self.d.roots) if i < 0 else bool(self.d.children[i])

    def columnCount(self, parent=QModelIndex()):
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return HEADERS[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.checkable and index.column() == 0:
            f |= Qt.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or self.d is None:
            return None
        d, i, col = self.d, index.internalId(), index.column()
        it = d.item[i]
        if role == Qt.DisplayRole:
            if col == 0:
                name = d.name[i] or "(无名称)"
                if d.kind[i] == "group":
                    mark = "〔零件〕" if d.is_part(i) else ""
                    return "%s%s  （变化 %d / 共 %d）" % (mark, name, d.changed[i], d.leaves[i])
                adj = d.adjust.get(i)
                return name + ("  ⬆%d" % adj if adj and adj > 0 else ("  ⬇%d" % -adj if adj else ""))
            if it is None:
                return T.KIND_ZH.get(d.kind[i], d.kind[i]) if col == 4 else None
            if col == 1:
                return R.STATUS_ZH[it.status]
            if col == 2:
                return fmt_num(it.max_dev) if it.status != R.UNCHANGED else ""
            if col == 3:
                return "、".join(T.FLAG_ZH[f] for f in it.flags)
            if col == 4:
                return T.KIND_ZH.get(it.kind, it.kind)
        elif role == Qt.ForegroundRole:
            if it is not None and col <= 1:
                return self._brush[it.status]
            if it is not None and col == 3 and R.NEEDS_REVIEW in it.flags:
                return self._brush["NEEDS_REVIEW"]
        elif role == Qt.FontRole:
            if col == 0 and d.kind[i] == "group" and d.is_part(i):
                return self._bold
        elif role == Qt.CheckStateRole and col == 0 and self.checkable:
            if d.kind[i] == "group" and d.leaves[i] == 0:
                return None
            return (Qt.Unchecked, Qt.PartiallyChecked, Qt.Checked)[d.check_state(i)]
        elif role == Qt.TextAlignmentRole and col == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        elif role == Qt.ToolTipRole and col == 0:
            return d.path(i)
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.CheckStateRole or not index.isValid() or self.d is None:
            return False
        i = index.internalId()
        on = self.d.check_state(i) != 2
        self.d.set_checked(i, on)
        self.refresh()
        return True


DEL_HEADERS = ("旧文件里的路径", "种类", "备注")


class DeletedModel(QAbstractTableModel):
    """删除清单：旧文件里有、新文件里找不到的对象。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items, self.shown = [], []

    def set_items(self, items, text=""):
        self.beginResetModel()
        self.items = list(items)
        t = (text or "").strip().lower()
        self.shown = [it for it in self.items if not t or t in (it.old_path or "").lower()]
        self.endResetModel()

    def set_text(self, text):
        self.set_items(self.items, text)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.shown)

    def columnCount(self, parent=QModelIndex()):
        return len(DEL_HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return DEL_HEADERS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role != Qt.DisplayRole:
            return None
        it = self.shown[index.row()]
        return (it.old_path or "", T.KIND_ZH.get(it.kind, it.kind), it.note or "")[index.column()]
