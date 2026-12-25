# -*- coding: utf-8 -*-
"""
CNC LAN Transfer - Giao Diện Kép (Dual-Panel UI) Chuyên Nghiệp
- Bảng Trái: Tệp tin và thư mục trên Máy tính (PC).
- Cột Giữa: Nút chuyển tải trực quan: [→ Nạp CNC] và [← Tải về].
- Bảng Phải: Tệp tin và thư mục trong Máy CNC (IP: 192.168.1.145).
- Quản lý danh sách file 2 chiều, hỗ trợ chọn lẻ hoặc toàn bộ thư mục, xóa dọn dẹp bộ nhớ máy CNC.
"""

import os
import sys
import time
import hashlib
import socket
import threading
import webbrowser
from typing import Any
from queue import Queue, Empty
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime
from pathlib import Path
try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageTk = None
    HAS_PIL = False

from ..core.config_manager import ConfigManager
from ..core.transfer_engine import TransferEngine
from ..core.lnc_client import LNCClient
from ..core.ftp_client import FTPClient
from ..core.smb_client import SMBClient
from .gcode_viewer import GCodeParser, GCodePreviewFrame
from . import theme as T


class CNCApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"CNC LAN Transfer {T.APP_VERSION} - Quản Lý, Truyền Tệp & Xem Trước Đường Dao CNC")
        self.root.geometry("1320x760")
        self.root.minsize(780, 500)
        self.root.configure(bg=T.BG)
        self._is_maximized = False
        self._restore_geometry = "1320x760+100+60"
        self._hwnd = 0
        self._last_rgn_size = (0, 0)
        self._resize_grips = []
        self._drag_move_state = None
        self._drag_resize_state = None
        self._last_tree_widths = {}
        self._topbar_compact = None
        self._col_resize_jobs = {}
        self._win_resize_job = None

        # Khung ẩn không viền bo tròn chuẩn ZoneLock (giữ Taskbar + Alt+Tab)
        if sys.platform == "win32":
            self.root.overrideredirect(True)

        # Trạng thái kết nối & xem trước
        self.is_connected = False
        self._connected_proto = None
        self.preview_visible = True
        self._preview_req_id = 0
        self._active_preview_source = ""
        self._active_preview_ref = ""
        self._active_pc_sig = None
        self._active_cnc_sig = None
        self._suppress_tree_select = False
        self._cnc_item_meta = {}
        self._pc_hazard_cache = {}
        self._cnc_hazard_cache = {}
        self._pc_scan_gen = 0
        self._is_startup = True
        self._upload_results = []

        # Quản lý danh sách máy CNC
        self.machine_display_to_id = {}
        self.current_machine_id = None
        self.selected_machine_display_var = tk.StringVar()
        self.machine_name_var = tk.StringVar(value="Máy Cắt CNC 1")
        self.ip_var = tk.StringVar(value=T.DEFAULT_CNC_HOST)
        self.port_var = tk.StringVar(value="5555")
        self.proto_display_var = tk.StringVar(value="LNC Controller (Khuyên dùng)")
        self.proto_map = {
            "LNC Controller (Khuyên dùng)": "lnc",
            "Tự Động Nhận Diện (LNC/FTP/Syntec)": "auto",
            "FTP Service (Port 21)": "ftp",
            "FTP Service (Port 21 / 2100)": "ftp",
            "Syntec / Shanlong (Port 445 SMB)": "smb",
        }

        # Cấu hình & Engine
        self.config_mgr = ConfigManager()
        GCodeParser.set_thickness_keywords(self.config_mgr.get_thickness_keywords())
        GCodeParser.set_default_thickness(self.config_mgr.get_default_thickness())
        saved_geo = self.config_mgr.get_settings().get("last_window_geometry", "")
        if saved_geo and "x" in saved_geo:
            try:
                self.root.geometry(saved_geo)
            except Exception:
                pass
        self.engine = TransferEngine(self.config_mgr)
        self.lnc_client = LNCClient(host=T.DEFAULT_CNC_HOST)

        # Thư mục làm việc hiện tại trên PC (Ưu tiên lấy vị trí thư mục lần cuối sử dụng)
        saved_pc_dir = self.config_mgr.get_last_pc_dir()
        if saved_pc_dir and Path(saved_pc_dir).exists() and Path(saved_pc_dir).is_dir():
            self.current_pc_dir = Path(saved_pc_dir)
        else:
            self.current_pc_dir = Path.home() / "Desktop" / "LanCNC"
            self.current_pc_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(self, "lnc_client") and self.lnc_client:
            self.lnc_client.staging_dir = self.current_pc_dir

        # Xử lý đóng ứng dụng để luôn lưu lại vị trí thư mục PC lần cuối
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Cài đặt Icon cửa sổ và thanh Taskbar (Tabbar) bằng hình Logo
        self._apply_taskbar_icon()
        self.root.after(200, self._apply_taskbar_icon)

        # Thread-safe UI dispatch
        self.ui_queue = Queue()
        self._start_ui_loop()

        # Callbacks tiến độ
        self.engine.on_start = self._on_start
        self.engine.on_progress = self._on_progress
        self.engine.on_complete = self._on_complete

        # Xây dựng giao diện
        self._setup_style()
        self._build_ui()
        self._setup_frameless_win32()
        self._load_current_machine()

        # Nạp dữ liệu ban đầu
        self.root.after(300, self._refresh_pc_files)
        self.root.after(600, self._check_connection)

    def _apply_taskbar_icon(self):
        """Gán icon Logo cho cả thanh tiêu đề và thanh Taskbar của Windows."""
        base_dir = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent.parent
        app_icon_png = base_dir / "assets" / "app_icon.png"
        icon_ico = base_dir / "assets" / "app_icon.ico"
        if not icon_ico.exists():
            icon_ico = base_dir / "lnc_engine" / "Icon.ico"

        if app_icon_png.exists():
            try:
                from PIL import Image, ImageTk
                pil_img = Image.open(app_icon_png).resize((64, 64), Image.Resampling.LANCZOS)
                self._app_icon_photo = ImageTk.PhotoImage(pil_img)
                self.root.iconphoto(True, self._app_icon_photo)
            except Exception:
                pass

        if sys.platform == "win32" and icon_ico.exists():
            try:
                import ctypes
                self.root.iconbitmap(str(icon_ico))
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                IMAGE_ICON = 1
                LR_LOADFROMFILE = 0x00000010
                h_icon_big = ctypes.windll.user32.LoadImageW(None, str(icon_ico), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
                h_icon_small = ctypes.windll.user32.LoadImageW(None, str(icon_ico), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
                WM_SETICON = 0x0080
                if h_icon_small:
                    ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 0, h_icon_small)
                if h_icon_big:
                    ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 1, h_icon_big)
            except Exception:
                pass

    def get_active_client(self):
        """Trả về client tương ứng với hệ điều khiển hiện tại (LNC, FTP hoặc SMB)."""
        proto = self._get_protocol_key()
        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        try:
            port = int(self.port_var.get().strip() or 21)
        except Exception:
            port = 21

        m_id = getattr(self, "current_machine_id", None)
        curr = self.config_mgr.get_machine(m_id) if m_id else {}
        uname = curr.get("username", "1111")
        pwd = curr.get("password", "1111")

        if proto == "ftp":
            return FTPClient(host=ip, port=port, username=uname, password=pwd, timeout=4)
        elif proto == "smb":
            return SMBClient(
                host=ip,
                share_name=curr.get("share_name", "CNC_Share"),
                remote_folder=curr.get("remote_folder", ""),
                username=curr.get("username", ""),
                password=curr.get("password", ""),
                timeout=4
            )
        else:
            self.lnc_client.host = ip
            return self.lnc_client

    def _setup_style(self):
        style = ttk.Style()
        T.apply_ttk_theme(style)

        # Bổ sung style tối cho combobox popdown listbox
        self.root.option_add("*TCombobox*Listbox.background", T.SURFACE_2)
        self.root.option_add("*TCombobox*Listbox.foreground", T.TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", T.SELECT_BG)
        self.root.option_add("*TCombobox*Listbox.selectForeground", T.SELECT_FG)

    def _start_ui_loop(self):
        def _loop():
            while True:
                try:
                    fn = self.ui_queue.get_nowait()
                    try:
                        fn()
                    except Exception:
                        pass
                except Empty:
                    break
            self.root.after(50, _loop)
        self.root.after(50, _loop)

    def _schedule_ui(self, fn):
        self.ui_queue.put(fn)

    def _btn_kwargs(self, kind="secondary") -> dict[str, Any]:
        """Trả về bộ màu chuẩn Soft Graphite Crimson cho RoundedButton."""
        return T.button_preset(kind)

    def _build_ui(self):
        # Vỏ bo tròn toàn cửa sổ (viền mảnh #34343C giống ZoneLock)
        self._shell = T.RoundedPanel(
            self.root, bg=T.BG, outer_bg=T.BG, border=T.BORDER,
            radius=12, padx=2, pady=2
        )
        self._shell.pack(fill="both", expand=True)
        shell_body = self._shell.body

        # ======================================================================
        # 0. THANH TIÊU ĐỀ ẨN TÍCH HỢP KIỂU ZONELOCK (BO TRÒN, KHÔNG TÁCH RIÊNG)
        # ======================================================================
        hdr_panel = T.RoundedPanel(
            shell_body, bg=T.SURFACE, outer_bg=T.BG, border=T.BORDER,
            radius=10, padx=12, pady=6
        )
        hdr_panel.pack(fill="x", padx=8, pady=(8, 4))
        hdr = hdr_panel.body

        # Cụm trái: Icon + Tên + Badge version + Pill trạng thái kết nối
        hdr_left = tk.Frame(hdr, bg=T.SURFACE)
        hdr_left.pack(side="left", fill="y")

        self._hdr_icon_photo = None
        base_dir = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent.parent
        hdr_icon_path = base_dir / "assets" / "app_icon.png"
        if HAS_PIL and hdr_icon_path.exists():
            try:
                ico_im = Image.open(hdr_icon_path).convert("RGBA").resize((24, 24), Image.Resampling.LANCZOS)
                self._hdr_icon_photo = ImageTk.PhotoImage(ico_im)
                lbl_ico = tk.Label(hdr_left, image=self._hdr_icon_photo, bg=T.SURFACE)
                lbl_ico.pack(side="left", padx=(0, 8))
                lbl_ico.bind("<ButtonPress-1>", self._start_window_drag)
                lbl_ico.bind("<B1-Motion>", self._on_window_drag)
                lbl_ico.bind("<ButtonRelease-1>", self._end_window_drag)
                lbl_ico.bind("<Double-Button-1>", lambda e: self._toggle_maximize())
            except Exception:
                pass

        lbl_app = tk.Label(
            hdr_left, text="CNC LAN Transfer", font=("Segoe UI", 11, "bold"),
            bg=T.SURFACE, fg=T.TEXT
        )
        lbl_app.pack(side="left", padx=(0, 7))

        ver_pill = T.RoundedPanel(
            hdr_left, bg=T.SURFACE_3, outer_bg=T.SURFACE, border=T.BORDER, radius=6, padx=7, pady=2
        )
        ver_pill.pack(side="left", padx=(0, 8))
        lbl_ver = tk.Label(ver_pill.body, text=T.APP_VERSION.lstrip("v"), font=T.FONT_MONO_SM, bg=T.SURFACE_3, fg=T.TEXT_MUTED)
        lbl_ver.pack()

        self._status_pill = T.RoundedPanel(
            hdr_left, bg=T.SURFACE_3, outer_bg=T.SURFACE, border=T.BORDER, radius=7, padx=9, pady=2
        )
        self._status_pill.pack(side="left", padx=(0, 6))
        self.status_badge = tk.Label(
            self._status_pill.body,
            text="● Đang kết nối...",
            font=T.FONT_SM_BOLD,
            bg=T.SURFACE_3,
            fg=T.TEXT_MUTED
        )
        self.status_badge.pack()

        # Cụm phải: Nút thu nhỏ / phóng to / đóng tích hợp cùng thanh bo tròn
        hdr_right = tk.Frame(hdr, bg=T.SURFACE)
        hdr_right.pack(side="right", fill="y")

        self.btn_win_min = T.RoundedButton(
            hdr_right, text="—", font=T.FONT_SM_BOLD, width=30, height=26, radius=7,
            command=self._minimize_window, **self._btn_kwargs("ghost")
        )
        self.btn_win_min.pack(side="left", padx=(0, 4))

        self.btn_win_max = T.RoundedButton(
            hdr_right, text="□", font=T.FONT_SM_BOLD, width=30, height=26, radius=7,
            command=self._toggle_maximize, **self._btn_kwargs("ghost")
        )
        self.btn_win_max.pack(side="left", padx=(0, 4))

        self.btn_win_close = T.RoundedButton(
            hdr_right, text="✕", font=T.FONT_SM_BOLD, width=30, height=26, radius=7,
            command=self._on_close, **self._btn_kwargs("win_close")
        )
        self.btn_win_close.pack(side="left")

        # Kéo thả cửa sổ mượt, an toàn từ vùng trống trên thanh tiêu đề (double-click phóng to)
        for drag_w in (hdr_panel, hdr_panel._bg_canvas, hdr, hdr_left, lbl_app, ver_pill.body, lbl_ver):
            drag_w.bind("<ButtonPress-1>", self._start_window_drag)
            drag_w.bind("<B1-Motion>", self._on_window_drag)
            drag_w.bind("<ButtonRelease-1>", self._end_window_drag)
            drag_w.bind("<Double-Button-1>", lambda e: self._toggle_maximize())

        # ======================================================================
        # 1. THANH KẾT NỐI & ĐIỀU KHIỂN (BO TRÒN, TỰ ĐỘNG XUỐNG HÀNG KHI THU NHỎ)
        # ======================================================================
        top_card = T.RoundedPanel(
            shell_body, bg=T.SURFACE, outer_bg=T.BG, border=T.BORDER,
            radius=10, padx=12, pady=6
        )
        top_card.pack(fill="x", padx=8, pady=(0, 5))
        top_frame = top_card.body

        self._top_left = tk.Frame(top_frame, bg=T.SURFACE)
        self._top_right = tk.Frame(top_frame, bg=T.SURFACE)

        tk.Label(self._top_left, text="Máy CNC:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        self.machine_cb = ttk.Combobox(
            self._top_left,
            textvariable=self.selected_machine_display_var,
            width=18,
            state="readonly",
            font=T.FONT_UI_BOLD
        )
        self.machine_cb.pack(side="left", padx=(6, 6))
        self.machine_cb.bind("<<ComboboxSelected>>", self._on_machine_selected)

        self.btn_manage_machines = T.RoundedButton(
            self._top_left, text="Cài Đặt", font=T.FONT_UI_BOLD, padx=10, pady=4, radius=7,
            command=self._open_machine_manager_dialog, **self._btn_kwargs("red_outline")
        )
        self.btn_manage_machines.pack(side="left", padx=(0, 8))

        tk.Label(self._top_left, text="Hệ ĐK:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left", padx=(4, 0))
        self.proto_cb = ttk.Combobox(
            self._top_left,
            textvariable=self.proto_display_var,
            values=list(self.proto_map.keys()),
            width=21,
            state="readonly",
            font=T.FONT_UI
        )
        self.proto_cb.pack(side="left", padx=(5, 0))
        self.proto_cb.bind("<<ComboboxSelected>>", self._on_proto_change)

        self.btn_ping = T.RoundedButton(
            self._top_right, text="⚡ Kết Nối", font=T.FONT_UI_BOLD, padx=11, pady=4, radius=7,
            command=self._check_connection, **self._btn_kwargs("green")
        )
        self.btn_ping.pack(side="left", padx=(0, 6))

        self.btn_disconnect = T.RoundedButton(
            self._top_right, text="⏹ Ngắt", font=T.FONT_UI_BOLD, padx=10, pady=4, radius=7,
            state="disabled", command=self._disconnect_cnc, **self._btn_kwargs("red_outline")
        )
        self.btn_disconnect.pack(side="left", padx=(0, 10))

        self.btn_toggle_preview = T.RoundedButton(
            self._top_right, text="Ẩn Xem Trước", font=T.FONT_UI_BOLD, padx=10, pady=4, radius=7,
            command=self._toggle_preview, **self._btn_kwargs("ghost")
        )
        self.btn_toggle_preview.pack(side="right", padx=(4, 0))

        # Mặc định xếp 1 hàng; tự chuyển 2 hàng khi cửa sổ hẹp
        self._apply_topbar_layout(compact=False)

        # ======================================================================
        # 2. KHU VỰC CHÍNH: PANEDWINDOW KÉO GIÃN LINH ĐỘNG (PC + CNC | PREVIEW)
        # ======================================================================
        self.main_panes = tk.PanedWindow(
            shell_body,
            orient="horizontal",
            bg=T.BG,
            bd=0,
            relief="flat",
            sashwidth=7,
            sashrelief="flat",
            sashpad=1,
            opaqueresize=True,
        )
        self.main_panes.pack(fill="both", expand=True, padx=8, pady=2)

        dual_pane = tk.Frame(self.main_panes, bg=T.BG)
        dual_pane.columnconfigure(0, weight=1, uniform="files", minsize=210)
        dual_pane.columnconfigure(1, weight=0, minsize=92)
        dual_pane.columnconfigure(2, weight=1, uniform="files", minsize=210)
        dual_pane.rowconfigure(0, weight=1)

        panel_kw: dict[str, Any] = {
            "bg": T.SURFACE,
            "outer_bg": T.BG,
            "border": T.BORDER,
            "radius": 10,
            "padx": 10,
            "pady": 8,
            "title_fg": T.TEXT,
            "title_font": T.FONT_TITLE,
            "accent_dot": True,
        }

        # -------------------------------------------------------------
        # 2.1 BẢNG TRÁI: MÁY TÍNH (PC)
        # -------------------------------------------------------------
        pc_panel = T.RoundedPanel(dual_pane, text="Thư Mục Trên Máy Tính (PC)", **panel_kw)
        pc_panel.grid(row=0, column=0, sticky="nsew")
        pc_frame = pc_panel.body

        pc_path_row = tk.Frame(pc_frame, bg=T.SURFACE)
        pc_path_row.pack(fill="x", pady=(0, 6))

        pc_entry_wrap = T.RoundedPanel(
            pc_path_row, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=7, padx=8, pady=4
        )
        pc_entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 5))

        self.pc_path_var = tk.StringVar(value=str(self.current_pc_dir))
        self.pc_path_entry = tk.Entry(
            pc_entry_wrap.body,
            textvariable=self.pc_path_var,
            font=T.FONT_MONO_SM,
            bg=T.SURFACE_2,
            fg=T.TEXT,
            insertbackground=T.RED_SOFT_FG,
            selectbackground=T.SELECT_BG,
            selectforeground=T.SELECT_FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        self.pc_path_entry.pack(fill="x", expand=True)
        self.pc_path_entry.bind("<Return>", lambda e: self._on_pc_path_enter())

        self.btn_up_pc = T.RoundedButton(
            pc_path_row, text="⬆", font=T.FONT_SM_BOLD, width=28, height=26, radius=6,
            command=self._go_up_pc, **self._btn_kwargs("secondary")
        )
        self.btn_up_pc.pack(side="left", padx=2)

        self.btn_browse_pc = T.RoundedButton(
            pc_path_row, text="Chọn", font=T.FONT_SM_BOLD, padx=8, pady=4, radius=6,
            command=self._browse_pc_folder, **self._btn_kwargs("secondary")
        )
        self.btn_browse_pc.pack(side="left", padx=2)

        self.btn_refresh_pc = T.RoundedButton(
            pc_path_row, text="↻", font=T.FONT_UI_BOLD, width=28, height=26, radius=6,
            command=self._refresh_pc_files, **self._btn_kwargs("secondary")
        )
        self.btn_refresh_pc.pack(side="left", padx=(2, 0))

        # Bảng danh sách file trên PC (bọc trong card bo tròn)
        pc_tree_card = T.RoundedPanel(
            pc_frame, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        pc_tree_card.pack(fill="both", expand=True)
        pc_tree_frame = pc_tree_card.body

        self._build_tree_icons()

        self.pc_tree = ttk.Treeview(
            pc_tree_frame,
            columns=("date", "size"),
            show="tree headings",
            selectmode="extended"
        )
        self.pc_tree.bind("<Double-1>", self._on_pc_tree_double_click)
        self.pc_tree.bind("<<TreeviewSelect>>", self._on_pc_select)
        self.pc_tree.heading("#0", text="Tên file / Thư mục", anchor="w")
        self.pc_tree.heading("date", text="Ngày sửa")
        self.pc_tree.heading("size", text="Dung lượng")

        self.pc_tree.column("#0", width=220, minwidth=120, stretch=True, anchor="w")
        self.pc_tree.column("date", width=84, minwidth=0, stretch=False, anchor="center")
        self.pc_tree.column("size", width=74, minwidth=62, stretch=False, anchor="e")
        self.pc_tree.tag_configure("folder", background="#252117", foreground="#F2DF9F", font=T.FONT_UI_BOLD)
        self.pc_tree.tag_configure("folder_warn", background="#2E2116", foreground="#F5A65B", font=T.FONT_UI_BOLD)
        self.pc_tree.tag_configure("file_nc", background=T.SURFACE_2, foreground=T.TEXT, font=T.FONT_UI)
        self.pc_tree.tag_configure("file_warn", background="#2E191D", foreground="#F2A2AA", font=T.FONT_UI)
        self.pc_tree.tag_configure("file_danger", background="#54161D", foreground="#FFE3E6", font=T.FONT_UI_BOLD)
        self.pc_tree.bind("<Configure>", lambda e: self._schedule_tree_col_fit(self.pc_tree, "pc"))

        pc_scroll = ttk.Scrollbar(pc_tree_frame, orient="vertical", command=self.pc_tree.yview)
        self.pc_tree.configure(yscrollcommand=pc_scroll.set)
        self.pc_tree.pack(side="left", fill="both", expand=True)
        pc_scroll.pack(side="right", fill="y")

        pc_btn_row = tk.Frame(pc_frame, bg=T.SURFACE)
        pc_btn_row.pack(fill="x", pady=(6, 0))

        T.RoundedButton(
            pc_btn_row, text="Chọn tất cả", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=lambda: self._select_all_tree(self.pc_tree), **self._btn_kwargs("secondary")
        ).pack(side="left", padx=(0, 5))

        T.RoundedButton(
            pc_btn_row, text="Đổi tên", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=self._rename_selected_pc, **self._btn_kwargs("secondary")
        ).pack(side="left", padx=(0, 5))

        T.RoundedButton(
            pc_btn_row, text="Xóa PC", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=self._delete_selected_pc, **self._btn_kwargs("red_outline")
        ).pack(side="left", padx=2)

        self.pc_count_lbl = tk.Label(pc_btn_row, text="0 mục", font=T.FONT_MONO_SM, bg=T.SURFACE, fg=T.TEXT_MUTED)
        self.pc_count_lbl.pack(side="right", padx=2)

        # -------------------------------------------------------------
        # 2.2 CỘT GIỮA: CÁC NÚT ĐIỀU HƯỚNG TRUYỀN TẢI
        # -------------------------------------------------------------
        mid_frame = tk.Frame(dual_pane, width=96, bg=T.BG, padx=6)
        mid_frame.grid(row=0, column=1, sticky="ns")
        mid_frame.grid_propagate(False)

        mid_inner = tk.Frame(mid_frame, bg=T.BG)
        mid_inner.place(relx=0.5, rely=0.5, anchor="center")

        self.btn_upload_cnc = T.RoundedButton(
            mid_inner,
            text="→\nNạp CNC",
            font=T.FONT_UI_BOLD,
            width=82,
            height=64,
            radius=11,
            state="disabled",
            command=self._upload_selected_to_cnc,
            **self._btn_kwargs("primary_red")
        )
        self.btn_upload_cnc.pack(pady=7)

        self.btn_download_pc = T.RoundedButton(
            mid_inner,
            text="←\nTải Về",
            font=T.FONT_UI_BOLD,
            width=82,
            height=64,
            radius=11,
            state="disabled",
            command=self._download_selected_to_pc,
            **self._btn_kwargs("amber")
        )
        self.btn_download_pc.pack(pady=7)

        tk.Label(
            mid_inner,
            text="Đúp tệp\nnạp / tải",
            font=T.FONT_SM,
            bg=T.BG,
            fg=T.TEXT_DIM,
            justify="center",
        ).pack(pady=(5, 0))

        # -------------------------------------------------------------
        # 2.3 BẢNG PHẢI: MÁY CNC
        # -------------------------------------------------------------
        self.cnc_frame = T.RoundedPanel(dual_pane, text=f"Máy CNC ({T.DEFAULT_CNC_HOST})", **panel_kw)
        self.cnc_frame.grid(row=0, column=2, sticky="nsew")
        cnc_frame = self.cnc_frame.body

        cnc_path_row = tk.Frame(cnc_frame, bg=T.SURFACE)
        cnc_path_row.pack(fill="x", pady=(0, 6))

        tk.Label(cnc_path_row, text="Đích:", font=T.FONT_SM_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        self.cnc_dir_var = tk.StringVar(value="/")
        self.cnc_dir_cb = ttk.Combobox(
            cnc_path_row,
            textvariable=self.cnc_dir_var,
            values=["/"],
            width=12,
            font=T.FONT_MONO_SM
        )
        self.cnc_dir_cb.pack(side="left", fill="x", expand=True, padx=(5, 5))
        self.cnc_dir_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_cnc_files())
        self.cnc_dir_cb.bind("<Return>", lambda e: self._refresh_cnc_files())

        self.btn_up_cnc = T.RoundedButton(
            cnc_path_row, text="⬆", font=T.FONT_SM_BOLD, width=28, height=26, radius=6,
            command=self._go_up_cnc, **self._btn_kwargs("secondary")
        )
        self.btn_up_cnc.pack(side="left", padx=2)

        self.btn_refresh_cnc = T.RoundedButton(
            cnc_path_row, text="↻", font=T.FONT_UI_BOLD, width=28, height=26, radius=6,
            command=self._refresh_cnc_files, **self._btn_kwargs("secondary")
        )
        self.btn_refresh_cnc.pack(side="left", padx=(2, 0))

        cnc_tree_card = T.RoundedPanel(
            cnc_frame, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        cnc_tree_card.pack(fill="both", expand=True)
        cnc_tree_frame = cnc_tree_card.body

        self.cnc_tree = ttk.Treeview(
            cnc_tree_frame,
            columns=("date", "size"),
            show="tree headings",
            selectmode="extended"
        )
        self.cnc_tree.bind("<Double-1>", self._on_cnc_tree_double_click)
        self.cnc_tree.bind("<<TreeviewSelect>>", self._on_cnc_select)
        self.cnc_tree.heading("#0", text="Tên file trong Máy CNC", anchor="w")
        self.cnc_tree.heading("date", text="Ngày tạo")
        self.cnc_tree.heading("size", text="Dung lượng")

        self.cnc_tree.column("#0", width=220, minwidth=120, stretch=True, anchor="w")
        self.cnc_tree.column("date", width=84, minwidth=0, stretch=False, anchor="center")
        self.cnc_tree.column("size", width=74, minwidth=62, stretch=False, anchor="e")
        self.cnc_tree.tag_configure("folder", background="#252117", foreground="#F2DF9F", font=T.FONT_UI_BOLD)
        self.cnc_tree.tag_configure("folder_warn", background="#2E2116", foreground="#F5A65B", font=T.FONT_UI_BOLD)
        self.cnc_tree.tag_configure("file_nc", background=T.SURFACE_2, foreground=T.TEXT, font=T.FONT_UI)
        self.cnc_tree.tag_configure("file_warn", background="#2E191D", foreground="#F2A2AA", font=T.FONT_UI)
        self.cnc_tree.tag_configure("file_danger", background="#54161D", foreground="#FFE3E6", font=T.FONT_UI_BOLD)
        self.cnc_tree.bind("<Configure>", lambda e: self._schedule_tree_col_fit(self.cnc_tree, "cnc"))

        cnc_scroll = ttk.Scrollbar(cnc_tree_frame, orient="vertical", command=self.cnc_tree.yview)
        self.cnc_tree.configure(yscrollcommand=cnc_scroll.set)
        self.cnc_tree.pack(side="left", fill="both", expand=True)
        cnc_scroll.pack(side="right", fill="y")

        cnc_btn_row = tk.Frame(cnc_frame, bg=T.SURFACE)
        cnc_btn_row.pack(fill="x", pady=(6, 0))

        T.RoundedButton(
            cnc_btn_row, text="Chọn tất cả", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=lambda: self._select_all_tree(self.cnc_tree), **self._btn_kwargs("secondary")
        ).pack(side="left", padx=(0, 5))

        T.RoundedButton(
            cnc_btn_row, text="Xóa CNC", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=self._delete_selected_cnc, **self._btn_kwargs("red_outline")
        ).pack(side="left", padx=2)

        self.cnc_count_lbl = tk.Label(cnc_btn_row, text="0 mục", font=T.FONT_MONO_SM, bg=T.SURFACE, fg=T.TEXT_MUTED)
        self.cnc_count_lbl.pack(side="right", padx=2)

        # -------------------------------------------------------------
        # 2.4 BẢNG PHẢI: XEM TRƯỚC ĐƯỜNG DAO G-CODE (KÉO GIÃN ĐƯỢC)
        # -------------------------------------------------------------
        self.preview_frame = GCodePreviewFrame(self.main_panes, on_reload=self._reload_active_preview)

        self.main_panes.add(dual_pane, minsize=520, stretch="always")
        self.main_panes.add(self.preview_frame, minsize=220, stretch="always")

        # ======================================================================
        # 3. TIẾN TRÌNH TRUYỀN TẢI, LOG & LOGO TÁC GIẢ CLV (BO TRÒN DỊU MẮT)
        # ======================================================================
        bottom_frame = tk.Frame(shell_body, bg=T.BG)
        bottom_frame.pack(fill="x", expand=False, padx=8, pady=(5, 7))

        prog_row = tk.Frame(bottom_frame, bg=T.BG)
        prog_row.pack(fill="x", pady=(1, 3))

        self.prog_label = tk.Label(
            prog_row,
            text="Sẵn sàng truyền tải dữ liệu.",
            font=T.FONT_UI_BOLD,
            bg=T.BG,
            fg=T.TEXT,
            anchor="w"
        )
        self.prog_label.pack(side="left")

        self.progress_bar = ttk.Progressbar(bottom_frame, mode="determinate", style="Red.Horizontal.TProgressbar")
        self.progress_bar.pack(fill="x", pady=(2, 6))

        log_and_brand_row = tk.Frame(bottom_frame, bg=T.BG)
        log_and_brand_row.pack(fill="x", pady=(0, 2))

        # 3.1 Bên Trái: Nhật Ký Truyền Tải (Log)
        log_panel = T.RoundedPanel(
            log_and_brand_row, text="Nhật Ký Truyền Tải (Log)",
            bg=T.SURFACE, outer_bg=T.BG, border=T.BORDER,
            radius=10, padx=10, pady=6, title_fg=T.TEXT_MUTED, title_font=T.FONT_UI_BOLD
        )
        log_panel.pack(side="left", fill="both", expand=True)

        log_inner_card = T.RoundedPanel(
            log_panel.body, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=7, padx=6, pady=4
        )
        log_inner_card.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_inner_card.body,
            height=4,
            font=T.FONT_MONO_SM,
            wrap="word",
            bg=T.SURFACE_2,
            fg=T.TEXT_MUTED,
            insertbackground=T.RED_SOFT_FG,
            selectbackground=T.SELECT_BG,
            selectforeground=T.SELECT_FG,
            relief="flat",
            bd=0,
        )
        self.log_text.pack(side="left", fill="both", expand=True)

        log_scroll = ttk.Scrollbar(log_inner_card.body, orient="vertical", command=self.log_text.yview)
        log_scroll.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=log_scroll.set)

        # 3.2 Bên Phải: Box Logo CLV (Bo tròn, tách nền tối, viền đỏ trầm)
        author_box = T.RoundedPanel(
            log_and_brand_row,
            bg=T.SURFACE,
            outer_bg=T.BG,
            border=T.BORDER_RED,
            radius=10,
            padx=14,
            pady=6,
            cursor="hand2"
        )
        author_box.pack(side="right", fill="y", padx=(8, 0))
        brand_inner = author_box.body

        # Nạp logo CLV tách nền tối (giữ tỷ lệ gốc sắc nét)
        self.logo_clv_photo = None
        base_dir = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent.parent
        logo_path = base_dir / "assets" / "logo_clv_dark.png"
        if not logo_path.exists():
            logo_path = base_dir / "assets" / "logo_clv.png"

        if HAS_PIL and logo_path.exists():
            try:
                img = Image.open(logo_path).convert("RGBA")
                img.thumbnail((72, 72), Image.Resampling.LANCZOS)
                self.logo_clv_photo = ImageTk.PhotoImage(img)
                lbl_logo = tk.Label(brand_inner, image=self.logo_clv_photo, bg=T.SURFACE, cursor="hand2")
                lbl_logo.pack(side="top", pady=(1, 2))
                lbl_logo.bind("<Button-1>", lambda e: self._open_author_zalo())
            except Exception:
                pass

        lbl_author = tk.Label(
            brand_inner,
            text="Tạo bởi CLV",
            font=("Segoe UI", 9, "bold"),
            bg=T.SURFACE,
            fg=T.ERROR_TEXT,
            cursor="hand2"
        )
        lbl_author.pack(side="top")
        lbl_zalo = tk.Label(
            brand_inner,
            text="0394096677",
            font=T.FONT_MONO_SM,
            bg=T.SURFACE,
            fg=T.TEXT_DIM,
            cursor="hand2"
        )
        lbl_zalo.pack(side="top")
        author_box.bind_click(lambda e: self._open_author_zalo())
        lbl_author.bind("<Button-1>", lambda e: self._open_author_zalo())
        lbl_zalo.bind("<Button-1>", lambda e: self._open_author_zalo())

        lbl_info = tk.Label(
            bottom_frame,
            text=f"CNC LAN Transfer {T.APP_VERSION} • Hỗ trợ LNC / Syntec / Shanlong • Auto FTP Fallback",
            font=T.FONT_SM,
            bg=T.BG,
            fg=T.TEXT_DIM,
            anchor="w"
        )
        lbl_info.pack(fill="x", side="bottom", padx=4, pady=(4, 0))

        # Theo dõi thu phóng cửa sổ để tự co giãn topbar + chiều cao Log + bo tròn góc ngoài
        self.root.bind("<Configure>", self._on_window_resize)
        self.root.after(150, self._set_initial_sash)

        self._log(f"Phần mềm đã khởi động ({T.APP_VERSION}). Máy CNC đích: {T.DEFAULT_CNC_HOST}")

    def _setup_frameless_win32(self):
        """Thiết lập Taskbar, bo tròn góc thật và các cạnh kéo giãn mượt không di ảnh."""
        if sys.platform != "win32":
            return
        self._hwnd = T.setup_frameless_taskbar(self.root)
        w = max(780, self.root.winfo_width())
        h = max(500, self.root.winfo_height())
        self._last_rgn_size = (w, h)
        T.set_window_round_corners(self._hwnd, w, h, radius=14, enabled=True)
        self._build_resize_grips()

    def _build_resize_grips(self):
        """Tạo 8 vùng kéo giãn vô hình quanh mép/góc cửa sổ (di chuyển qua SetWindowPos SWP_NOCOPYBITS)."""
        specs = [
            ("w", "size_we", {"x": 0, "y": 14, "width": 5, "relheight": 1.0, "height": -28}),
            ("e", "size_we", {"relx": 1.0, "x": -5, "y": 14, "width": 5, "relheight": 1.0, "height": -28}),
            ("n", "size_ns", {"x": 14, "y": 0, "relwidth": 1.0, "width": -28, "height": 5}),
            ("s", "size_ns", {"x": 14, "rely": 1.0, "y": -5, "relwidth": 1.0, "width": -28, "height": 5}),
            ("nw", "size_nw_se", {"x": 0, "y": 0, "width": 14, "height": 14}),
            ("ne", "size_ne_sw", {"relx": 1.0, "x": -14, "y": 0, "width": 14, "height": 14}),
            ("sw", "size_ne_sw", {"x": 0, "rely": 1.0, "y": -14, "width": 14, "height": 14}),
            ("se", "size_nw_se", {"relx": 1.0, "x": -14, "rely": 1.0, "y": -14, "width": 14, "height": 14}),
        ]
        for edge, cursor, plc in specs:
            grip = tk.Frame(self.root, bg=T.BG, cursor=cursor, bd=0, highlightthickness=0)
            grip.place(**plc)
            grip.lift()
            grip.bind("<ButtonPress-1>", lambda e, ed=edge: self._on_grip_press(e, ed))
            grip.bind("<B1-Motion>", self._on_grip_motion)
            grip.bind("<ButtonRelease-1>", self._on_grip_release)
            self._resize_grips.append((grip, plc))

    def _set_grips_visible(self, visible: bool):
        for grip, plc in self._resize_grips:
            if visible:
                grip.place(**plc)
                grip.lift()
            else:
                grip.place_forget()

    def _start_window_drag(self, event=None):
        if self._is_maximized or event is None:
            return
        self._drag_move_state = {
            "sx": event.x_root,
            "sy": event.y_root,
            "wx": self.root.winfo_x(),
            "wy": self.root.winfo_y(),
            "ww": self.root.winfo_width(),
            "wh": self.root.winfo_height(),
            "last_pos": (self.root.winfo_x(), self.root.winfo_y()),
        }

    def _on_window_drag(self, event=None):
        st = self._drag_move_state
        if not st or self._is_maximized or event is None:
            return
        nx = st["wx"] + (event.x_root - st["sx"])
        ny = st["wy"] + (event.y_root - st["sy"])

        # Khóa an toàn trong phạm vi màn hình ảo -> KHÔNG BAO GIỜ bị mất cửa sổ
        vx, vy, vw, vh = T.get_virtual_screen_bounds()
        nx = max(vx - st["ww"] + 140, min(vx + vw - 140, nx))
        ny = max(vy, min(vy + vh - 60, ny))

        if (nx, ny) == st["last_pos"]:
            return
        st["last_pos"] = (nx, ny)

        if sys.platform == "win32" and self._hwnd:
            T.move_window_fast(self._hwnd, nx, ny)
        else:
            self.root.geometry(f"+{nx}+{ny}")

    def _end_window_drag(self, event=None):
        self._drag_move_state = None

    def _minimize_window(self):
        if sys.platform == "win32":
            if not self._hwnd:
                self._hwnd = T.get_hwnd(self.root)
            T.minimize_window(self._hwnd)
        else:
            self.root.iconify()

    def _toggle_maximize(self):
        if self._is_maximized:
            self._is_maximized = False
            self.root.geometry(self._restore_geometry)
            self.btn_win_max.config(text="□")
            self._set_grips_visible(True)
            self.root.update_idletasks()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            self._last_rgn_size = (w, h)
            T.set_window_round_corners(self._hwnd, w, h, radius=14, enabled=True)
        else:
            self._restore_geometry = self.root.geometry()
            self._is_maximized = True
            wx, wy, ww, wh = T.get_work_area()
            T.set_window_round_corners(self._hwnd, ww, wh, radius=0, enabled=False)
            self.root.geometry(f"{ww}x{wh}+{wx}+{wy}")
            self.btn_win_max.config(text="❐")
            self._set_grips_visible(False)

    def _on_grip_press(self, event, edge: str):
        if self._is_maximized:
            return
        self._drag_resize_state = {
            "edge": edge,
            "sx": event.x_root,
            "sy": event.y_root,
            "x": self.root.winfo_x(),
            "y": self.root.winfo_y(),
            "w": self.root.winfo_width(),
            "h": self.root.winfo_height(),
            "last_t": 0.0,
        }

    def _on_grip_motion(self, event):
        st = self._drag_resize_state
        if not st:
            return
        now = time.perf_counter()
        if now - st["last_t"] < 0.016:  # ~60Hz throttle mượt, không dồn frame
            return
        st["last_t"] = now

        dx = event.x_root - st["sx"]
        dy = event.y_root - st["sy"]
        edge = st["edge"]
        min_w, min_h = 780, 500
        x, y, w, h = st["x"], st["y"], st["w"], st["h"]

        if "e" in edge:
            w = max(min_w, st["w"] + dx)
        if "s" in edge:
            h = max(min_h, st["h"] + dy)
        if "w" in edge:
            nw = max(min_w, st["w"] - dx)
            x = st["x"] + (st["w"] - nw)
            w = nw
        if "n" in edge:
            nh = max(min_h, st["h"] - dy)
            y = st["y"] + (st["h"] - nh)
            h = nh

        if (x, y, w, h) == st.get("last_rect"):
            return
        st["last_rect"] = (x, y, w, h)

        if sys.platform == "win32" and self._hwnd:
            # Không gọi SetWindowRgn & không dùng SWP_NOCOPYBITS trong lúc kéo để tránh giật/nháy
            T.resize_window_fast(self._hwnd, x, y, w, h)
        else:
            self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _on_grip_release(self, event=None):
        if self._drag_resize_state:
            self._drag_resize_state = None
            self.root.update_idletasks()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if not self._is_maximized and self._hwnd:
                self._last_rgn_size = (w, h)
                T.set_window_round_corners(self._hwnd, w, h, radius=14, enabled=True)
            self._apply_responsive_window()

    def _apply_topbar_layout(self, compact: bool):
        if self._topbar_compact == compact:
            return
        self._topbar_compact = compact
        self._top_left.pack_forget()
        self._top_right.pack_forget()
        if compact:
            self._top_left.pack(fill="x", pady=(0, 5))
            self._top_right.pack(fill="x")
        else:
            self._top_left.pack(side="left")
            self._top_right.pack(side="right")

    def _on_window_resize(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        # Đang kéo cạnh resize hoặc đang di chuyển cửa sổ -> bỏ qua SetWindowRgn để giữ 60fps mượt
        if self._drag_move_state is not None:
            return
        w, h = event.width if event else self.root.winfo_width(), event.height if event else self.root.winfo_height()
        if (
            self._drag_resize_state is None
            and not self._is_maximized
            and self._hwnd
            and w > 40
            and h > 40
            and (w, h) != self._last_rgn_size
        ):
            self._last_rgn_size = (w, h)
            T.set_window_round_corners(self._hwnd, w, h, radius=14, enabled=True)
        if self._win_resize_job is not None:
            try:
                self.root.after_cancel(self._win_resize_job)
            except Exception:
                pass
        self._win_resize_job = self.root.after(80, self._apply_responsive_window)

    def _apply_responsive_window(self):
        self._win_resize_job = None
        w = self.root.winfo_width()
        h = self.root.winfo_height()
        if w < 100 or h < 100:
            return
        self._apply_topbar_layout(compact=(w < 960))
        target_log_h = 3 if h < 600 else (4 if h < 760 else 5)
        try:
            if int(self.log_text.cget("height")) != target_log_h:
                self.log_text.config(height=target_log_h)
        except Exception:
            pass

    def _set_initial_sash(self):
        """Đặt vị trí thanh kéo ban đầu ~68% cho PC+CNC và ~32% cho G-Code Preview."""
        try:
            if self.preview_visible and len(self.main_panes.panes()) >= 2:
                total_w = self.main_panes.winfo_width()
                if total_w > 600:
                    self.main_panes.sash_place(0, int(total_w * 0.68), 0)
        except Exception:
            pass

    def _schedule_tree_col_fit(self, tree, key):
        old_job = self._col_resize_jobs.get(key)
        if old_job is not None:
            try:
                tree.after_cancel(old_job)
            except Exception:
                pass
        self._col_resize_jobs[key] = tree.after(45, lambda: self._fit_tree_columns(tree, key))

    GCODE_EXTS = (".nc", ".tap", ".gcode", ".txt")

    @staticmethod
    def _compact_date(date_str: str) -> str:
        """Rút gọn ngày giờ hiển thị (VD: '2026/12/25 13:56:17' -> '25/12 13:56') để nhường chỗ cho tên file."""
        s = str(date_str or "").strip()
        if not s:
            return ""
        parts = s.replace("-", "/").split()
        d_part = parts[0].split("/")
        if len(d_part) == 3:
            dd_mm = f"{d_part[2]}/{d_part[1]}" if len(d_part[0]) == 4 else f"{d_part[0]}/{d_part[1]}"
        else:
            dd_mm = parts[0][:5]
        hm = parts[1][:5] if len(parts) > 1 else ""
        return f"{dd_mm} {hm}".strip()

    def _build_tree_icons(self):
        """Tạo bộ icon phẳng đồng bộ phong cách ZoneLock (folder vàng nhạt / quá ký tự cam / file G-code cyan)."""
        self._tree_icons = {}
        if not HAS_PIL or Image is None or ImageTk is None:
            return
        from PIL import ImageDraw
        s = 4
        w = h = 16 * s

        def _make_folder(body_fill, edge_col, tab_fill, up_arrow=False):
            im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            # Kiểu duo-tone mảnh gọn, bo góc đều tay giống bộ icon UI hiện đại
            d.rounded_rectangle((1 * s, 2.5 * s, 7 * s, 6.5 * s), radius=s, fill=tab_fill, outline=edge_col, width=s // 2)
            d.rounded_rectangle((1 * s, 5 * s, 15 * s, 13.5 * s), radius=int(1.6 * s), fill=body_fill, outline=edge_col, width=s // 2)
            if up_arrow:
                d.polygon([(8 * s, 6.8 * s), (5.5 * s, 10 * s), (7.1 * s, 10 * s), (7.1 * s, 12 * s),
                           (8.9 * s, 12 * s), (8.9 * s, 10 * s), (10.5 * s, 10 * s)], fill="#1A1A20")
            return ImageTk.PhotoImage(im.resize((16, 16), Image.Resampling.LANCZOS))

        # 1. Thư mục thường: vàng nhạt dịu mắt
        self._tree_icons["folder"] = _make_folder("#3D3726", "#EBD082", "#4E452C")
        # 2. Thư mục vượt giới hạn LNC (>21 ký tự / có dấu): màu cam rõ ràng
        self._tree_icons["folder_warn"] = _make_folder("#432B1A", "#F29E4C", "#59371E")
        # 3. Thư mục lên cấp (..): vàng nhạt + mũi tên lên
        self._tree_icons["folder_up"] = _make_folder("#EBD082", "#C9A94F", "#D9B95E", up_arrow=True)

        def _make_doc(body_fill, accent):
            im_d = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            dn = ImageDraw.Draw(im_d)
            dn.polygon([(2.8 * s, 1.5 * s), (10.2 * s, 1.5 * s), (13.2 * s, 4.5 * s), (13.2 * s, 14.5 * s), (2.8 * s, 14.5 * s)],
                       fill=body_fill, outline=accent)
            dn.line([(2.8 * s, 1.5 * s), (10.2 * s, 1.5 * s), (13.2 * s, 4.5 * s), (13.2 * s, 14.5 * s), (2.8 * s, 14.5 * s), (2.8 * s, 1.5 * s)],
                    fill=accent, width=s // 2)
            dn.polygon([(10.2 * s, 1.5 * s), (10.2 * s, 4.5 * s), (13.2 * s, 4.5 * s)], fill=accent)
            for ry in (7.0, 9.5, 12.0):
                dn.line([(5.0 * s, int(ry * s)), (11.0 * s, int(ry * s))], fill=accent, width=max(2, int(0.75 * s)))
            return ImageTk.PhotoImage(im_d.resize((16, 16), Image.Resampling.LANCZOS))

        # 4. File G-code hợp lệ (xanh cyan), quá ký tự (đỏ nhạt), và lỗi dao nguy hiểm (đỏ đậm)
        self._tree_icons["file_nc"] = _make_doc("#1F2C33", "#6BCBD9")
        self._tree_icons["file_warn"] = _make_doc("#3A1E23", "#E57A84")
        self._tree_icons["file_danger"] = _make_doc("#6E1B24", "#FF6B78")

    @staticmethod
    def _file_exceeds_lnc_limit(file_name: str) -> bool:
        """Kiểm tra tên tệp vượt giới hạn 31 byte ASCII của LNC (scif_dll.dll)."""
        nm = str(file_name).strip()
        return (not nm.isascii()) or (len(nm.encode("utf-8")) > LNCClient.MAX_NAME_BYTES)

    def _is_cnc_item_folder(self, item_name: str) -> bool:
        """Nhận diện chắc chắn mục trong cnc_tree là thư mục hay tệp (không phụ thuộc emoji)."""
        meta = self._cnc_item_meta.get(item_name)
        if meta is not None and "is_folder" in meta:
            return bool(meta["is_folder"])
        if item_name.startswith("/"):
            return True
        try:
            tags = self.cnc_tree.item(item_name, "tags") or ()
            if "folder" in tags or "folder_warn" in tags:
                return True
            txt = self.cnc_tree.item(item_name, "text") or ""
            if "📂" in str(txt):
                return True
        except Exception:
            pass
        return False

    def _fit_tree_columns(self, tree, key):
        self._col_resize_jobs.pop(key, None)
        tw = tree.winfo_width()
        if tw < 80 or abs(tw - self._last_tree_widths.get(key, -99)) < 4:
            return
        self._last_tree_widths[key] = tw
        sb_w = 18  # Chừa chỗ cho thanh cuộn dọc để không cắt chữ 'Dung lượng'
        size_w = 74
        if tw < 365:
            tree.column("date", width=0, minwidth=0, stretch=False)
            tree.column("size", width=size_w, minwidth=62, stretch=False)
            tree.column("#0", width=max(140, tw - size_w - sb_w))
        else:
            date_w = 84
            tree.column("date", width=date_w, minwidth=72, stretch=False)
            tree.column("size", width=size_w, minwidth=62, stretch=False)
            tree.column("#0", width=max(170, tw - date_w - size_w - sb_w))

    def _open_author_zalo(self):
        """Mở đường dẫn Zalo liên hệ của CLV."""
        zalo_url = "https://zalo.me/0394096677"
        try:
            webbrowser.open_new_tab(zalo_url)
            self._log(f"Đã mở liên kết Zalo hỗ trợ: {zalo_url}")
        except Exception as e:
            messagebox.showinfo("Liên hệ tác giả", f"Zalo / Hotline: 0394096677 (CLV)\nĐường dẫn: {zalo_url}")

    def _log(self, text):
        now = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{now}] {text}\n")
        self.log_text.see(tk.END)

    # --------------------------------------------------------------------------
    # XỬ LÝ DỮ LIỆU BẢNG MÁY TÍNH (PC SIDE)
    # --------------------------------------------------------------------------
    def _set_pc_dir(self, new_dir: Path):
        """Cập nhật thư mục PC hiện tại và tự động lưu lại vào cấu hình lần cuối sử dụng."""
        if not new_dir.exists():
            try:
                new_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        self.current_pc_dir = new_dir
        self.pc_path_var.set(str(new_dir))
        if hasattr(self, "lnc_client") and self.lnc_client:
            self.lnc_client.staging_dir = new_dir
        try:
            self.config_mgr.set_last_pc_dir(new_dir)
        except Exception:
            pass

    def _on_close(self):
        """Xử lý khi đóng ứng dụng: lưu lại đường dẫn thư mục PC và kích thước cửa sổ lần cuối."""
        try:
            if hasattr(self, "current_pc_dir") and self.current_pc_dir and self.current_pc_dir.exists():
                self.config_mgr.set_last_pc_dir(self.current_pc_dir)
            if not getattr(self, "_is_maximized", False) and self.root.state() == "normal":
                self.config_mgr.update_settings({"last_window_geometry": self.root.geometry()})
        except Exception:
            pass
        self.root.destroy()

    def _browse_pc_folder(self):
        f = filedialog.askdirectory(
            title="Chọn Thư Mục Chứa File CNC Trên Máy Tính",
            initialdir=str(self.current_pc_dir)
        )
        if f:
            self._set_pc_dir(Path(f))
            self._refresh_pc_files()

    def _on_pc_path_enter(self):
        folder_str = self.pc_path_var.get().strip()
        p = Path(folder_str)
        if p.exists() and p.is_dir():
            self._set_pc_dir(p)
            self._refresh_pc_files()
        else:
            messagebox.showwarning("Thư mục không tồn tại", f"Đường dẫn không hợp lệ:\n{folder_str}")

    def _go_up_pc(self):
        parent = self.current_pc_dir.parent
        if parent and parent != self.current_pc_dir:
            self._set_pc_dir(parent)
            self._refresh_pc_files()

    def _toggle_preview(self):
        """Bật / tắt ô xem trước đường dao CNC."""
        if self.preview_visible:
            try:
                self.main_panes.forget(self.preview_frame)
            except Exception:
                pass
            self.preview_visible = False
            self.btn_toggle_preview.config(text="Mở Xem Trước", bg=T.RED_SOFT_BG, fg=T.RED_SOFT_FG)
        else:
            self.main_panes.add(self.preview_frame, minsize=220, stretch="always")
            self.preview_visible = True
            self.btn_toggle_preview.config(text="Ẩn Xem Trước", bg=T.SURFACE, fg=T.TEXT_MUTED)
            self.root.after(40, self._set_initial_sash)
            self.preview_frame.reset_view()

    def _reload_active_preview(self):
        """Ép tải lại bản xem trước đang mở (bỏ qua cache CNC)."""
        if self._active_preview_source == "cnc" and self._active_preview_ref:
            self._load_cnc_preview_for(self._active_preview_ref, force_reload=True)
        elif self._active_preview_source == "pc" and self._active_preview_ref:
            self._load_pc_preview_for(Path(self._active_preview_ref))

    def _load_pc_preview_for(self, p: Path):
        if not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        self._preview_req_id += 1
        self._active_preview_source = "pc"
        self._active_preview_ref = str(p)
        if p.exists() and p.is_file():
            if p.suffix.lower() in (".nc", ".tap", ".gcode", ".txt"):
                st = p.stat()
                self._active_pc_sig = (st.st_size, st.st_mtime_ns)
                self.preview_frame.load_file(p, source_label="PC", display_name=p.name)
                if self.preview_frame.parsed_data:
                    codes = GCodeParser.get_z_danger_codes(self.preview_frame.parsed_data.get("analysis"))
                    self._pc_hazard_cache[(str(p), st.st_size, st.st_mtime_ns)] = bool(codes)
                    self._apply_tree_file_style(self.pc_tree, str(p), p.name, is_danger=bool(codes), is_pc=True)
            else:
                self._active_pc_sig = None
                self.preview_frame.clear(f"Tệp '{p.name}' không phải định dạng G-Code.")
        elif p.exists() and p.is_dir():
            self._active_pc_sig = None
            self.preview_frame.clear(f"📁 Thư mục máy tính: {p.name}\n(Nhấp vào tệp .nc để xem trước đường cắt)")

    def _on_pc_select(self, event=None):
        """Khi người dùng chọn tệp/thư mục bên bảng PC -> Xem trước đường dao."""
        if self._suppress_tree_select or not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        sel = self.pc_tree.selection()
        if not sel or sel[0] == "__UP_PC__":
            return
        self._load_pc_preview_for(Path(sel[0]))

    def _on_pc_tree_double_click(self, event=None):
        sel = self.pc_tree.focus()
        if not sel:
            return
        if sel == "__UP_PC__":
            self._go_up_pc()
            return
        p = Path(sel)
        if p.exists() and p.is_dir():
            self._set_pc_dir(p)
            self._refresh_pc_files()
        elif p.exists() and p.is_file():
            # Nhấp đúp vào tệp trên máy tính -> Hỏi nạp nhanh sang máy CNC
            if self.is_connected:
                # Kiểm tra trùng tên với tệp/thư mục đang có trên CNC
                existing_cnc = set()
                for item_id in self.cnc_tree.get_children():
                    if item_id != "__UP_CNC__":
                        clean = item_id.strip().lstrip("/")
                        existing_cnc.add(clean.lower())
                        existing_cnc.add(clean)

                proto = self._get_protocol_key()
                cand_names = {p.name, p.name.lower()}
                if proto in ("lnc", "auto"):
                    norm_fn = LNCClient.normalize_file_name(p.name)
                    cand_names.add(norm_fn)
                    cand_names.add(norm_fn.lower())

                if any(c in existing_cnc for c in cand_names):
                    msg = (
                        f"⚠️ Tệp '{p.name}' ĐÃ TỒN TẠI trên máy CNC!\n\n"
                        f"Bạn có muốn GHI ĐÈ lên tệp cũ không?\n\n"
                        f"• Chọn 'Yes': GHI ĐÈ dữ liệu mới lên máy CNC.\n"
                        f"• Chọn 'No': QUAY LẠI (Hủy bỏ)."
                    )
                    if not messagebox.askyesno("Cảnh báo trùng tên trên máy CNC", msg, icon="warning"):
                        self._log(f"Đã hủy nạp '{p.name}' (tránh ghi đè trùng tên trên CNC).")
                        return
                else:
                    if not messagebox.askyesno("Nạp nhanh sang CNC", f"Bạn có muốn nạp tệp '{p.name}' sang máy CNC ngay không?"):
                        return

                self.pc_tree.selection_set(sel)
                self._upload_selected_to_cnc()

    def _refresh_pc_files(self):
        """Quét và nạp danh sách file/thư mục từ máy tính vào Treeview."""
        prev_sel = [x for x in self.pc_tree.selection() if x != "__UP_PC__"]
        for item in self.pc_tree.get_children():
            self.pc_tree.delete(item)

        folder_str = self.pc_path_var.get().strip()
        folder = Path(folder_str) if folder_str else self.current_pc_dir
        if not folder.exists():
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        self.current_pc_dir = folder
        self.pc_path_var.set(str(folder))
        if hasattr(self, "lnc_client") and self.lnc_client:
            self.lnc_client.staging_dir = folder
        try:
            self.config_mgr.set_last_pc_dir(folder)
        except Exception:
            pass

        # Hiển thị nút quay lại thư mục cha nếu không phải root của ổ đĩa (icon + tên chung cột #0 -> không chồng chữ!)
        icons = getattr(self, "_tree_icons", {})
        if folder.parent and folder.parent != folder:
            up_kw = {"image": icons["folder_up"]} if "folder_up" in icons else {}
            self.pc_tree.insert(
                "", "end", iid="__UP_PC__", text="  .. [Lên thư mục cha]",
                values=("", ""),
                tags=("folder",), **up_kw
            )

        items = self.lnc_client.list_local_files(folder)
        remote_cur = self.cnc_dir_var.get().strip() or "/"
        shown_count = 0
        hidden_count = 0
        pc_files_to_scan = []
        for it in items:
            if it["is_folder"]:
                exceeds, _ = LNCClient.folder_exceeds_lnc_limit(it["path"], remote_cur)
                tag_tuple = ("folder_warn",) if exceeds else ("folder",)
                suffix = " [>21]" if exceeds else ""
                name_display = f"  {it['name']}{suffix}"
                size_display = "<DIR>"
                ico_key = "folder_warn" if exceeds else "folder"
            else:
                if Path(it["name"]).suffix.lower() not in self.GCODE_EXTS:
                    hidden_count += 1
                    continue
                p_it = Path(it["path"])
                try:
                    st_it = p_it.stat()
                    cache_k = (it["path"], st_it.st_size, st_it.st_mtime_ns)
                except OSError:
                    cache_k = None
                is_danger = bool(self._pc_hazard_cache.get(cache_k, False)) if cache_k else False
                file_too_long = self._file_exceeds_lnc_limit(it["name"])
                if is_danger:
                    tag_tuple = ("file_danger",)
                    ico_key = "file_danger"
                    badges = " [!Z]" + (" [>31]" if file_too_long else "")
                elif file_too_long:
                    tag_tuple = ("file_warn",)
                    ico_key = "file_warn"
                    badges = " [>31]"
                else:
                    tag_tuple = ("file_nc",)
                    ico_key = "file_nc"
                    badges = ""
                name_display = f"  {it['name']}{badges}"
                size_display = f"{it['size']:,}"
                if cache_k is not None and cache_k not in self._pc_hazard_cache:
                    pc_files_to_scan.append((cache_k, it["name"]))
            shown_count += 1
            ic_kw = {"image": icons[ico_key]} if ico_key in icons else {}
            self.pc_tree.insert(
                "", "end", iid=it["path"], text=name_display,
                values=(self._compact_date(it["date"]), size_display),
                tags=tag_tuple, **ic_kw
            )

        if pc_files_to_scan:
            self._start_pc_hazard_scan(pc_files_to_scan)

        cnt_txt = f"{shown_count} mục" if not hidden_count else f"{shown_count} mục (ẩn {hidden_count})"
        self.pc_count_lbl.config(text=cnt_txt)
        self._log(f"Đã cập nhật danh sách máy tính ({shown_count} tệp/thư mục G-code).")

        # Giữ lựa chọn cũ & tự động reload Preview nếu file đang xem vừa bị sửa trên PC
        keep_ids = [sid for sid in prev_sel if self.pc_tree.exists(sid)]
        if keep_ids:
            self._suppress_tree_select = True
            try:
                self.pc_tree.selection_set(keep_ids)
            finally:
                self._suppress_tree_select = False
            if self._active_preview_source == "pc" and self._active_preview_ref in keep_ids:
                p_cur = Path(self._active_preview_ref)
                if p_cur.exists() and p_cur.is_file():
                    st = p_cur.stat()
                    new_sig = (st.st_size, st.st_mtime_ns)
                    if new_sig != self._active_pc_sig:
                        self._load_pc_preview_for(p_cur)

    def _rename_selected_pc(self):
        """Đổi tên 1 tệp hoặc thư mục trực tiếp trên máy tính (kèm bộ đếm chuẩn LNC)."""
        raw_sel = [x for x in self.pc_tree.selection() if x != "__UP_PC__"]
        if len(raw_sel) != 1:
            messagebox.showwarning("Chọn 1 mục", "Vui lòng chọn đúng 1 tệp hoặc thư mục bên bảng PC để đổi tên.")
            return
        src = Path(raw_sel[0])
        if not src.exists():
            messagebox.showwarning("Không tìm thấy", f"Đường dẫn không còn tồn tại:\n{src}")
            self._refresh_pc_files()
            return

        is_dir = src.is_dir()
        remote_cur = self.cnc_dir_var.get().strip() or "/"
        base_parent = LNCClient._normalize_base_parent(remote_cur)
        max_len = max(1, LNCClient.MAX_NAME_BYTES - len(base_parent.encode("utf-8")) - 1) if is_dir else LNCClient.MAX_NAME_BYTES
        suggested = LNCClient.normalize_folder_name(src.name, max_len=max_len) if is_dir else LNCClient.normalize_file_name(src.name, max_len=max_len)

        dlg = tk.Toplevel(self.root)
        dlg.title("Đổi tên tệp / thư mục")
        dlg.configure(bg=T.BG)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        card = tk.Frame(dlg, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1, padx=18, pady=16)
        card.pack(fill="both", expand=True, padx=10, pady=10)

        kind_lbl = "THƯ MỤC" if is_dir else "TỆP"
        tk.Label(card, text=f"ĐỔI TÊN {kind_lbl} TRÊN MÁY TÍNH (PC)", font=T.FONT_TITLE, bg=T.SURFACE, fg=T.TEXT).pack(anchor="w")
        tk.Label(card, text=f"Tên gốc: {src.name}", font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED, wraplength=440, justify="left").pack(anchor="w", pady=(4, 10))

        name_var = tk.StringVar(value=src.name)
        entry = tk.Entry(
            card, textvariable=name_var, font=T.FONT_MONO, width=48,
            bg=T.SURFACE_2, fg=T.TEXT, insertbackground=T.TEXT,
            relief="flat", highlightbackground=T.BORDER, highlightcolor=T.RED, highlightthickness=1
        )
        entry.pack(fill="x", ipady=5)

        info_var = tk.StringVar()
        info_lbl = tk.Label(card, textvariable=info_var, font=T.FONT_SM, bg=T.SURFACE, fg=T.AMBER_TEXT)
        info_lbl.pack(anchor="w", pady=(6, 0))

        def _update_info(*_):
            val = name_var.get().strip()
            ok, err = LNCClient.validate_lnc_name(val, max_len=max_len, is_folder=is_dir)
            blen = len(val.encode("utf-8"))
            if ok:
                info_var.set(f"✔ Chuẩn LNC: {blen}/{max_len} byte ASCII")
                info_lbl.config(fg=T.GREEN_TEXT)
            else:
                info_var.set(f"⚠ {err} (hiện tại {blen}/{max_len} byte — vẫn có thể lưu trên PC)")
                info_lbl.config(fg=T.AMBER_TEXT)

        name_var.trace_add("write", _update_info)
        _update_info()

        btn_row = tk.Frame(card, bg=T.SURFACE)
        btn_row.pack(fill="x", pady=(14, 0))

        def _apply_suggest():
            name_var.set(suggested)
            entry.focus_set()
            entry.icursor("end")

        def _do_rename():
            new_name = name_var.get().strip()
            if not new_name:
                messagebox.showwarning("Tên trống", "Vui lòng nhập tên mới.", parent=dlg)
                return
            if any(c in '/\\:*?"<>|' for c in new_name):
                messagebox.showwarning("Ký tự không hợp lệ", 'Tên không được chứa / \\ : * ? " < > |', parent=dlg)
                return
            if new_name == src.name:
                dlg.destroy()
                return
            dst = src.parent / new_name
            if dst.exists() and dst.name.lower() != src.name.lower():
                messagebox.showerror("Trùng tên", f"'{new_name}' đã tồn tại trong thư mục này!", parent=dlg)
                return
            try:
                src.rename(dst)
                self._log(f"✔ Đã đổi tên trên PC: '{src.name}' → '{new_name}'")
                dlg.destroy()
                self._refresh_pc_files()
                try:
                    self.pc_tree.selection_set(str(dst))
                    self.pc_tree.see(str(dst))
                except Exception:
                    pass
            except Exception as e:
                messagebox.showerror("Lỗi đổi tên", f"Không thể đổi tên:\n{e}", parent=dlg)

        T.RoundedButton(
            btn_row, text="Rút gọn chuẩn LNC", font=T.FONT_SM_BOLD, padx=10, pady=5, radius=6,
            command=_apply_suggest, **self._btn_kwargs("secondary")
        ).pack(side="left")

        T.RoundedButton(
            btn_row, text="Lưu tên mới", font=T.FONT_SM_BOLD, padx=12, pady=5, radius=6,
            command=_do_rename, **self._btn_kwargs("primary")
        ).pack(side="right", padx=(6, 0))

        T.RoundedButton(
            btn_row, text="Hủy", font=T.FONT_SM_BOLD, padx=10, pady=5, radius=6,
            command=dlg.destroy, **self._btn_kwargs("secondary")
        ).pack(side="right")

        dlg.bind("<Return>", lambda e: _do_rename())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.update_idletasks()
        x = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - dlg.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - dlg.winfo_height()) // 2)
        dlg.geometry(f"+{x}+{y}")
        entry.focus_set()
        entry.select_range(0, "end")
        self.root.wait_window(dlg)

    def _show_long_name_dialog(self, issues):
        """Hộp thoại cảnh báo & chỉnh sửa tên đích khi có tệp/thư mục vượt 31 byte ASCII của LNC."""
        result = {"approved": False, "folder_name_maps": {}, "file_name_map": {}}
        remote_cur = self.cnc_dir_var.get().strip() or "/"
        base_parent = LNCClient._normalize_base_parent(remote_cur)

        dlg = tk.Toplevel(self.root)
        dlg.title("Cảnh báo tên dài / có dấu — Chuẩn LNC 31 byte")
        dlg.configure(bg=T.BG)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.geometry("920x520")
        dlg.minsize(760, 380)

        outer = tk.Frame(dlg, bg=T.SURFACE, highlightbackground=T.BORDER_RED, highlightthickness=1, padx=16, pady=14)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        # Header cảnh báo
        hdr = tk.Frame(outer, bg=T.RED_SOFT_BG, highlightbackground=T.BORDER_RED, highlightthickness=1, padx=12, pady=10)
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(
            hdr,
            text=f"⚠ Phát hiện {len(issues)} mục vượt giới hạn 31 byte ASCII của máy CNC LNC (cổng 5555)",
            font=T.FONT_TITLE, bg=T.RED_SOFT_BG, fg=T.AMBER_TEXT, anchor="w"
        ).pack(fill="x")
        tk.Label(
            hdr,
            text=(
                "Bạn có thể chỉnh sửa trực tiếp tên đích trên máy CNC ở cột bên phải (không đổi tên tệp gốc trên PC), "
                "sau đó nhấn 'Rút gọn & Chuyển' — hoặc nhấn 'Tạm dừng' để hủy lượt chuyển này."
            ),
            font=T.FONT_SM, bg=T.RED_SOFT_BG, fg=T.TEXT_MUTED, anchor="w", wraplength=860, justify="left"
        ).pack(fill="x", pady=(4, 0))

        # Tiêu đề cột
        col_hdr = tk.Frame(outer, bg=T.SURFACE_3, padx=8, pady=6)
        col_hdr.pack(fill="x")
        tk.Label(col_hdr, text="Loại", font=T.FONT_SM_BOLD, bg=T.SURFACE_3, fg=T.TEXT, width=11, anchor="w").pack(side="left")
        tk.Label(col_hdr, text="Tên gốc trên PC", font=T.FONT_SM_BOLD, bg=T.SURFACE_3, fg=T.TEXT, width=38, anchor="w").pack(side="left", padx=(4, 8))
        tk.Label(col_hdr, text="Tên đích trên CNC (chỉnh sửa trực tiếp)", font=T.FONT_SM_BOLD, bg=T.SURFACE_3, fg=T.TEXT, anchor="w").pack(side="left", fill="x", expand=True)
        tk.Label(col_hdr, text="Byte", font=T.FONT_SM_BOLD, bg=T.SURFACE_3, fg=T.TEXT, width=9, anchor="e").pack(side="right")

        # Vùng cuộn danh sách
        list_wrap = tk.Frame(outer, bg=T.SURFACE_2, highlightbackground=T.BORDER, highlightthickness=1)
        list_wrap.pack(fill="both", expand=True, pady=(0, 8))

        canvas = tk.Canvas(list_wrap, bg=T.SURFACE_2, highlightthickness=0, bd=0)
        vscroll = ttk.Scrollbar(list_wrap, orient="vertical", command=canvas.yview)
        rows_frame = tk.Frame(canvas, bg=T.SURFACE_2)
        rows_win = canvas.create_window((0, 0), window=rows_frame, anchor="nw")
        canvas.configure(yscrollcommand=vscroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")

        def _sync_scroll(_=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(rows_win, width=canvas.winfo_width())

        rows_frame.bind("<Configure>", _sync_scroll)
        canvas.bind("<Configure>", _sync_scroll)

        def _on_wheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", _on_wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        row_entries = []
        root_vars_by_folder = {}

        for idx, it in enumerate(issues):
            row_bg = T.SURFACE_2 if idx % 2 == 0 else T.SURFACE
            rf = tk.Frame(rows_frame, bg=row_bg, padx=8, pady=5)
            rf.pack(fill="x")

            kind = it["kind"]
            if kind == "root_folder":
                badge_txt, badge_fg = "THƯ MỤC", T.AMBER_TEXT
            elif kind == "subfolder":
                badge_txt, badge_fg = "TM CON", T.TEAL_TEXT
            else:
                badge_txt, badge_fg = "TỆP", T.TEXT_MUTED

            tk.Label(rf, text=badge_txt, font=T.FONT_SM_BOLD, bg=row_bg, fg=badge_fg, width=11, anchor="w").pack(side="left")

            orig_disp = it["display_name"]
            if len(orig_disp) > 40:
                orig_disp = orig_disp[:18] + "…" + orig_disp[-20:]
            tk.Label(rf, text=orig_disp, font=T.FONT_MONO_SM, bg=row_bg, fg=T.TEXT_MUTED, width=38, anchor="w").pack(side="left", padx=(4, 8))

            var = tk.StringVar(value=it["suggested"])
            if kind == "root_folder":
                root_vars_by_folder[it["folder_root"]] = var

            ent_state = "disabled" if it.get("flatten_hint") else "normal"
            ent = tk.Entry(
                rf, textvariable=var, font=T.FONT_MONO_SM, state=ent_state,
                bg=T.BG, fg=T.TEXT, insertbackground=T.TEXT, disabledbackground=T.SURFACE_3, disabledforeground=T.TEXT_DIM,
                relief="flat", highlightbackground=T.BORDER, highlightcolor=T.RED, highlightthickness=1
            )
            ent.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 8))

            count_lbl = tk.Label(rf, text="", font=T.FONT_MONO_SM, bg=row_bg, fg=T.GREEN_TEXT, width=9, anchor="e")
            count_lbl.pack(side="right")

            row_entries.append({
                "item": it,
                "var": var,
                "entry": ent,
                "count_lbl": count_lbl,
            })

        status_var = tk.StringVar(value="Đã điền sẵn tên rút gọn chuẩn ASCII — chỉnh sửa nếu cần rồi nhấn 'Rút gọn & Chuyển'.")
        status_lbl = tk.Label(outer, textvariable=status_var, font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED, anchor="w")
        status_lbl.pack(fill="x", pady=(0, 8))

        def _get_effective_max(it):
            if it["kind"] == "subfolder":
                froot = it["folder_root"]
                if froot in root_vars_by_folder:
                    rname = root_vars_by_folder[froot].get().strip()
                else:
                    rname = Path(froot).name
                eff_root = f"{base_parent}/{rname}"
                return max(0, LNCClient.MAX_NAME_BYTES - len(eff_root.encode("utf-8")) - 1)
            return it["max_len"]

        def _validate_all(*_):
            all_ok = True
            first_err = ""
            for re_info in row_entries:
                it = re_info["item"]
                max_l = _get_effective_max(it)
                if it["kind"] == "subfolder":
                    if max_l < 5:
                        re_info["entry"].config(state="disabled", highlightbackground=T.BORDER)
                        re_info["count_lbl"].config(text="gộp tệp", fg=T.AMBER_TEXT)
                        continue
                    re_info["entry"].config(state="normal")
                    val = re_info["var"].get().strip()
                    if not val:
                        # Cho phép để trống để tự gộp tiền tố vào tên tệp
                        re_info["count_lbl"].config(text=f"gộp ({max_l})", fg=T.AMBER_TEXT)
                        re_info["entry"].config(highlightbackground=T.BORDER)
                        continue
                else:
                    val = re_info["var"].get().strip()
                is_dir = it["kind"] in ("root_folder", "subfolder")
                ok, err = LNCClient.validate_lnc_name(val, max_len=max_l, is_folder=is_dir)
                blen = len(val.encode("utf-8"))
                re_info["count_lbl"].config(text=f"{blen}/{max_l}", fg=T.GREEN_TEXT if ok else T.ERROR_TEXT)
                re_info["entry"].config(highlightbackground=T.BORDER if ok else T.ERROR_TEXT)
                if not ok:
                    all_ok = False
                    if not first_err:
                        first_err = f"{it['display_name']}: {err}"
            if all_ok:
                status_var.set("✔ Tất cả tên đích đều hợp lệ chuẩn LNC (ASCII ≤ 31 byte).")
                status_lbl.config(fg=T.GREEN_TEXT)
            else:
                status_var.set(f"⚠ {first_err}")
                status_lbl.config(fg=T.ERROR_TEXT)
            return all_ok, first_err

        for re_info in row_entries:
            re_info["var"].trace_add("write", _validate_all)
        _validate_all()

        def _reset_defaults():
            for re_info in row_entries:
                re_info["var"].set(re_info["item"]["suggested"])
            _validate_all()

        def _confirm():
            ok, err = _validate_all()
            if not ok:
                messagebox.showwarning("Tên đích chưa hợp lệ", err, parent=dlg)
                return

            # Chống trùng tên đích sau khi người dùng tự sửa
            seen_roots = set()
            seen_files_by_group = {}
            folder_maps = {}
            file_map = {}

            for re_info in row_entries:
                it = re_info["item"]
                val = re_info["var"].get().strip()
                kind = it["kind"]
                if kind == "subfolder" and (_get_effective_max(it) < 5 or not val):
                    continue
                if kind == "root_folder":
                    if val.lower() in seen_roots:
                        messagebox.showwarning("Trùng tên thư mục", f"Tên thư mục đích '{val}' bị trùng! Vui lòng chỉnh khác nhau.", parent=dlg)
                        return
                    seen_roots.add(val.lower())
                    folder_maps.setdefault(it["folder_root"], {})["ROOT"] = val
                elif kind == "subfolder":
                    folder_maps.setdefault(it["folder_root"], {})[it["map_key"]] = val
                else:
                    if it["folder_root"]:
                        rel_dir = str(Path(it["map_key"][5:]).parent).replace("\\", "/")
                        grp = (it["folder_root"], rel_dir.lower())
                        s = seen_files_by_group.setdefault(grp, set())
                        if val.lower() in s:
                            messagebox.showwarning("Trùng tên tệp", f"Tên tệp đích '{val}' bị trùng trong cùng thư mục! Vui lòng chỉnh khác nhau.", parent=dlg)
                            return
                        s.add(val.lower())
                        folder_maps.setdefault(it["folder_root"], {})[it["map_key"]] = val
                    else:
                        s = seen_files_by_group.setdefault(("__BATCH__", ""), set())
                        if val.lower() in s:
                            messagebox.showwarning("Trùng tên tệp", f"Tên tệp đích '{val}' bị trùng! Vui lòng chỉnh khác nhau.", parent=dlg)
                            return
                        s.add(val.lower())
                        file_map[it["map_key"]] = val

            result["approved"] = True
            result["folder_name_maps"] = folder_maps
            result["file_name_map"] = file_map
            dlg.destroy()

        def _pause():
            result["approved"] = False
            dlg.destroy()

        btn_row = tk.Frame(outer, bg=T.SURFACE)
        btn_row.pack(fill="x")

        T.RoundedButton(
            btn_row, text="↺ Rút gọn mặc định", font=T.FONT_SM_BOLD, padx=10, pady=6, radius=6,
            command=_reset_defaults, **self._btn_kwargs("secondary")
        ).pack(side="left")

        T.RoundedButton(
            btn_row, text="✔ Rút gọn & Chuyển", font=T.FONT_SM_BOLD, padx=14, pady=6, radius=6,
            command=_confirm, **self._btn_kwargs("primary")
        ).pack(side="right", padx=(8, 0))

        T.RoundedButton(
            btn_row, text="⏸ Tạm dừng / Hủy", font=T.FONT_SM_BOLD, padx=12, pady=6, radius=6,
            command=_pause, **self._btn_kwargs("red_outline")
        ).pack(side="right")

        dlg.protocol("WM_DELETE_WINDOW", _pause)
        dlg.bind("<Escape>", lambda e: _pause())
        dlg.update_idletasks()
        x = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - dlg.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - dlg.winfo_height()) // 2)
        dlg.geometry(f"+{x}+{y}")
        self.root.wait_window(dlg)
        return result if result["approved"] else None

    def _delete_selected_pc(self):
        """Xóa các tệp/thư mục được chọn trên máy tính."""
        raw_sel = list(self.pc_tree.selection())
        selected = [x for x in raw_sel if x != "__UP_PC__"]
        if not selected:
            messagebox.showwarning("Chưa chọn file", "Vui lòng chọn ít nhất một file trên máy tính để xóa!")
            return

        if not messagebox.askyesno("Xác nhận xóa", f"Bạn có chắc muốn xóa {len(selected)} tệp/thư mục đã chọn trên máy tính không?"):
            return

        deleted_count = 0
        for item_path in selected:
            ok, msg = self.lnc_client.delete_local_file(item_path)
            if ok:
                deleted_count += 1
                self._log(f"Đã xóa trên PC: {Path(item_path).name}")

        self._refresh_pc_files()
        messagebox.showinfo("Đã xóa", f"Đã xóa {deleted_count} mục trên máy tính thành công.")

    # --------------------------------------------------------------------------
    # XỬ LÝ DỮ LIỆU BẢNG MÁY CNC (CNC SIDE)
    # --------------------------------------------------------------------------
    def _go_up_cnc(self):
        """Lên thư mục cha trên máy CNC."""
        cur = self.cnc_dir_var.get().strip().strip("/")
        if "/" in cur:
            parent = "/" + cur.rsplit("/", 1)[0]
        else:
            parent = "/"
        self.cnc_dir_var.set(parent)
        self._refresh_cnc_files()

    def _apply_tree_file_style(self, tree, item_id: str, base_name: str, is_danger: bool, is_pc: bool = True):
        """Cập nhật màu nền đỏ đậm + icon nguy hiểm cho file có dao chưa chạm ván hoặc đâm bàn."""
        if not tree.exists(item_id):
            return
        icons = getattr(self, "_tree_icons", {})
        too_long = self._file_exceeds_lnc_limit(base_name)
        if is_danger:
            tag = "file_danger"
            ico = "file_danger"
            suffix = " [!Z]" + (" [>31]" if (is_pc and too_long) else "")
        elif too_long:
            tag = "file_warn"
            ico = "file_warn"
            suffix = " [>31]" if is_pc else ""
        else:
            tag = "file_nc"
            ico = "file_nc"
            suffix = ""
        kw: dict[str, Any] = {"tags": (tag,), "text": f"  {base_name}{suffix}"}
        if ico in icons:
            kw["image"] = icons[ico]
        tree.item(item_id, **kw)

    def _start_pc_hazard_scan(self, entries):
        """Quét ngầm độ sâu Z cho danh sách file G-code PC để tô nền đỏ đậm file nguy hiểm (0 giật UI)."""
        self._pc_scan_gen += 1
        gen = self._pc_scan_gen

        def _worker():
            for cache_k, base_name in entries:
                if gen != self._pc_scan_gen:
                    return
                path_str = cache_k[0]
                is_danger, _codes = GCodeParser.check_file_z_danger(path_str)
                self._pc_hazard_cache[cache_k] = is_danger
                if is_danger and gen == self._pc_scan_gen:
                    self._schedule_ui(
                        lambda p=path_str, bn=base_name, g=gen: (
                            g == self._pc_scan_gen and self._apply_tree_file_style(self.pc_tree, p, bn, True, is_pc=True)
                        )
                    )

        threading.Thread(target=_worker, daemon=True).start()

    def _start_cnc_cached_hazard_scan(self, entries):
        """Kiểm tra ngầm các file CNC đã có sẵn trong preview cache để tô nền đỏ đậm ngay khi mở thư mục."""
        import tempfile
        cache_dir = Path(tempfile.gettempdir()) / "cnc_lan_preview_cache"

        def _worker():
            for sig, item_name in entries:
                ip_cur, remote_folder, raw_name, meta_size, meta_date = sig
                cache_key = hashlib.md5(
                    f"{ip_cur}|{remote_folder}|{raw_name}|{meta_size}|{meta_date}".encode("utf-8")
                ).hexdigest()[:12]
                cached_file = cache_dir / cache_key / raw_name
                if cached_file.exists() and cached_file.stat().st_size > 0:
                    is_danger, _codes = GCodeParser.check_file_z_danger(cached_file)
                    self._cnc_hazard_cache[sig] = is_danger
                    if is_danger:
                        self._schedule_ui(
                            lambda nm=item_name: self._apply_tree_file_style(self.cnc_tree, nm, nm, True, is_pc=False)
                        )

        threading.Thread(target=_worker, daemon=True).start()

    def _load_cnc_preview_for(self, raw_name: str, force_reload: bool = False):
        """Tải & hiển thị đúng phiên bản tệp từ máy CNC (tách biệt hoàn toàn khỏi PC, chống cache cũ)."""
        if not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        raw_name = raw_name.strip().lstrip("/")
        p = Path(raw_name)
        self._preview_req_id += 1
        req_id = self._preview_req_id
        self._active_preview_source = "cnc"
        self._active_preview_ref = raw_name
        meta = self._cnc_item_meta.get(raw_name, {})
        meta_size = meta.get("size", "")
        meta_date = meta.get("date", "")
        remote_folder = self.cnc_dir_var.get().strip() or "/"
        ip_cur = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        self._active_cnc_sig = (ip_cur, remote_folder, raw_name, meta_size, meta_date)

        if p.suffix.lower() not in (".nc", ".tap", ".gcode", ".txt"):
            self.preview_frame.clear(f"📁 Thư mục CNC: {raw_name}\n(Nhấp vào tệp .nc để xem trước đường cắt)")
            return

        # Cache key kèm IP + thư mục + tên + size + date để tự làm mới khi file cùng tên bị sửa
        import tempfile
        cache_dir = Path(tempfile.gettempdir()) / "cnc_lan_preview_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_key = hashlib.md5(
            f"{ip_cur}|{remote_folder}|{raw_name}|{meta_size}|{meta_date}".encode("utf-8")
        ).hexdigest()[:12]
        sub_cache_dir = cache_dir / cache_key
        sub_cache_dir.mkdir(parents=True, exist_ok=True)
        cached_file = sub_cache_dir / raw_name

        if not force_reload and meta_size != "" and cached_file.exists() and cached_file.stat().st_size > 0:
            self.preview_frame.load_file(
                cached_file, source_label="CNC", display_name=raw_name, modified_hint=meta_date or None
            )
            if self.preview_frame.parsed_data:
                codes = GCodeParser.get_z_danger_codes(self.preview_frame.parsed_data.get("analysis"))
                self._cnc_hazard_cache[self._active_cnc_sig] = bool(codes)
                self._apply_tree_file_style(self.cnc_tree, raw_name, raw_name, bool(codes), is_pc=False)
            return

        # Tải trực tiếp từ máy CNC về bộ nhớ đệm riêng cho phiên bản này
        def _fetch_cnc_preview():
            self._schedule_ui(
                lambda: req_id == self._preview_req_id and self.preview_frame.clear(
                    f"⏳ Đang tải bản vẽ '{raw_name}' trực tiếp từ máy CNC..."
                )
            )
            client = self.get_active_client()
            if force_reload and cached_file.exists():
                try:
                    cached_file.unlink()
                except Exception:
                    pass
            ok, msg = client.download_file_to_pc(raw_name, dest_dir=sub_cache_dir, remote_folder=remote_folder)

            def _apply():
                if req_id != self._preview_req_id:
                    return
                if ok and cached_file.exists() and cached_file.stat().st_size > 0:
                    self.preview_frame.load_file(
                        cached_file, source_label="CNC", display_name=raw_name, modified_hint=meta_date or None
                    )
                    if self.preview_frame.parsed_data:
                        codes = GCodeParser.get_z_danger_codes(self.preview_frame.parsed_data.get("analysis"))
                        self._cnc_hazard_cache[self._active_cnc_sig] = bool(codes)
                        self._apply_tree_file_style(self.cnc_tree, raw_name, raw_name, bool(codes), is_pc=False)
                else:
                    self.preview_frame.clear(f"Không thể tải bản vẽ '{raw_name}' từ CNC.")

            self._schedule_ui(_apply)

        threading.Thread(target=_fetch_cnc_preview, daemon=True).start()

    def _on_cnc_select(self, event=None):
        """Khi người dùng chọn tệp/thư mục bên bảng CNC -> Xem trước đường dao THẬT từ CNC."""
        if self._suppress_tree_select or not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        sel = self.cnc_tree.selection()
        if not sel or sel[0] == "__UP_CNC__":
            return
        self._load_cnc_preview_for(sel[0], force_reload=False)

    def _on_cnc_tree_double_click(self, event=None):
        """Xử lý nhấp đúp chuột vào tệp/thư mục máy CNC để chuyển đổi thư mục."""
        sel = self.cnc_tree.focus()
        if not sel:
            return
        if sel == "__UP_CNC__":
            self._go_up_cnc()
            return
        item_vals = self.cnc_tree.item(sel, "values")
        disp_name = item_vals[0] if item_vals else sel
        if self._is_cnc_item_folder(sel):
            clean_sub = sel.strip().lstrip("/")
            cur = self.cnc_dir_var.get().strip().strip("/")
            if cur and cur not in ("/", "ncfiles_0"):
                new_folder = f"/{cur}/{clean_sub}"
            else:
                new_folder = f"/{clean_sub}"
            self.cnc_dir_var.set(new_folder)
            self._refresh_cnc_files()
        else:
            # Nhấp đúp vào tệp trên CNC -> Hỏi tải nhanh về máy tính
            dest_dir = Path(self.pc_path_var.get().strip() or self.current_pc_dir)
            clean_name = sel.strip().lstrip("/")
            local_target = dest_dir / clean_name
            if local_target.exists():
                msg = (
                    f"⚠️ Tệp '{clean_name}' ĐÃ TỒN TẠI trên máy tính!\n\n"
                    f"Bạn có muốn GHI ĐÈ lên tệp cũ trên máy tính không?\n\n"
                    f"• Chọn 'Yes': GHI ĐÈ tệp trên máy tính.\n"
                    f"• Chọn 'No': QUAY LẠI (Không tải)."
                )
                if not messagebox.askyesno("Cảnh báo trùng tên trên máy tính", msg, icon="warning"):
                    self._log(f"Đã hủy tải '{clean_name}' (tránh ghi đè trùng tên trên máy tính).")
                    return
            else:
                if not messagebox.askyesno("Tải tệp về máy tính", f"Bạn có muốn tải tệp '{clean_name}' từ máy CNC về máy tính không?"):
                    return

            self.cnc_tree.selection_set(sel)
            self._download_selected_to_pc()

    def _refresh_cnc_files(self):
        """Nạp danh sách file/thư mục thật từ bộ nhớ máy CNC vào Treeview."""
        prev_sel = [x for x in self.cnc_tree.selection() if x != "__UP_CNC__"]
        raw_dir = self.cnc_dir_var.get().strip() or "/"
        clean_dir = raw_dir.strip().lstrip("/")
        if not clean_dir or clean_dir == "ncfiles_0":
            remote_query = "ncfiles_0"
            display_path = "/"
        else:
            remote_query = f"ncfiles_0/{clean_dir}" if not clean_dir.startswith("ncfiles_0") else clean_dir
            display_path = f"/{clean_dir}"

        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        self.lnc_client.host = ip
        self._log(f"Đang đồng bộ thư mục '{display_path}' trên máy CNC ({ip})...")
        self.btn_refresh_cnc.config(state="disabled")

        def _worker():
            client = self.get_active_client()
            proto = self._get_protocol_key()
            target_folder = remote_query if proto in ("lnc", "auto") else display_path
            items = client.list_cnc_files(target_folder)

            def _update_ui():
                self.btn_refresh_cnc.config(state="normal")
                for item in self.cnc_tree.get_children():
                    self.cnc_tree.delete(item)

                # Nếu đang ở thư mục con, hiển thị dòng quay lại thư mục cha
                icons = getattr(self, "_tree_icons", {})
                if display_path != "/":
                    up_kw = {"image": icons["folder_up"]} if "folder_up" in icons else {}
                    self.cnc_tree.insert(
                        "", "end", iid="__UP_CNC__", text="  .. [Quay lại thư mục cha]",
                        values=("", ""),
                        tags=("folder",), **up_kw
                    )

                if items:
                    self.is_connected = True
                    self.status_badge.config(text=f"● Đã kết nối ({ip})", fg=T.GREEN_TEXT)
                    self.btn_ping.config(state="disabled")
                    self.btn_disconnect.config(state="normal")
                    self.btn_upload_cnc.config(state="normal")
                    self.btn_download_pc.config(state="normal")

                    subfolders = ["/"]
                    self._cnc_item_meta = {}
                    shown_cnc = 0
                    hidden_cnc = 0
                    cnc_cached_to_scan = []
                    for it in items:
                        is_f = it.get("is_folder", False)
                        self._cnc_item_meta[it["name"]] = {
                            "size": it.get("size", 0),
                            "date": it.get("date", ""),
                            "is_folder": is_f,
                        }
                        if is_f:
                            clean_nm = it["name"].strip().lstrip("/")
                            too_long = (not clean_nm.isascii()) or (len(clean_nm.encode("utf-8")) > LNCClient.MAX_ROOT_FOLDER_BYTES)
                            ico_key = "folder_warn" if too_long else "folder"
                            tag_tuple = ("folder_warn",) if too_long else ("folder",)
                            size_display = "<DIR>"
                            disp_text = f"  {it['name']}"
                        else:
                            if Path(it["name"]).suffix.lower() not in self.GCODE_EXTS:
                                hidden_cnc += 1
                                continue
                            sig_it = (ip, raw_dir, it["name"], it.get("size", 0), it.get("date", ""))
                            is_danger = bool(self._cnc_hazard_cache.get(sig_it, False))
                            file_too_long = self._file_exceeds_lnc_limit(it["name"])
                            if is_danger:
                                ico_key = "file_danger"
                                tag_tuple = ("file_danger",)
                                disp_text = f"  {it['name']} [!Z]"
                            elif file_too_long:
                                ico_key = "file_warn"
                                tag_tuple = ("file_warn",)
                                disp_text = f"  {it['name']}"
                            else:
                                ico_key = "file_nc"
                                tag_tuple = ("file_nc",)
                                disp_text = f"  {it['name']}"
                            size_display = f"{it.get('size', 0):,}"
                            if sig_it not in self._cnc_hazard_cache:
                                cnc_cached_to_scan.append((sig_it, it["name"]))
                        shown_cnc += 1
                        ic_kw = {"image": icons[ico_key]} if ico_key in icons else {}
                        self.cnc_tree.insert(
                            "", "end", iid=it["name"], text=disp_text,
                            values=(self._compact_date(it.get("date", "")), size_display),
                            tags=tag_tuple, **ic_kw
                        )
                        if is_f and display_path == "/":
                            subfolders.append(it["name"] if it["name"].startswith("/") else f"/{it['name']}")

                    if cnc_cached_to_scan:
                        self._start_cnc_cached_hazard_scan(cnc_cached_to_scan)

                    if display_path == "/":
                        self.cnc_dir_cb["values"] = subfolders

                    cnc_txt = f"{shown_cnc} mục" if not hidden_cnc else f"{shown_cnc} mục (ẩn {hidden_cnc})"
                    self.cnc_count_lbl.config(text=cnc_txt)
                    self._log(f"✔ Đã nạp thư mục '{display_path}' ({shown_cnc} mục G-code).")

                    keep_ids = [sid for sid in prev_sel if self.cnc_tree.exists(sid)]
                    if keep_ids:
                        self._suppress_tree_select = True
                        try:
                            self.cnc_tree.selection_set(keep_ids)
                        finally:
                            self._suppress_tree_select = False
                        if self._active_preview_source == "cnc" and self._active_preview_ref in keep_ids:
                            meta = self._cnc_item_meta.get(self._active_preview_ref, {})
                            new_sig = (ip, raw_dir, self._active_preview_ref, meta.get("size", ""), meta.get("date", ""))
                            if new_sig != self._active_cnc_sig:
                                self._load_cnc_preview_for(self._active_preview_ref, force_reload=False)
                else:
                    self._cnc_item_meta = {}
                    self.cnc_count_lbl.config(text="0 mục trên CNC")
                    err = getattr(client, "last_error", None)
                    if err:
                        self._log(f"⚠️ Lỗi đồng bộ tệp CNC ({ip}): {err}")
                    elif not self.is_connected:
                        self._log(f"Máy CNC ({ip}) hiện chưa phản hồi. Vui lòng bật máy hoặc kiểm tra cáp mạng LAN.")
                    else:
                        self._log(f"Thư mục '{display_path}' trên máy CNC hiện không có tệp nào.")

            self._schedule_ui(_update_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _delete_selected_cnc(self):
        """Xóa các tệp hoặc thư mục được chọn trên máy CNC."""
        if not self.is_connected:
            messagebox.showwarning("Chưa kết nối", "Máy CNC chưa được kết nối! Vui lòng nhấn 'Kết Nối Máy CNC' trước.")
            return

        raw_selected = list(self.cnc_tree.selection())
        selected = [x for x in raw_selected if x != "__UP_CNC__"]
        if not selected:
            messagebox.showwarning("Chưa chọn file", "Vui lòng chọn ít nhất một file/thư mục trên máy CNC để xóa!")
            return

        if not messagebox.askyesno("Xác nhận xóa trên CNC", f"Bạn có chắc chắn muốn xóa {len(selected)} mục trên máy CNC ({self.ip_var.get()}) không?\nThao tác này giúp giải phóng bộ nhớ của máy CNC."):
            return

        # Thu thập thông tin các mục cần xóa ngay trên luồng chính (Thread-safe)
        items_to_delete = []
        for item_name in selected:
            is_folder = self._is_cnc_item_folder(item_name)
            items_to_delete.append((item_name, is_folder))

        cur_ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        self.lnc_client.host = cur_ip
        self._log(f"Đang xóa {len(selected)} mục trên máy CNC ({cur_ip})...")
        remote_dir = self.cnc_dir_var.get().strip() or "/"

        def _del_worker():
            time.sleep(0.3)  # Đảm bảo socket từ thao tác refresh trước đó được đóng hoàn toàn
            client = self.get_active_client()
            folders = [name for name, is_f in items_to_delete if is_f]
            files = [name for name, is_f in items_to_delete if not is_f]

            deleted_count = 0

            # 1. Xóa các thư mục được chọn (xóa đệ quy sạch sẽ 100% cả cha lẫn con)
            for f_name in folders:
                def _prog(data):
                    if "deleted_file" in data:
                        self._schedule_ui(lambda fn=data["deleted_file"]: self._log(f"  - Đang dọn tệp CNC: {fn}"))
                    elif "deleted_folder" in data:
                        self._schedule_ui(lambda dn=data["deleted_folder"]: self._log(f"  ✔ Đã xóa thư mục CNC: {dn}"))

                ok, msg = client.delete_cnc_file(f_name, remote_folder=remote_dir, is_folder=True, progress_callback=_prog)
                if ok:
                    deleted_count += 1
                    # Cập nhật UI ngay lập tức
                    self._schedule_ui(lambda n=f_name: self.cnc_tree.delete(n) if self.cnc_tree.exists(n) else None)
                    self._schedule_ui(lambda n=f_name, m=msg: self._log(f"✔ Đã xóa thư mục trên CNC: {n} ({m})"))
                else:
                    self._schedule_ui(lambda n=f_name, m=msg: self._log(f"✖ Không thể xóa thư mục {n}: {m}"))

            # 2. Xóa các file đơn lẻ (dùng delete_cnc_batch với retry tự động)
            if files:
                def _file_prog(data):
                    fn = data.get("file", "")
                    if data.get("success"):
                        self._schedule_ui(lambda f=fn: self.cnc_tree.delete(f) if self.cnc_tree.exists(f) else None)
                        self._schedule_ui(lambda f=fn: self._log(f"  ✔ Đã xóa tệp CNC: {f}"))
                    else:
                        self._schedule_ui(lambda f=fn: self._log(f"  ✖ Lỗi xóa tệp CNC: {f}"))

                ok, msg = client.delete_cnc_batch(files, remote_folder=remote_dir, progress_callback=_file_prog)
                if ok:
                    deleted_count += len(files)
                    for f in files:
                        self._schedule_ui(lambda fn=f: self.cnc_tree.delete(fn) if self.cnc_tree.exists(fn) else None)
                    self._schedule_ui(lambda m=msg: self._log(f"✔ {m}"))
                else:
                    self._schedule_ui(lambda m=msg: self._log(f"✖ {m}"))

            def _del_done():
                cur_rem = len([x for x in self.cnc_tree.get_children() if x != "__UP_CNC__"])
                self.cnc_count_lbl.config(text=f"{cur_rem} mục trên CNC")
                # Chờ 0.6s để bộ nhớ socket máy CNC kịp giải phóng trước khi đồng bộ lại danh sách
                self.root.after(600, self._refresh_cnc_files)
                messagebox.showinfo("Đã xóa trên CNC", f"Đã hoàn tất xóa {deleted_count}/{len(selected)} mục trên máy CNC.")

            self._schedule_ui(_del_done)

        threading.Thread(target=_del_worker, daemon=True).start()

    def _select_all_tree(self, tree):
        """Chọn tất cả các dòng trong bảng (trừ dòng quay lại thư mục cha)."""
        all_items = [x for x in tree.get_children() if x not in ("__UP_PC__", "__UP_CNC__")]
        tree.selection_set(all_items)

    # --------------------------------------------------------------------------
    # CHUYỂN TẢI: NẠP CNC & TẢI VỀ
    # --------------------------------------------------------------------------
    def _upload_selected_to_cnc(self):
        """Nạp các tệp/thư mục được chọn từ PC sang Máy CNC."""
        if not self.is_connected:
            messagebox.showwarning("Chưa kết nối", "Máy CNC chưa được kết nối! Vui lòng nhấn '🔄 Kết Nối Máy CNC' trước khi nạp tệp.")
            return

        raw_sel = list(self.pc_tree.selection())
        selected = [x for x in raw_sel if x != "__UP_PC__"]
        if not selected:
            messagebox.showwarning("Chưa chọn file", "Vui lòng tích chọn ít nhất 1 tệp hoặc thư mục bên bảng Máy tính (PC) trước khi Nạp!")
            return

        # Kiểm tra trùng tên với tệp/thư mục đang có trên CNC
        existing_cnc = set()
        for item_id in self.cnc_tree.get_children():
            if item_id != "__UP_CNC__":
                clean = item_id.strip().lstrip("/")
                existing_cnc.add(clean.lower())
                existing_cnc.add(clean)

        proto = self._get_protocol_key()
        paths = [Path(item_path) for item_path in selected if Path(item_path).exists()]
        if not paths:
            messagebox.showwarning("Không tìm thấy tệp", "Các tệp/thư mục đã chọn không còn tồn tại trên máy tính!")
            return

        # Phương án B: Quét trước tên dài / có dấu khi nạp qua LNC (5555) -> cảnh báo + cho chỉnh sửa tên đích
        approved_auto_shorten = False
        folder_name_maps = {}
        file_name_map = {}
        remote_dir = self.cnc_dir_var.get().strip() or "/"
        if proto in ("lnc", "auto"):
            issues = LNCClient.inspect_lnc_upload_names(paths, parent_folder=remote_dir)
            if issues:
                choice = self._show_long_name_dialog(issues)
                if choice is None:
                    self._log("⏸ Đã tạm dừng nạp tệp (có tệp/thư mục vượt giới hạn 31 byte ASCII của LNC).")
                    self.prog_label.config(text="⏸ Đã tạm dừng do tên quá dài / có dấu.", fg=T.AMBER_TEXT)
                    return
                approved_auto_shorten = True
                folder_name_maps = choice.get("folder_name_maps", {})
                file_name_map = choice.get("file_name_map", {})

        # Kiểm tra trùng tên với tệp/thư mục đang có trên CNC (dùng tên đích thực tế sau khi duyệt)
        existing_cnc = set()
        for item_id in self.cnc_tree.get_children():
            if item_id != "__UP_CNC__":
                clean = item_id.strip().lstrip("/")
                existing_cnc.add(clean.lower())
                existing_cnc.add(clean)

        conflicts = []
        for p_obj in paths:
            cands = [p_obj.name, p_obj.name.lower()]
            if proto in ("lnc", "auto"):
                if p_obj.is_dir():
                    r_map = folder_name_maps.get(str(p_obj.resolve()), {})
                    eff = r_map.get("ROOT", p_obj.name)
                    cands.extend([eff, eff.lower()])
                else:
                    eff = file_name_map.get(f"FILE:{str(p_obj.resolve())}", LNCClient.normalize_file_name(p_obj.name))
                    cands.extend([eff, eff.lower()])
            if any(c in existing_cnc for c in cands):
                conflicts.append(p_obj.name)

        if conflicts:
            conflict_names = ", ".join(conflicts[:5])
            if len(conflicts) > 5:
                conflict_names += f" và {len(conflicts) - 5} mục khác..."
            msg = (
                f"⚠️ CẢNH BÁO TRÙNG TÊN TRÊN MÁY CNC:\n\n"
                f"Thư mục '{remote_dir}' trên máy CNC đã có sẵn các mục trùng tên:\n"
                f"👉 {conflict_names}\n\n"
                f"Bạn có muốn GHI ĐÈ (Overwrite) lên dữ liệu cũ trên máy CNC không?\n\n"
                f"• Chọn 'Yes' (Có): GHI ĐÈ dữ liệu mới.\n"
                f"• Chọn 'No' (Không): QUAY LẠI (Hủy bỏ nạp tệp)."
            )
            if not messagebox.askyesno("Xác nhận ghi đè trên máy CNC", msg, icon="warning"):
                self._log("Đã hủy thao tác nạp tệp (quay lại do trùng tên trên máy CNC).")
                return

        self._save_machine_from_ui()
        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        self._upload_results = []
        self._log(f"Bắt đầu nạp {len(paths)} mục từ PC sang Máy CNC ({ip})...")
        self.btn_upload_cnc.config(state="disabled")

        # Đưa TẤT CẢ mục vào hàng đợi TRƯỚC, rồi trigger worker 1 lần duy nhất
        # (tránh race condition khi worker kết thúc trước khi enqueue hết)
        added = self.engine.enqueue_items(
            paths,
            auto_shorten=approved_auto_shorten,
            folder_name_maps=folder_name_maps,
            file_name_map=file_name_map,
        )
        if added == 0:
            self.btn_upload_cnc.config(state="normal")
            messagebox.showwarning("Không tìm thấy tệp", "Các tệp/thư mục đã chọn không còn tồn tại trên máy tính!")

    def _download_selected_to_pc(self):
        """Tải các tệp hoặc thư mục được chọn từ Máy CNC về thư mục Máy tính."""
        if not self.is_connected:
            messagebox.showwarning("Chưa kết nối", "Máy CNC chưa được kết nối! Vui lòng nhấn '🔄 Kết Nối Máy CNC' trước khi tải về.")
            return

        raw_selected = list(self.cnc_tree.selection())
        selected = [x for x in raw_selected if x != "__UP_CNC__"]
        if not selected:
            messagebox.showwarning("Chưa chọn file", "Vui lòng chọn ít nhất 1 tệp hoặc thư mục trên máy CNC để tải về máy tính!")
            return

        dest_dir = Path(self.pc_path_var.get().strip() or self.current_pc_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Kiểm tra trùng tên với tệp/thư mục đang có trên máy tính
        conflicts = []
        for name in selected:
            clean_name = name.strip().lstrip("/")
            local_target = dest_dir / clean_name
            if local_target.exists():
                conflicts.append(clean_name)

        if conflicts:
            conflict_names = ", ".join(conflicts[:5])
            if len(conflicts) > 5:
                conflict_names += f" và {len(conflicts) - 5} mục khác..."
            msg = (
                f"⚠️ CẢNH BÁO TRÙNG TÊN TRÊN MÁY TÍNH:\n\n"
                f"Thư mục máy tính ({dest_dir.name}) đã có sẵn các mục trùng tên:\n"
                f"👉 {conflict_names}\n\n"
                f"Bạn có muốn GHI ĐÈ (Overwrite) lên dữ liệu cũ trên máy tính không?\n\n"
                f"• Chọn 'Yes' (Có): GHI ĐÈ tệp trên máy tính.\n"
                f"• Chọn 'No' (Không): QUAY LẠI (Hủy bỏ tải về)."
            )
            if not messagebox.askyesno("Xác nhận ghi đè trên máy tính", msg, icon="warning"):
                self._log("Đã hủy thao tác tải về (quay lại do trùng tên trên máy tính).")
                return

        total_items = len(selected)

        self._log(f"Bắt đầu tải {total_items} mục từ Máy CNC về máy tính...")
        self.btn_download_pc.config(state="disabled")
        remote_dir = self.cnc_dir_var.get().strip() or "/"

        def _dl_worker():
            client = self.get_active_client()
            downloaded = 0
            for idx, name in enumerate(selected, 1):
                is_folder = self._is_cnc_item_folder(name)

                def _update_prog(i=idx, n=name):
                    self.prog_label.config(text=f"Đang tải [{i}/{total_items}]: {n}...", fg=T.TEAL_TEXT)
                    self.progress_bar["value"] = int((i / total_items) * 100)
                self._schedule_ui(_update_prog)

                if is_folder:
                    clean_folder = name.strip().lstrip("/")
                    ok, msg = client.download_folder_to_pc(
                        clean_folder,
                        dest_dir=dest_dir,
                        progress_callback=lambda cur_f, tot_f, fn: self._schedule_ui(
                            lambda: self.prog_label.config(text=f"Đang tải {fn} ({cur_f}/{tot_f})...")
                        )
                    )
                else:
                    ok, msg = client.download_file_to_pc(name, dest_dir, remote_folder=remote_dir)

                if ok:
                    downloaded += 1
                    self._schedule_ui(lambda m=msg: self._log(f"✔ {m}"))
                else:
                    self._schedule_ui(lambda n=name, m=msg: self._log(f"✖ Lỗi tải: {n} -> {m}"))

            def _dl_done():
                self.btn_download_pc.config(state="normal")
                self.prog_label.config(text=f"✔ Hoàn thành tải {downloaded}/{total_items} mục về máy tính.", fg=T.GREEN_TEXT)
                self._refresh_pc_files()
                messagebox.showinfo("Tải về thành công", f"Đã tải {downloaded}/{total_items} mục từ máy CNC về máy tính:\n{dest_dir}")

            self._schedule_ui(_dl_done)

        threading.Thread(target=_dl_worker, daemon=True).start()

    # --------------------------------------------------------------------------
    # QUẢN LÝ KẾT NỐI VÀ DANH SÁCH MÁY CNC
    # --------------------------------------------------------------------------
    def _get_protocol_key(self):
        disp = self.proto_display_var.get()
        return self.proto_map.get(disp, "lnc")

    def _refresh_machine_combobox(self):
        """Tải và đồng bộ danh sách máy CNC vào hộp chọn Dropdown."""
        machines = self.config_mgr.get_machines()
        if not machines:
            default_m = {
                "id": "cnc_01",
                "name": "Máy Cắt CNC 1",
                "protocol": "lnc",
                "host": T.DEFAULT_CNC_HOST,
                "port": 5555,
                "remote_folder": "/",
                "is_active": True
            }
            self.config_mgr.add_or_update_machine(default_m)
            machines = [default_m]

        # Kiểm tra danh sách tên máy để ưu tiên hiển thị chỉ tên (ví dụ: Rio 2)
        name_counts = {}
        for m in machines:
            nm = m.get("name", "Máy CNC").strip() or "Máy CNC"
            name_counts[nm] = name_counts.get(nm, 0) + 1

        self.machine_display_to_id.clear()
        display_list = []
        for m in machines:
            nm = m.get("name", "Máy CNC").strip() or "Máy CNC"
            disp = nm if name_counts[nm] == 1 else f"{nm} ({m.get('host', T.DEFAULT_CNC_HOST)})"
            display_list.append(disp)
            self.machine_display_to_id[disp] = m.get("id")

        self.machine_cb["values"] = display_list

        # Chọn máy đang active hoặc máy đầu tiên
        active_m = self.config_mgr.get_active_machine() or machines[0]
        act_name = active_m.get("name", "Máy CNC").strip() or "Máy CNC"
        active_disp = act_name if name_counts.get(act_name, 1) == 1 else f"{act_name} ({active_m.get('host', T.DEFAULT_CNC_HOST)})"
        self.selected_machine_display_var.set(active_disp)
        self._load_machine_details(active_m)

    def _load_machine_details(self, m):
        """Nạp thông số của máy CNC cụ thể lên giao diện."""
        if not m:
            return
        self.current_machine_id = m.get("id")
        name = m.get("name", "Máy CNC")
        host = m.get("host", T.DEFAULT_CNC_HOST)
        port = m.get("port", 5555)
        proto = m.get("protocol", "lnc")

        self.machine_name_var.set(name)
        self.ip_var.set(host)
        self.port_var.set(str(port))
        for disp, k in self.proto_map.items():
            if k == proto:
                self.proto_display_var.set(disp)
                break

        self.lnc_client.host = host

        # Cập nhật tiêu đề bảng CNC và tiêu đề cửa sổ chính
        if hasattr(self, "cnc_frame"):
            self.cnc_frame.config(text=f" 📠 Máy CNC: {name} ({host}) ")
        self.root.title(f"CNC LAN Transfer {T.APP_VERSION} - Quản Lý & Truyền Tệp CNC [{name} - {host}]")

    def _load_current_machine(self):
        """Hàm tương thích cũ, chuyển tiếp sang _refresh_machine_combobox."""
        self._refresh_machine_combobox()

    def _on_machine_selected(self, event=None):
        """Sự kiện khi người dùng chọn máy CNC từ danh sách Dropdown."""
        disp = self.selected_machine_display_var.get()
        m_id = self.machine_display_to_id.get(disp)
        if not m_id:
            return

        m = self.config_mgr.get_machine(m_id)
        if not m:
            return

        # Nếu đang kết nối với IP khác, tự động ngắt kết nối máy cũ
        if self.is_connected and m.get("host") != self.ip_var.get().strip():
            self._disconnect_cnc()

        self.config_mgr.set_active_machine(m_id)
        self._load_machine_details(m)
        self._log(f"Đã chọn máy CNC: '{m.get('name')}' ({m.get('host')}). Bấm '⚡ Kết Nối Máy CNC' để làm việc.")

    def _save_current_machine(self):
        """Lưu lại tên máy và địa chỉ IP do người dùng chỉnh sửa."""
        name = self.machine_name_var.get().strip() or "Máy CNC"
        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        try:
            port = int(self.port_var.get().strip() or 5555)
        except ValueError:
            port = 5555
        proto = self._get_protocol_key()

        m_id = getattr(self, "current_machine_id", None)
        curr = self.config_mgr.get_machine(m_id) if m_id else None
        if not curr:
            curr = {"id": f"cnc_{int(time.time() * 1000)}"}

        curr["name"] = name
        curr["host"] = ip
        curr["port"] = port
        curr["protocol"] = proto
        curr["remote_folder"] = self.cnc_dir_var.get().strip() or "/"

        saved_id = self.config_mgr.add_or_update_machine(curr)
        self.current_machine_id = saved_id
        self.config_mgr.set_active_machine(saved_id)
        self.lnc_client.host = ip

        self._refresh_machine_combobox()
        self._log(f"✓ Đã lưu thông tin cấu hình máy: '{name}' ({ip}).")
        messagebox.showinfo("Đã Lưu Thông Tin Máy CNC", f"Đã lưu thành công cấu hình:\n\n• Tên máy: {name}\n• Địa chỉ IP: {ip}\n• Cổng: {port}\n• Giao thức: {proto.upper()}")

    def _open_machine_manager_dialog(self):
        """Mở cửa sổ Cài đặt & Quản lý danh sách máy CNC bên trong."""
        dlg = tk.Toplevel(self.root)
        dlg.title("⚙️ Cài Đặt & Quản Lý Danh Sách Máy CNC")
        dlg.geometry("800x560")
        dlg.minsize(720, 500)
        dlg.transient(self.root)
        dlg.grab_set()

        # Cố gắng đặt icon & dark titlebar cho dialog
        dlg.configure(bg=T.BG)
        T.apply_dark_titlebar(dlg)
        if hasattr(self, "icon_path") and self.icon_path and self.icon_path.exists():
            try:
                dlg.iconbitmap(default=str(self.icon_path))
            except Exception:
                pass

        # Header Frame
        head_f = T.RoundedPanel(
            dlg, bg=T.SURFACE, outer_bg=T.BG, border=T.BORDER,
            radius=10, padx=14, pady=10, accent_top=T.RED
        )
        head_f.pack(fill="x", padx=10, pady=(8, 6))
        tk.Label(
            head_f.body,
            text="Cài Đặt & Quản Lý Danh Sách Máy CNC",
            font=("Segoe UI", 11, "bold"),
            bg=T.SURFACE,
            fg=T.TEXT
        ).pack(anchor="w")
        tk.Label(
            head_f.body,
            text="Thêm máy CNC mới, điều chỉnh địa chỉ IP, cổng kết nối và loại hệ điều khiển.\nDanh sách này được đồng bộ trực tiếp ra ô chọn ở màn hình chính.",
            font=T.FONT_UI,
            bg=T.SURFACE,
            fg=T.TEXT_MUTED
        ).pack(anchor="w", pady=(2, 0))

        # Bottom Frame (pack side="bottom" TRƯỚC Notebook để không bao giờ bị đẩy khuất!)
        bottom_f = tk.Frame(dlg, bg=T.BG, padx=12, pady=8)
        bottom_f.pack(fill="x", side="bottom")

        btn_close = T.RoundedButton(
            bottom_f, text="Hoàn Tất & Đóng", font=T.FONT_UI_BOLD, padx=16, pady=5, radius=7,
            command=dlg.destroy, **self._btn_kwargs("secondary")
        )
        btn_close.pack(side="right")

        # Tabs: Máy CNC | Độ Dày Ván (Keyword)
        nb = ttk.Notebook(dlg)
        nb.pack(fill="both", expand=True, padx=10, pady=2)

        tab_machines = tk.Frame(nb, bg=T.BG)
        tab_keywords = tk.Frame(nb, bg=T.BG)
        nb.add(tab_machines, text="  Máy CNC  ")
        nb.add(tab_keywords, text="  Độ Dày Ván (Keyword)  ")

        # Body Frame: Left (List) & Right (Form)
        body_f = tk.Frame(tab_machines, bg=T.BG, padx=6, pady=6)
        body_f.pack(fill="both", expand=True)

        dlg_panel_kw: dict[str, Any] = {
            "bg": T.SURFACE,
            "outer_bg": T.BG,
            "border": T.BORDER,
            "radius": 10,
            "title_fg": T.TEXT,
            "title_font": T.FONT_UI_BOLD,
            "accent_dot": True,
        }

        # --- CỘT TRÁI: DANH SÁCH MÁY CNC ---
        left_panel = T.RoundedPanel(body_f, text="Danh Sách Máy CNC", padx=10, pady=8, **dlg_panel_kw)
        left_panel.pack(side="left", fill="both", expand=False, padx=(0, 6))
        left_frame = left_panel.body

        tree_card = T.RoundedPanel(
            left_frame, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        tree_card.pack(side="top", fill="both", expand=True)

        tree_cols = ("name", "ip_port", "proto")
        tree = ttk.Treeview(tree_card.body, columns=tree_cols, show="headings", height=12, selectmode="browse")
        tree.heading("name", text="Tên Máy")
        tree.heading("ip_port", text="Địa Chỉ IP : Cổng")
        tree.heading("proto", text="Hệ ĐK")

        tree.column("name", width=125, anchor="w")
        tree.column("ip_port", width=135, anchor="center")
        tree.column("proto", width=75, anchor="center")

        sb = ttk.Scrollbar(tree_card.body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # Nút thao tác dưới danh sách
        btn_left_f = tk.Frame(left_frame, bg=T.SURFACE, pady=6)
        btn_left_f.pack(fill="x")

        # --- CỘT PHẢI: CHI TIẾT CẤU HÌNH ---
        right_panel = T.RoundedPanel(body_f, text="Chi Tiết Cấu Hình Máy", padx=14, pady=10, **dlg_panel_kw)
        right_panel.pack(side="right", fill="both", expand=True)
        right_frame = right_panel.body

        # Form variables
        var_m_id = tk.StringVar()
        var_name = tk.StringVar()
        var_ip = tk.StringVar()
        var_port = tk.StringVar()
        var_proto_disp = tk.StringVar()
        var_folder = tk.StringVar(value="/")
        var_user = tk.StringVar(value="1111")
        var_pwd = tk.StringVar(value="1111")

        grid_f = tk.Frame(right_frame, bg=T.SURFACE)
        grid_f.pack(fill="x", pady=2)

        entry_kw: dict[str, Any] = {
            "bg": T.SURFACE_2,
            "fg": T.TEXT,
            "insertbackground": T.RED_HOVER,
            "selectbackground": T.SELECT_BG,
            "selectforeground": T.SELECT_FG,
            "relief": "solid",
            "bd": 1,
            "highlightthickness": 1,
            "highlightbackground": T.BORDER,
            "highlightcolor": T.RED,
        }

        # 1. Tên máy
        tk.Label(grid_f, text="Tên máy CNC:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=0, column=0, sticky="w", pady=5)
        e_name = tk.Entry(grid_f, textvariable=var_name, font=T.FONT_UI_BOLD, **entry_kw)
        e_name.grid(row=0, column=1, columnspan=2, sticky="ew", pady=5, ipady=2)

        # 2. IP & Dò IP
        tk.Label(grid_f, text="Địa chỉ IP:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=1, column=0, sticky="w", pady=5)
        e_ip = tk.Entry(grid_f, textvariable=var_ip, font=T.FONT_MONO, **entry_kw)
        e_ip.grid(row=1, column=1, sticky="ew", pady=5, ipady=2)

        def _on_ip_found_from_scan(found_ip, found_type="", found_port=None):
            var_ip.set(found_ip)
            p_str = str(found_port).strip() if found_port is not None else ""
            if p_str == "445" or "Syntec" in found_type or "SMB" in found_type:
                var_proto_disp.set("Syntec / Shanlong (Port 445 SMB)")
                var_port.set("445")
                var_folder.set("GCode")
            elif p_str in ("2100", "21") or ("FTP" in found_type):
                var_proto_disp.set("FTP Service (Port 21 / 2100)")
                var_port.set(p_str if p_str in ("2100", "21") else "21")
                var_folder.set("/")
            else:
                var_proto_disp.set("LNC Controller (Khuyên dùng)")
                var_port.set(p_str or "5555")
                var_folder.set("/")

        btn_scan = T.RoundedButton(
            grid_f, text="Dò IP LAN", font=T.FONT_SM_BOLD, padx=10, pady=4, radius=6,
            command=lambda: self._scan_network_for_cnc(on_ip_selected=_on_ip_found_from_scan),
            **self._btn_kwargs("red_outline")
        )
        btn_scan.grid(row=1, column=2, padx=(6, 0), sticky="w")

        # 3. Cổng
        tk.Label(grid_f, text="Cổng kết nối:", font=T.FONT_UI, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=2, column=0, sticky="w", pady=5)
        e_port = tk.Entry(grid_f, textvariable=var_port, font=T.FONT_MONO, **entry_kw)
        e_port.grid(row=2, column=1, sticky="w", pady=5, ipady=2)

        # 4. Hệ điều khiển
        tk.Label(grid_f, text="Hệ điều khiển:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=3, column=0, sticky="w", pady=5)
        cb_proto = ttk.Combobox(
            grid_f,
            textvariable=var_proto_disp,
            values=list(self.proto_map.keys()),
            state="readonly",
            font=T.FONT_UI
        )
        cb_proto.grid(row=3, column=1, columnspan=2, sticky="ew", pady=5)

        def _on_dlg_proto_change(event=None):
            disp = var_proto_disp.get()
            k = self.proto_map.get(disp, "lnc")
            if k in ("lnc", "auto"):
                var_port.set("5555")
                var_folder.set("/")
            elif k == "ftp":
                var_port.set("21")
                var_folder.set("/")
            else:
                var_port.set("445")
                var_folder.set("GCode")

        cb_proto.bind("<<ComboboxSelected>>", _on_dlg_proto_change)

        # 5. Thư mục trên CNC
        tk.Label(grid_f, text="Thư mục trên CNC:", font=T.FONT_UI, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=4, column=0, sticky="w", pady=5)
        e_folder = tk.Entry(grid_f, textvariable=var_folder, font=T.FONT_MONO, **entry_kw)
        e_folder.grid(row=4, column=1, columnspan=2, sticky="ew", pady=5, ipady=2)

        # 6. Tài khoản / Mật khẩu (FTP/SMB)
        tk.Label(grid_f, text="Tài khoản / MK:", font=T.FONT_UI, bg=T.SURFACE, fg=T.TEXT_MUTED).grid(row=5, column=0, sticky="w", pady=5)
        creds_f = tk.Frame(grid_f, bg=T.SURFACE)
        creds_f.grid(row=5, column=1, columnspan=2, sticky="ew", pady=5)
        tk.Entry(creds_f, textvariable=var_user, width=12, font=T.FONT_MONO, **entry_kw).pack(side="left", ipady=2)
        tk.Label(creds_f, text=" / ", font=T.FONT_UI, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        tk.Entry(creds_f, textvariable=var_pwd, width=12, font=T.FONT_MONO, show="*", **entry_kw).pack(side="left", ipady=2)

        grid_f.columnconfigure(1, weight=1)

        lbl_status = tk.Label(
            right_frame, text="", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.GREEN_TEXT,
            justify="left", anchor="w", wraplength=390
        )
        lbl_status.pack(fill="x", pady=6)
        right_frame.bind(
            "<Configure>",
            lambda e: lbl_status.config(wraplength=max(240, e.width - 12))
        )

        # Action buttons for right frame
        act_f = tk.Frame(right_frame, bg=T.SURFACE)
        act_f.pack(fill="x", pady=(8, 0))

        def _populate_form(m):
            if not m:
                return
            var_m_id.set(m.get("id", ""))
            var_name.set(m.get("name", "Máy CNC"))
            var_ip.set(m.get("host", T.DEFAULT_CNC_HOST))
            var_port.set(str(m.get("port", 5555)))
            var_folder.set(m.get("remote_folder", "/"))
            var_user.set(m.get("username", "1111"))
            var_pwd.set(m.get("password", "1111"))
            proto_k = m.get("protocol", "lnc")
            for disp, k in self.proto_map.items():
                if k == proto_k:
                    var_proto_disp.set(disp)
                    break
            lbl_status.config(text="")

        def _refresh_tree(select_id=None):
            for item in tree.get_children():
                tree.delete(item)
            machines = self.config_mgr.get_machines()
            selected_item = None
            for m in machines:
                m_id = m.get("id")
                name = m.get("name", "Máy CNC")
                host = m.get("host", T.DEFAULT_CNC_HOST)
                port = m.get("port", 5555)
                proto = m.get("protocol", "lnc").upper()
                item_id = tree.insert("", "end", iid=m_id, values=(name, f"{host}:{port}", proto))
                if select_id and m_id == select_id:
                    selected_item = item_id
                elif not select_id and m_id == getattr(self, "current_machine_id", None):
                    selected_item = item_id

            if not selected_item and tree.get_children():
                selected_item = tree.get_children()[0]
            if selected_item:
                tree.selection_set(selected_item)
                tree.see(selected_item)
                chosen_m = self.config_mgr.get_machine(selected_item)
                _populate_form(chosen_m)

        def _on_tree_selected(event=None):
            sel = tree.selection()
            if sel:
                chosen_m = self.config_mgr.get_machine(sel[0])
                _populate_form(chosen_m)

        tree.bind("<<TreeviewSelect>>", _on_tree_selected)

        def _save_machine_from_dialog():
            m_id = var_m_id.get().strip()
            if not m_id:
                return
            name = var_name.get().strip() or "Máy CNC"
            ip = var_ip.get().strip() or T.DEFAULT_CNC_HOST
            try:
                port = int(var_port.get().strip() or 5555)
            except ValueError:
                port = 5555
            proto_disp = var_proto_disp.get()
            proto_k = self.proto_map.get(proto_disp, "lnc")

            curr = self.config_mgr.get_machine(m_id) or {"id": m_id}
            curr["name"] = name
            curr["host"] = ip
            curr["port"] = port
            curr["protocol"] = proto_k
            curr["remote_folder"] = var_folder.get().strip() or "/"
            curr["username"] = var_user.get()
            curr["password"] = var_pwd.get()

            self.config_mgr.add_or_update_machine(curr)
            _refresh_tree(select_id=m_id)

            # Cập nhật màn hình chính nếu trùng máy đang hoạt động
            if m_id == getattr(self, "current_machine_id", None):
                self._load_machine_details(curr)

            self._refresh_machine_combobox()
            lbl_status.config(text=f"✓ Đã lưu máy '{name}' ({ip})!", fg=T.GREEN_TEXT)
            self._log(f"✓ Cấu hình máy CNC '{name}' ({ip}) đã được lưu lại.")

        def _test_conn_dialog():
            ip = var_ip.get().strip()
            try:
                port = int(var_port.get().strip() or 5555)
            except ValueError:
                port = 5555
            lbl_status.config(text=f"⏳ Đang kiểm tra kết nối đến {ip}:{port}...", fg=T.AMBER_TEXT)
            dlg.update_idletasks()

            def _run_test():
                ok, level, msg = LNCClient.diagnose_endpoint(ip, port, timeout_ms=1000)

                def _update_ui():
                    color = T.GREEN_TEXT if ok else (T.AMBER_TEXT if level == "warn" else T.ERROR_TEXT)
                    lbl_status.config(text=msg, fg=color)

                self.ui_queue.put(_update_ui)

            threading.Thread(target=_run_test, daemon=True).start()

        def _add_machine_dialog():
            machines = self.config_mgr.get_machines()
            idx = len(machines) + 1
            new_id = f"cnc_{int(time.time() * 1000)}"
            new_name = f"Máy Cắt CNC {idx}"
            new_host = f"192.168.1.{145 + len(machines)}"

            new_m = {
                "id": new_id,
                "name": new_name,
                "protocol": "lnc",
                "host": new_host,
                "port": 5555,
                "username": "1111",
                "password": "1111",
                "remote_folder": "/",
                "is_active": True
            }
            self.config_mgr.add_or_update_machine(new_m)
            _refresh_tree(select_id=new_id)
            e_name.focus_set()
            e_name.select_range(0, tk.END)
            lbl_status.config(text=f"+ Đã thêm máy mới '{new_name}'. Hãy nhập IP rồi bấm Lưu!", fg=T.TEAL_TEXT)

        def _delete_machine_dialog():
            sel = tree.selection()
            if not sel:
                return
            m_id = sel[0]
            machines = self.config_mgr.get_machines()
            if len(machines) <= 1:
                messagebox.showwarning("Không Thể Xóa", "Hệ thống cần ít nhất một cấu hình máy CNC, không thể xóa máy cuối cùng!", parent=dlg)
                return
            curr = self.config_mgr.get_machine(m_id)
            name = curr.get("name", "Máy CNC") if curr else "máy này"
            if not messagebox.askyesno("Xác Nhận Xóa", f"Bạn có chắc muốn xóa cấu hình '{name}' khỏi danh sách?", parent=dlg):
                return

            if m_id == getattr(self, "current_machine_id", None):
                if self.is_connected:
                    self._disconnect_cnc()

            self.config_mgr.delete_machine(m_id)
            _refresh_tree()
            self._refresh_machine_combobox()
            lbl_status.config(text=f"🗑 Đã xóa máy '{name}'.", fg=T.TEXT_MUTED)

        def _activate_machine_dialog():
            sel = tree.selection()
            if not sel:
                return
            m_id = sel[0]
            # Tự lưu thay đổi đang gõ trong form để không mất IP nhập thủ công
            if var_m_id.get().strip() == m_id:
                _save_machine_from_dialog()
            curr = self.config_mgr.get_machine(m_id)
            if not curr:
                return
            if self.is_connected and curr.get("host") != self.ip_var.get().strip():
                self._disconnect_cnc()
            self.config_mgr.set_active_machine(m_id)
            self._load_machine_details(curr)
            self._refresh_machine_combobox()
            name = curr.get("name", "Máy CNC")
            lbl_status.config(text=f"⭐ Đã kích hoạt máy '{name}' ({curr.get('host')}) làm việc trên màn hình chính!", fg=T.TEAL_TEXT)

        # Nút bấm bên trái
        btn_add = T.RoundedButton(
            btn_left_f, text="+ Thêm Mới", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=_add_machine_dialog, **self._btn_kwargs("green")
        )
        btn_add.pack(side="left", padx=2)

        btn_del = T.RoundedButton(
            btn_left_f, text="Xóa", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=_delete_machine_dialog, **self._btn_kwargs("red_outline")
        )
        btn_del.pack(side="left", padx=2)

        btn_use = T.RoundedButton(
            btn_left_f, text="Dùng Máy Này", font=T.FONT_SM_BOLD, padx=9, pady=4, radius=6,
            command=_activate_machine_dialog, **self._btn_kwargs("secondary")
        )
        btn_use.pack(side="left", padx=2)

        # Nút bấm bên phải
        btn_save = T.RoundedButton(
            act_f, text="Lưu Thay Đổi", font=T.FONT_UI_BOLD, padx=14, pady=5, radius=7,
            command=_save_machine_from_dialog, **self._btn_kwargs("primary_red")
        )
        btn_save.pack(side="left", padx=(0, 6))

        btn_test = T.RoundedButton(
            act_f, text="Thử Kết Nối (Ping)", font=T.FONT_UI, padx=12, pady=5, radius=7,
            command=_test_conn_dialog, **self._btn_kwargs("secondary")
        )
        btn_test.pack(side="left")

        # --- TAB 2: DANH SÁCH KEYWORD NHẬN BIẾT ĐỘ DÀY VÁN ---
        kw_wrap = T.RoundedPanel(
            tab_keywords, text="Quy Tắc Nhận Biết Độ Dày Theo Từ Khóa Tên File",
            padx=14, pady=10, **dlg_panel_kw
        )
        kw_wrap.pack(fill="both", expand=True, padx=6, pady=6)
        kw_body = kw_wrap.body

        tk.Label(
            kw_body,
            text=(
                "Khi tên file G-code (.nc / .tap / .gcode) chứa từ khóa dưới đây (không phân biệt hoa/thường hoặc dấu tiếng Việt),\n"
                "phần mềm sẽ tự áp độ dày ván tương ứng để mô phỏng, kiểm tra cảnh báo dao cao hơn ván / đâm mặt bàn.\n"
                "Ưu tiên: Nhập tay ở khung Preview  →  Keyword tùy chỉnh (dài nhất trước)  →  Comment G-code  →  Số 'XXmm' trong tên file."
            ),
            font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED, justify="left", anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # Pack status, mặc định khi không khớp keyword & form cố định ở đáy TRƯỚC bảng Treeview!
        lbl_kw_status = tk.Label(kw_body, text="", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.GREEN_TEXT, anchor="w")
        lbl_kw_status.pack(side="bottom", fill="x", pady=(2, 0))

        def_row = tk.Frame(kw_body, bg=T.SURFACE, pady=4)
        def_row.pack(side="bottom", fill="x")

        cur_def = self.config_mgr.get_default_thickness()
        var_def_thk = tk.StringVar(value=f"{cur_def:g}" if cur_def is not None else "")
        tk.Label(
            def_row, text="Nếu không có keyword thì để:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED
        ).pack(side="left")
        e_def_thk = tk.Entry(def_row, textvariable=var_def_thk, width=8, font=T.FONT_MONO, **entry_kw)
        e_def_thk.pack(side="left", padx=(6, 4), ipady=2)
        tk.Label(
            def_row, text="mm  (để trống = tự dò XXmm / ước tính Z)", font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_DIM
        ).pack(side="left", padx=(0, 8))

        def _save_default_thk():
            raw = var_def_thk.get().strip().replace(",", ".")
            if not raw:
                self.config_mgr.set_default_thickness(None)
                GCodeParser.set_default_thickness(None)
                msg = "✓ Đã đặt mặc định: Tự dò XXmm / ước tính Z khi không khớp keyword!"
            else:
                try:
                    val = float(raw)
                except ValueError:
                    lbl_kw_status.config(text="✖ Độ dày mặc định phải là số (hoặc để trống)!", fg=T.ERROR_TEXT)
                    e_def_thk.focus_set()
                    return
                if not (0.5 <= val <= 100.0):
                    lbl_kw_status.config(text="✖ Độ dày mặc định hợp lệ từ 0.5 đến 100 mm!", fg=T.ERROR_TEXT)
                    return
                self.config_mgr.set_default_thickness(val)
                GCodeParser.set_default_thickness(val)
                var_def_thk.set(f"{val:g}")
                msg = f"✓ Đã lưu độ dày mặc định khi không khớp keyword: {val:g} mm!"
            self._pc_hazard_cache.clear()
            self._cnc_hazard_cache.clear()
            self._refresh_pc_files()
            if self._active_preview_source and self._active_preview_ref:
                self._reload_active_preview()
            lbl_kw_status.config(text=msg, fg=T.GREEN_TEXT)

        T.RoundedButton(
            def_row, text="Lưu Mặc Định", font=T.FONT_SM_BOLD, padx=10, pady=3, radius=6,
            command=_save_default_thk, **self._btn_kwargs("secondary")
        ).pack(side="left")
        e_def_thk.bind("<Return>", lambda e: _save_default_thk())

        kw_form = tk.Frame(kw_body, bg=T.SURFACE, pady=6)
        kw_form.pack(side="bottom", fill="x")

        kw_tree_card = T.RoundedPanel(
            kw_body, bg=T.SURFACE_2, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        kw_tree_card.pack(side="top", fill="both", expand=True)

        kw_tree = ttk.Treeview(kw_tree_card.body, columns=("keyword", "thickness"), show="headings", height=6, selectmode="browse")
        kw_tree.heading("keyword", text="Từ khóa trong tên file (Keyword)")
        kw_tree.heading("thickness", text="Độ dày ván (mm)")
        kw_tree.column("keyword", width=360, anchor="w")
        kw_tree.column("thickness", width=140, anchor="center")
        kw_sb = ttk.Scrollbar(kw_tree_card.body, orient="vertical", command=kw_tree.yview)
        kw_tree.configure(yscrollcommand=kw_sb.set)
        kw_tree.pack(side="left", fill="both", expand=True)
        kw_sb.pack(side="right", fill="y")

        # Biểu mẫu thêm / sửa / xóa keyword
        kw_rules = list(self.config_mgr.get_thickness_keywords())
        var_kw = tk.StringVar()
        var_kw_thk = tk.StringVar(value="17.5")

        tk.Label(kw_form, text="Từ khóa:", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        e_kw = tk.Entry(kw_form, textvariable=var_kw, width=26, font=T.FONT_MONO, **entry_kw)
        e_kw.pack(side="left", padx=(6, 12), ipady=2)

        tk.Label(kw_form, text="Độ dày (mm):", font=T.FONT_UI_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        e_kw_thk = tk.Entry(kw_form, textvariable=var_kw_thk, width=8, font=T.FONT_MONO, **entry_kw)
        e_kw_thk.pack(side="left", padx=(6, 12), ipady=2)

        def _refresh_kw_tree(select_kw=None):
            for it in kw_tree.get_children():
                kw_tree.delete(it)
            for idx, r in enumerate(kw_rules):
                iid = f"kw_{idx}"
                kw_tree.insert("", "end", iid=iid, values=(r["keyword"], f"{r['thickness']:g}"))
                if select_kw and r["keyword"].lower() == select_kw.lower():
                    kw_tree.selection_set(iid)
                    kw_tree.see(iid)

        def _on_kw_select(event=None):
            sel = kw_tree.selection()
            if not sel:
                return
            vals = kw_tree.item(sel[0], "values")
            if vals:
                var_kw.set(vals[0])
                var_kw_thk.set(vals[1])

        kw_tree.bind("<<TreeviewSelect>>", _on_kw_select)

        def _apply_and_save_keywords(rules_to_save, ok_msg):
            saved = self.config_mgr.set_thickness_keywords(rules_to_save)
            kw_rules[:] = saved
            GCodeParser.set_thickness_keywords(saved)
            self._pc_hazard_cache.clear()
            self._cnc_hazard_cache.clear()
            _refresh_kw_tree(select_kw=var_kw.get().strip())
            # Quét lại bảng PC & làm mới bản xem trước đang mở để áp dụng độ dày mới ngay!
            self._refresh_pc_files()
            if self._active_preview_source and self._active_preview_ref:
                self._reload_active_preview()
            lbl_kw_status.config(text=ok_msg, fg=T.GREEN_TEXT)

        def _add_or_update_kw():
            kw_txt = var_kw.get().strip()
            if not kw_txt:
                lbl_kw_status.config(text="✖ Chưa nhập từ khóa!", fg=T.ERROR_TEXT)
                e_kw.focus_set()
                return
            try:
                thk_val = float(var_kw_thk.get().strip().replace(",", "."))
            except ValueError:
                lbl_kw_status.config(text="✖ Độ dày phải là số (VD: 5, 7, 12, 17.5, 18)!", fg=T.ERROR_TEXT)
                e_kw_thk.focus_set()
                return
            if not (0.5 <= thk_val <= 100.0):
                lbl_kw_status.config(text="✖ Độ dày hợp lệ từ 0.5 đến 100 mm!", fg=T.ERROR_TEXT)
                return

            updated = False
            for r in kw_rules:
                if r["keyword"].lower() == kw_txt.lower():
                    r["keyword"] = kw_txt
                    r["thickness"] = thk_val
                    updated = True
                    break
            if not updated:
                kw_rules.append({"keyword": kw_txt, "thickness": thk_val})
            msg = f"✓ Đã {'cập nhật' if updated else 'thêm & lưu'} quy tắc: '{kw_txt}' → {thk_val:g} mm!"
            _apply_and_save_keywords(kw_rules, msg)

        def _delete_kw():
            sel = kw_tree.selection()
            if not sel:
                lbl_kw_status.config(text="⚠ Chọn 1 dòng từ khóa để xóa.", fg=T.AMBER_TEXT)
                return
            vals = kw_tree.item(sel[0], "values")
            if not vals:
                return
            target = str(vals[0]).lower()
            kw_rules[:] = [r for r in kw_rules if r["keyword"].lower() != target]
            var_kw.set("")
            _apply_and_save_keywords(kw_rules, f"✓ Đã xóa từ khóa '{vals[0]}' và lưu cấu hình!")

        T.RoundedButton(
            kw_form, text="+ Thêm / Lưu", font=T.FONT_UI_BOLD, padx=12, pady=4, radius=6,
            command=_add_or_update_kw, **self._btn_kwargs("primary_red")
        ).pack(side="left", padx=(0, 6))
        T.RoundedButton(
            kw_form, text="Xóa", font=T.FONT_UI_BOLD, padx=10, pady=4, radius=6,
            command=_delete_kw, **self._btn_kwargs("red_outline")
        ).pack(side="left")

        e_kw.bind("<Return>", lambda e: _add_or_update_kw())
        e_kw_thk.bind("<Return>", lambda e: _add_or_update_kw())
        _refresh_kw_tree()

        # Khởi động nạp dữ liệu vào tree máy CNC
        _refresh_tree(select_id=getattr(self, "current_machine_id", None))

    def _scan_network_for_cnc(self, on_ip_selected=None):
        """Cửa sổ Dò Tìm IP Máy CNC và Chẩn Đoán Mạng LAN."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Dò Tìm Máy CNC Trong Mạng LAN & Chẩn Đoán Mạng")
        dlg.geometry("660x430")
        dlg.minsize(580, 360)
        dlg.configure(bg=T.BG)
        T.apply_dark_titlebar(dlg)
        dlg.transient(self.root)
        dlg.grab_set()

        local_ips = LNCClient.get_local_ips()
        top_card = T.RoundedPanel(
            dlg, bg=T.SURFACE, outer_bg=T.BG, border=T.BORDER, radius=10, padx=12, pady=8, accent_top=T.RED
        )
        top_card.pack(fill="x", padx=10, pady=8)
        top_box = top_card.body

        tk.Label(
            top_box,
            text="Dò quét thiết bị CNC kết nối mạng LAN (LNC, Syntec, FTP):",
            font=T.FONT_TITLE,
            bg=T.SURFACE,
            fg=T.TEXT
        ).pack(anchor="w")

        tk.Label(
            top_box,
            text=f"• IP Máy tính hiện tại: {', '.join(local_ips) if local_ips else 'Chưa kết nối mạng'}",
            font=T.FONT_MONO,
            bg=T.SURFACE,
            fg=T.TEXT_MUTED
        ).pack(anchor="w")

        status_lbl = tk.Label(
            top_box,
            text="⏳ Đang quét mạng LAN tìm máy CNC, vui lòng chờ trong giây lát...",
            font=("Segoe UI", 9, "italic"),
            bg=T.SURFACE,
            fg=T.AMBER_TEXT
        )
        status_lbl.pack(anchor="w", pady=(2, 0))

        # Bảng danh sách thiết bị tìm thấy
        tree_card = T.RoundedPanel(
            dlg, bg=T.SURFACE_2, outer_bg=T.BG, border=T.BORDER, radius=10, padx=6, pady=6
        )
        tree_card.pack(fill="both", expand=True, padx=10)
        tree_frame = tree_card.body

        cols = ("ip", "type", "mac", "port")
        scan_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", height=8, selectmode="browse")
        scan_tree.heading("ip", text="Địa Chỉ IP Máy CNC")
        scan_tree.heading("type", text="Hệ Điều Khiển Nhận Diện")
        scan_tree.heading("mac", text="Địa Chỉ MAC (Card Mạng)")
        scan_tree.heading("port", text="Cổng Mở")

        scan_tree.column("ip", width=140, anchor="center")
        scan_tree.column("type", width=220, anchor="w")
        scan_tree.column("mac", width=150, anchor="center")
        scan_tree.column("port", width=80, anchor="center")

        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=scan_tree.yview)
        scan_tree.configure(yscrollcommand=sb.set)
        scan_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        btn_frame = tk.Frame(dlg, bg=T.BG, padx=10, pady=10)
        btn_frame.pack(fill="x")

        def _select_and_connect():
            sel = scan_tree.selection()
            if not sel:
                messagebox.showwarning("Chưa chọn", "Vui lòng chọn một máy CNC trong danh sách để kết nối!", parent=dlg)
                return
            item = scan_tree.item(sel[0])
            vals = item["values"]
            chosen_ip = str(vals[0]).strip()
            chosen_type = str(vals[1]).strip()
            chosen_port = str(vals[3]).strip() if len(vals) > 3 else ""

            if on_ip_selected:
                try:
                    on_ip_selected(chosen_ip, chosen_type, chosen_port)
                except TypeError:
                    on_ip_selected(chosen_ip, chosen_type)
                dlg.destroy()
                return

            self.ip_var.set(chosen_ip)
            self.lnc_client.host = chosen_ip
            if chosen_port == "445" or "Syntec" in chosen_type or "SMB" in chosen_type:
                self.proto_display_var.set("Syntec / Shanlong (Port 445 SMB)")
                self.port_var.set("445")
                self.cnc_dir_var.set("GCode")
            elif chosen_port in ("2100", "21") or ("FTP" in chosen_type):
                self.proto_display_var.set("FTP Service (Port 21 / 2100)")
                self.port_var.set(chosen_port if chosen_port in ("2100", "21") else "21")
                self.cnc_dir_var.set("/")
            else:
                self.proto_display_var.set("LNC Controller (Khuyên dùng)")
                self.port_var.set(chosen_port or "5555")
                self.cnc_dir_var.set("/")

            dlg.destroy()
            self._save_current_machine()
            self._check_connection()

        btn_apply = T.RoundedButton(
            btn_frame, text="Chọn Máy Này & Kết Nối Ngay", font=T.FONT_UI_BOLD, padx=14, pady=5, radius=7,
            command=_select_and_connect, **self._btn_kwargs("primary_red")
        )
        btn_apply.pack(side="left", padx=4)

        btn_rescan = T.RoundedButton(
            btn_frame, text="Quét Lại", font=T.FONT_UI, padx=12, pady=5, radius=7,
            command=lambda: threading.Thread(target=_do_scan, daemon=True).start(),
            **self._btn_kwargs("secondary")
        )
        btn_rescan.pack(side="left", padx=4)

        btn_close = T.RoundedButton(
            btn_frame, text="Đóng", font=T.FONT_UI, padx=12, pady=5, radius=7,
            command=dlg.destroy, **self._btn_kwargs("ghost")
        )
        btn_close.pack(side="right", padx=4)

        def _do_scan():
            def _prep_ui():
                status_lbl.config(text="⏳ Đang dò quét mạng LAN, vui lòng đợi...", fg=T.AMBER_TEXT)
                for it in scan_tree.get_children():
                    scan_tree.delete(it)

            self._schedule_ui(_prep_ui)
            devices = LNCClient.scan_network_cnc(timeout_sec=3.0)

            def _show_results():
                if devices:
                    status_lbl.config(text=f"✔ Đã tìm thấy {len(devices)} thiết bị có cổng mở trong mạng LAN!", fg=T.GREEN_TEXT)
                    for d in devices:
                        scan_tree.insert("", "end", values=(d["ip"], d["type"], d["mac"], d["port"]))
                    first = scan_tree.get_children()[0]
                    scan_tree.selection_set(first)
                else:
                    status_lbl.config(
                        text=f"❌ Không tìm thấy máy CNC. Hãy kiểm tra cáp mạng LAN hoặc lệch dải mạng (IP PC: {', '.join(local_ips)}).",
                        fg=T.ERROR_TEXT
                    )

            self._schedule_ui(_show_results)

        threading.Thread(target=_do_scan, daemon=True).start()

    def _save_machine_from_ui(self):
        """Đồng bộ nhanh các trường UI vào máy hiện tại trước khi kết nối."""
        m_id = getattr(self, "current_machine_id", None)
        curr = self.config_mgr.get_machine(m_id) if m_id else None
        if not curr:
            curr = {}
            curr["id"] = f"cnc_{int(time.time() * 1000)}"

        name = self.machine_name_var.get().strip() or curr.get("name", "Máy CNC")
        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        try:
            port = int(self.port_var.get().strip() or 5555)
        except ValueError:
            port = 5555

        curr["name"] = name
        curr["host"] = ip
        curr["port"] = port
        curr["protocol"] = self._get_protocol_key()
        curr["remote_folder"] = self.cnc_dir_var.get().strip() or "/"

        saved_id = self.config_mgr.add_or_update_machine(curr)
        self.current_machine_id = saved_id
        self.config_mgr.set_active_machine(saved_id)
        self.lnc_client.host = ip
        return curr

    def _on_proto_change(self, event=None):
        proto = self._get_protocol_key()
        if proto in ("lnc", "auto"):
            self.port_var.set("5555")
            self.cnc_dir_var.set("/")
        elif proto == "ftp":
            self.port_var.set("2100")
            self.cnc_dir_var.set("/")
        else:
            self.port_var.set("445")
            self.cnc_dir_var.set("GCode")

        # Chống báo 'Đã kết nối' giả khi người dùng đổi Hệ ĐK sang giao thức khác
        if self.is_connected and self._connected_proto and proto != self._connected_proto:
            self.is_connected = False
            self._connected_proto = None
            self.status_badge.config(text="● Chưa kết nối (đã đổi hệ ĐK)", fg=T.AMBER_TEXT)
            self.btn_disconnect.config(state="disabled")
            self.btn_ping.config(state="normal", text="⚡ Kết Nối")
            self.btn_upload_cnc.config(state="disabled")
            self.btn_download_pc.config(state="disabled")
            for item in self.cnc_tree.get_children():
                self.cnc_tree.delete(item)
            self.cnc_count_lbl.config(text="0 mục (Cần kết nối lại)")
            self._log(f"Đã đổi hệ điều khiển sang '{self.proto_display_var.get()}'. Vui lòng nhấn 'Kết Nối' lại.")
        self._refresh_pc_files()

    def _check_connection(self):
        machine = self._save_machine_from_ui()
        ip = machine.get("host", "").strip() or T.DEFAULT_CNC_HOST
        name = machine.get("name", "Máy CNC")
        proto = machine.get("protocol", "lnc")

        self.btn_ping.config(state="disabled")
        self.status_badge.config(text=f"⏳ Đang kết nối: {name} ({ip})...", fg=T.AMBER_TEXT)
        self.root.update_idletasks()

        def test_worker():
            nonlocal proto
            # Chế độ tự động nhận diện hệ điều khiển CNC (LNC / Syntec / FTP)
            if proto == "auto":
                detected = "lnc"
                detected_port = 5555
                for p, pkey in [(5555, "lnc"), (21, "ftp"), (2100, "ftp"), (445, "smb")]:
                    try:
                        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        s.settimeout(0.8)
                        if s.connect_ex((ip, p)) == 0:
                            detected = pkey
                            detected_port = p
                            s.close()
                            break
                        s.close()
                    except Exception:
                        pass
                proto = detected
                if detected == "ftp":
                    machine["port"] = detected_port
                    self._schedule_ui(lambda pt=str(detected_port): self.port_var.set(pt))

            success = False
            msg = ""

            if proto == "lnc":
                client = LNCClient(host=ip, timeout=3.0)
                success, msg = client.test_connection()

                # THÔNG MINH: Nếu LNC 5555 thất bại nhưng phát hiện máy CNC đang mở cổng FTP (21 / 2100):
                if not success and ("đang mở cổng 21" in msg or "đang mở cổng 2100" in msg or "Chuẩn FTP" in msg or "LNC FTP" in msg):
                    fallback_ports = [2100, 21] if "2100" in msg else [21, 2100]
                    for fp in fallback_ports:
                        ftp_test = FTPClient(
                            host=ip,
                            port=fp,
                            username=machine.get("username", "1111"),
                            password=machine.get("password", "1111"),
                            timeout=3
                        )
                        ftp_ok, ftp_msg = ftp_test.test_connection(machine.get("remote_folder", "/"))
                        if ftp_ok:
                            proto = "ftp"
                            success = True
                            msg = f"Đã tự động nhận diện và kết nối thành công máy CNC qua chuẩn FTP (Port {fp})!\n{ftp_msg}"
                            self._schedule_ui(lambda p=str(fp): (
                                self.proto_display_var.set("FTP Service (Port 21 / 2100)"),
                                self.port_var.set(p)
                            ))
                            machine["protocol"] = "ftp"
                            machine["port"] = fp
                            self.config_mgr.add_or_update_machine(machine)
                            break

            elif proto == "ftp":
                try:
                    cur_port = int(machine.get("port", 21))
                except Exception:
                    cur_port = 21

                # Tự động thử cả cổng 21 và 2100 nếu cổng ban đầu bị từ chối
                ports_to_try = [cur_port]
                if cur_port == 2100 and 21 not in ports_to_try:
                    ports_to_try.append(21)
                elif cur_port == 21 and 2100 not in ports_to_try:
                    ports_to_try.append(2100)

                for p in ports_to_try:
                    client = FTPClient(
                        host=ip,
                        port=p,
                        username=machine.get("username", "1111"),
                        password=machine.get("password", "1111"),
                        timeout=3
                    )
                    success, msg = client.test_connection(machine.get("remote_folder", "/"))
                    if success:
                        if p != cur_port:
                            self._schedule_ui(lambda pt=str(p): self.port_var.set(pt))
                            machine["port"] = p
                            self.config_mgr.add_or_update_machine(machine)
                        break
            else:
                client = SMBClient(
                    host=ip,
                    share_name=machine.get("share_name", "CNC_Share"),
                    remote_folder=machine.get("remote_folder", ""),
                    username=machine.get("username", ""),
                    password=machine.get("password", ""),
                    timeout=3
                )
                success, msg = client.test_connection()

            def update_ui():
                if success:
                    self.is_connected = True
                    self._connected_proto = proto
                    self.status_badge.config(text=f"● Đã kết nối: {name} ({ip})", fg=T.GREEN_TEXT)
                    self.btn_ping.config(state="disabled")
                    self.btn_disconnect.config(state="normal")
                    self.btn_upload_cnc.config(state="normal")
                    self.btn_download_pc.config(state="normal")
                    if hasattr(self, "cnc_frame"):
                        self.cnc_frame.config(text=f"  Máy CNC: {name} ({ip})  ")
                    self._log(f"Kết nối '{name}' ({ip}) THÀNH CÔNG:\n{msg}")
                    # Tự động nạp danh sách file trên CNC
                    self._refresh_cnc_files()
                else:
                    self.is_connected = False
                    self._connected_proto = None
                    self.status_badge.config(text=f"● Mất kết nối: {name} ({ip})", fg=T.ERROR_TEXT)
                    self.btn_ping.config(state="normal")
                    self.btn_disconnect.config(state="disabled")
                    self.btn_upload_cnc.config(state="disabled")
                    self.btn_download_pc.config(state="disabled")
                    self._log(f"Kết nối '{name}' ({ip}) THẤT BẠI:\n{msg}")

                    # Hiển thị cảnh báo lệch dải mạng hoặc hướng dẫn nếu có (trừ lần khởi động ban đầu)
                    if not getattr(self, "_is_startup", False) and "LỆCH DẢI MẠNG" in msg:
                        messagebox.showwarning("Cảnh Báo Lệch Dải Mạng", msg)
                    self._is_startup = False

            self._schedule_ui(update_ui)

        threading.Thread(target=test_worker, daemon=True).start()

    def _disconnect_cnc(self):
        """Ngắt kết nối với máy CNC và làm sạch bảng CNC."""
        name = self.machine_name_var.get().strip() or "Máy CNC"
        ip = self.ip_var.get().strip() or T.DEFAULT_CNC_HOST
        self.is_connected = False
        self._connected_proto = None
        self.status_badge.config(text=f"● Đã ngắt kết nối: {name}", fg=T.ERROR_TEXT)
        self.btn_disconnect.config(state="disabled")
        self.btn_ping.config(state="normal", text="⚡ Kết Nối")
        self.btn_upload_cnc.config(state="disabled")
        self.btn_download_pc.config(state="disabled")

        # Xóa danh sách file CNC trên giao diện để thể hiện trạng thái đã ngắt kết nối
        for item in self.cnc_tree.get_children():
            self.cnc_tree.delete(item)
        self.cnc_count_lbl.config(text="0 mục (Đã ngắt kết nối)")

        self.prog_label.config(text=f"Đã ngắt kết nối với {name}.", fg=T.TEXT_MUTED)
        self.progress_bar["value"] = 0
        self._log(f"Đã ngắt kết nối với {name} ({ip}).")

    # --------------------------------------------------------------------------
    # CALLBACKS ENGINE
    # --------------------------------------------------------------------------
    def _on_start(self, item_name, is_folder, machine_name):
        def _ui():
            kind = "thư mục" if is_folder else "tệp"
            curr_name = self.machine_name_var.get().strip() or machine_name
            self.prog_label.config(text=f"Đang nạp {kind}: {item_name} sang {curr_name}...", fg=T.TEAL_TEXT)
            self.progress_bar["value"] = 0
            self._log(f"Đang nạp {kind}: {item_name} -> {curr_name}")
        self._schedule_ui(_ui)

    def _on_progress(self, percent, detail_text):
        def _ui():
            self.progress_bar["value"] = percent
            self.prog_label.config(text=detail_text)
        self._schedule_ui(_ui)

    def _on_complete(self, success, message, item_name, is_folder):
        def _ui():
            if not hasattr(self, "_upload_results"):
                self._upload_results = []
            self._upload_results.append((success, message, item_name, is_folder))

            if success:
                self.progress_bar["value"] = 100
                self.prog_label.config(text=f"✔ Hoàn thành nạp: {item_name}", fg=T.GREEN_TEXT)
                self._log(f"✔ THÀNH CÔNG: {item_name} - {message}")
                self.root.bell()
            else:
                self.prog_label.config(text=f"✖ Thất bại: {item_name}", fg=T.ERROR_TEXT)
                self._log(f"✖ LỖI: {item_name} - {message}")

            if self.engine.queue.empty():
                self.btn_upload_cnc.config(state="normal")
                results = list(self._upload_results)
                self._upload_results.clear()

                # Tự động làm mới cả 2 bảng để đồng bộ dữ liệu mới nhất
                self._refresh_cnc_files()
                self._refresh_pc_files()

                ok_items = [r for r in results if r[0]]
                fail_items = [r for r in results if not r[0]]
                if not fail_items and ok_items:
                    summary = "\n".join(f"• {r[2]}: {r[1]}" for r in ok_items[:5])
                    if len(ok_items) > 5:
                        summary += f"\n... và {len(ok_items) - 5} mục khác."
                    messagebox.showinfo(
                        "Nạp CNC Thành Công",
                        f"Đã nạp toàn bộ tệp/thư mục sang Máy CNC ({self.ip_var.get()}) thành công!\n\n{summary}"
                    )
                elif fail_items:
                    err_lines = "\n".join(f"• {r[2]}: {r[1]}" for r in fail_items[:5])
                    if len(fail_items) > 5:
                        err_lines += f"\n... và {len(fail_items) - 5} lỗi khác."
                    title = "Nạp CNC Có Lỗi" if ok_items else "Nạp CNC Thất Bại"
                    messagebox.showerror(
                        title,
                        f"Không thể nạp đầy đủ sang Máy CNC ({self.ip_var.get()}):\n"
                        f"Thành công: {len(ok_items)} | Thất bại: {len(fail_items)}\n\n{err_lines}"
                    )
        self._schedule_ui(_ui)
