# -*- coding: utf-8 -*-
"""现代扁平主题（浅色，主色蓝青）。"""

PRIMARY = "#2563eb"
PRIMARY_DARK = "#1d4ed8"
BG = "#f5f7fa"
CARD = "#ffffff"
BORDER = "#e2e8f0"
TEXT = "#1e293b"
MUTED = "#64748b"
SUCCESS = "#16a34a"
DANGER = "#dc2626"

QSS = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 13px;
}}
/* 标签默认透明，避免在卡片/状态栏/导航栏里出现灰色底块 */
QLabel {{ background: transparent; }}
QFrame#Card, QGroupBox {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QGroupBox {{
    margin-top: 14px;
    padding: 10px 10px 8px 10px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px; padding: 0 4px;
    color: {PRIMARY};
}}
QLabel#H1 {{ font-size: 18px; font-weight: bold; }}
QLabel#Hint {{ color: {MUTED}; }}

QPushButton {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 16px;
}}
QPushButton:hover {{ border-color: {PRIMARY}; color: {PRIMARY}; }}
QPushButton:pressed {{ background: #eef2ff; }}
QPushButton:disabled {{ color: #94a3b8; border-color: {BORDER}; }}
QPushButton#Primary {{
    background: {PRIMARY}; color: white; border: none; font-weight: bold;
}}
QPushButton#Primary:hover {{ background: {PRIMARY_DARK}; color: white; }}
QPushButton:checked {{
    background: {PRIMARY}; color: white; border: 1px solid {PRIMARY}; font-weight: bold;
}}
QPushButton#Danger {{ background: white; color: {DANGER}; border-color: #fecaca; }}
QPushButton#Danger:hover {{ background: #fef2f2; }}

QFrame#TopBar, QFrame#BottomBar {{
    background: {CARD};
    border: none;
    border-bottom: 1px solid {BORDER};
}}
QFrame#LogPanel, QFrame#ControlPanel {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QSplitter::handle {{
    background: {BORDER};
    width: 4px;
    border-radius: 2px;
}}
QSplitter::handle:hover {{
    background: {PRIMARY};
}}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: white;
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px 8px;
    selection-background-color: {PRIMARY};
}}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {PRIMARY}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: white; border: 1px solid {BORDER};
    selection-background-color: #dbeafe; selection-color: {TEXT};
}}

QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 10px; background: {BG}; }}
QTabBar::tab {{
    background: transparent; padding: 9px 22px; margin-right: 4px;
    border-radius: 8px; color: {MUTED}; font-weight: bold;
}}
QTabBar::tab:selected {{ background: white; color: {PRIMARY}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; }}

QTableView {{
    background: white; border: 1px solid {BORDER}; border-radius: 10px;
    gridline-color: {BORDER}; selection-background-color: #dbeafe;
    selection-color: {TEXT};
}}
QHeaderView::section {{
    background: #f8fafc; padding: 8px; border: none;
    border-bottom: 1px solid {BORDER}; font-weight: bold;
}}
QTableView QTableCornerButton::section {{ background: #f8fafc; border: none; }}

QProgressBar {{
    background: #e2e8f0; border: none; border-radius: 6px; height: 10px;
    text-align: center;
}}
QProgressBar::chunk {{ background: {PRIMARY}; border-radius: 6px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #cbd5e1; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #94a3b8; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #cbd5e1; border-radius: 5px; min-width: 30px; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 4px; border: 1px solid {BORDER}; background: white; }}
QCheckBox::indicator:checked {{ background: {PRIMARY}; border-color: {PRIMARY};
    image: none; }}
QToolTip {{ background: {TEXT}; color: white; border: none; padding: 4px 6px; }}

QToolButton {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 14px;
    color: {TEXT};
}}
QToolButton:hover {{ border-color: {PRIMARY}; color: {PRIMARY}; }}
QToolButton:pressed {{ background: #eef2ff; }}
QToolButton:disabled {{ color: #94a3b8; border-color: {BORDER}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QMenu {{
    background: white; border: 1px solid {BORDER};
    border-radius: 8px; padding: 6px;
}}
QMenu::item {{ padding: 7px 22px 7px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: #dbeafe; color: {TEXT}; }}
QMenu::item:disabled {{ color: #94a3b8; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}

QListWidget {{
    background: white; border: 1px solid {BORDER};
    border-radius: 8px; padding: 4px;
}}
QListWidget::item {{ padding: 6px 6px; border-radius: 6px; }}
QListWidget::item:selected {{ background: #dbeafe; color: {TEXT}; }}

/* ---------- 菜单栏 ---------- */
QMenuBar {{
    background: {CARD};
    border-bottom: 1px solid {BORDER};
    padding: 3px 6px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 6px 12px;
    border-radius: 6px;
}}
QMenuBar::item:selected {{ background: #eef2ff; color: {PRIMARY}; }}
QMenuBar::item:pressed {{ background: #dbeafe; color: {PRIMARY_DARK}; }}

/* ---------- 左侧导航栏 ---------- */
QFrame#NavRail {{
    background: {CARD};
    border: none;
    border-right: 1px solid {BORDER};
}}
QLabel#Brand {{
    color: {PRIMARY};
    font-size: 13px;
    font-weight: bold;
    line-height: 130%;
    padding: 6px 2px;
}}
QLabel#NavFoot {{ color: #94a3b8; font-size: 11px; padding-top: 6px; }}
QPushButton#NavButton {{
    text-align: left;
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 8px;
    padding: 9px 8px;
    color: {TEXT};
    font-weight: normal;
}}
QPushButton#NavButton:hover {{
    background: #f1f5f9;
    color: {PRIMARY};
    border-left-color: #cbd5e1;
}}
QPushButton#NavButton:checked {{
    background: #eef2ff;
    color: {PRIMARY};
    font-weight: bold;
    border-left-color: {PRIMARY};
}}

/* ---------- 状态栏 ---------- */
QStatusBar {{
    background: {CARD};
    border-top: 1px solid {BORDER};
    color: {TEXT};
}}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ padding: 0 4px; }}

/* ---------- 命令面板 ---------- */
QDialog#CommandPalette {{ background: white; }}
QLineEdit#PaletteInput {{
    border: 2px solid {PRIMARY};
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 14px;
    background: white;
}}
QListWidget#PaletteList {{
    background: white;
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 6px;
}}
QListWidget#PaletteList::item {{ padding: 9px 10px; border-radius: 8px; }}
QListWidget#PaletteList::item:selected {{
    background: #eef2ff; color: {PRIMARY}; font-weight: bold;
}}

/* ---------- 内容栈 ---------- */
QStackedWidget {{ background: {BG}; border: none; }}
QFrame#ContentHolder {{ background: {BG}; border: none; }}
QLabel#PanelTitle {{ font-weight: bold; color: {TEXT}; padding: 2px 0; }}

QPushButton#CommandBtn {{
    background: #f1f5f9;
    border: 1px solid {BORDER};
    border-radius: 8px;
    color: {MUTED};
    text-align: left;
    padding: 7px 14px;
}}
QPushButton#CommandBtn:hover {{
    background: #eef2ff; color: {PRIMARY}; border-color: {PRIMARY};
}}
QPushButton#Toggle {{ padding: 7px 12px; }}
"""
