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
import socket
import threading
import webbrowser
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
from .gcode_viewer import GCodePreviewFrame


class CNCApp:
    def __init__(self, root):
        self.root = root
        self.root.title("CNC LAN Transfer v1.02 - Quản Lý, Truyền Tệp & Xem Trước Đường Dao CNC")
        self.root.geometry("1300x760")
        self.root.minsize(980, 600)

        # Trạng thái kết nối & xem trước
        self.is_connected = False
        self.preview_visible = True
        self._is_startup = True
        self._upload_results = []

        # Quản lý danh sách máy CNC
        self.machine_display_to_id = {}
        self.current_machine_id = None
        self.selected_machine_display_var = tk.StringVar()
        self.machine_name_var = tk.StringVar(value="Máy Cắt CNC 1")
        self.ip_var = tk.StringVar(value="192.168.1.145")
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
        self.engine = TransferEngine(self.config_mgr)
        self.lnc_client = LNCClient(host="192.168.1.145")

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
        ip = self.ip_var.get().strip() or "192.168.1.145"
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
        style.theme_use("clam")
        style.configure("Treeview", font=("Segoe UI", 9), rowheight=24)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), background="#e9ecef")
        style.map("Treeview", background=[("selected", "#007acc")], foreground=[("selected", "white")])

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

    def _build_ui(self):
        # ======================================================================
        # 1. THANH TRẠNG THÁI & KẾT NỐI (TOP BAR)
        # ======================================================================
        top_frame = tk.LabelFrame(
            self.root,
            text=" 1. Kết Nối & Quản Lý Máy CNC Qua Mạng LAN ",
            font=("Segoe UI", 10, "bold"),
            padx=10,
            pady=6
        )
        top_frame.pack(fill="x", padx=10, pady=(6, 4))

        # --- HÀNG 1: QUẢN LÝ DANH SÁCH MÁY CNC (TỐI GIẢN: CHỌN THEO TÊN & CÀI ĐẶT BÊN TRONG) ---
        row1 = tk.Frame(top_frame)
        row1.pack(fill="x", pady=(0, 4))

        tk.Label(row1, text="🖥 Chọn Máy CNC:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.machine_cb = ttk.Combobox(
            row1,
            textvariable=self.selected_machine_display_var,
            width=22,
            state="readonly",
            font=("Segoe UI", 9, "bold")
        )
        self.machine_cb.pack(side="left", padx=(4, 8))
        self.machine_cb.bind("<<ComboboxSelected>>", self._on_machine_selected)

        # Nút Cài Đặt Danh Sách Bên Trong
        self.btn_manage_machines = tk.Button(
            row1,
            text="⚙️ Cài Đặt Danh Sách",
            font=("Segoe UI", 9, "bold"),
            bg="#f0f4f8",
            fg="#0b5ed7",
            activebackground="#e2e6ea",
            padx=10,
            pady=2,
            relief="groove",
            cursor="hand2",
            command=self._open_machine_manager_dialog
        )
        self.btn_manage_machines.pack(side="left", padx=(0, 12))

        # --- HÀNG 2: KẾT NỐI, GIAO THỨC, TRẠNG THÁI VÀ XEM TRƯỚC ---
        row2 = tk.Frame(top_frame)
        row2.pack(fill="x", pady=(2, 0))

        tk.Label(row2, text="Hệ điều khiển:", font=("Segoe UI", 9)).pack(side="left")
        self.proto_cb = ttk.Combobox(
            row2,
            textvariable=self.proto_display_var,
            values=list(self.proto_map.keys()),
            width=24,
            state="readonly",
            font=("Segoe UI", 9)
        )
        self.proto_cb.pack(side="left", padx=(3, 10))
        self.proto_cb.bind("<<ComboboxSelected>>", self._on_proto_change)

        self.btn_ping = tk.Button(
            row2,
            text="⚡ Kết Nối Máy CNC",
            bg="#28a745",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=2,
            relief="raised",
            cursor="hand2",
            command=self._check_connection
        )
        self.btn_ping.pack(side="left", padx=4)

        self.btn_disconnect = tk.Button(
            row2,
            text="⏹ Ngắt Kết Nối",
            bg="#dc3545",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=2,
            relief="raised",
            cursor="hand2",
            state="disabled",
            command=self._disconnect_cnc
        )
        self.btn_disconnect.pack(side="left", padx=4)

        self.status_badge = tk.Label(
            row2,
            text="⚪ Đang kết nối...",
            font=("Segoe UI", 9, "bold"),
            fg="#666666"
        )
        self.status_badge.pack(side="left", padx=10)

        self.btn_toggle_preview = tk.Button(
            row2,
            text="👁 Ẩn Xem Trước Dao",
            font=("Segoe UI", 9, "bold"),
            bg="#6c757d",
            fg="white",
            padx=8,
            pady=2,
            relief="raised",
            cursor="hand2",
            command=self._toggle_preview
        )
        self.btn_toggle_preview.pack(side="right", padx=6)

        # ======================================================================
        # 2. KHU VỰC CHÍNH: BẢNG KÉP (MÁY TÍNH - NÚT CHUYỂN - MÁY CNC)
        # ======================================================================
        main_panes = tk.Frame(self.root)
        main_panes.pack(fill="both", expand=True, padx=10, pady=4)

        # -------------------------------------------------------------
        # 2.1 BẢNG TRÁI: MÁY TÍNH (PC)
        # -------------------------------------------------------------
        pc_frame = tk.LabelFrame(
            main_panes,
            text=" 📁 Thư Mục Trên Máy Tính (PC) ",
            font=("Segoe UI", 10, "bold"),
            padx=8,
            pady=6
        )
        pc_frame.pack(side="left", fill="both", expand=True)

        # Thanh đường dẫn PC
        pc_path_row = tk.Frame(pc_frame)
        pc_path_row.pack(fill="x", pady=(0, 4))

        self.pc_path_var = tk.StringVar(value=str(self.current_pc_dir))
        self.pc_path_entry = tk.Entry(
            pc_path_row,
            textvariable=self.pc_path_var,
            font=("Segoe UI", 9),
            bg="#ffffff"
        )
        self.pc_path_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.pc_path_entry.bind("<Return>", lambda e: self._on_pc_path_enter())

        self.btn_up_pc = tk.Button(
            pc_path_row,
            text="⬆ Lên trên",
            font=("Segoe UI", 9),
            padx=6,
            command=self._go_up_pc
        )
        self.btn_up_pc.pack(side="left", padx=2)

        self.btn_browse_pc = tk.Button(
            pc_path_row,
            text="📂 Chọn Thư Mục",
            font=("Segoe UI", 9),
            padx=6,
            command=self._browse_pc_folder
        )
        self.btn_browse_pc.pack(side="left", padx=2)

        self.btn_refresh_pc = tk.Button(
            pc_path_row,
            text="🔄 Làm mới",
            font=("Segoe UI", 9),
            padx=6,
            command=self._refresh_pc_files
        )
        self.btn_refresh_pc.pack(side="left", padx=2)

        # Bảng danh sách file trên PC (Treeview)
        pc_tree_frame = tk.Frame(pc_frame)
        pc_tree_frame.pack(fill="both", expand=True)

        self.pc_tree = ttk.Treeview(
            pc_tree_frame,
            columns=("name", "date", "size"),
            show="headings",
            selectmode="extended"
        )
        self.pc_tree.bind("<Double-1>", self._on_pc_tree_double_click)
        self.pc_tree.bind("<<TreeviewSelect>>", self._on_pc_select)
        self.pc_tree.heading("name", text="Tên file / Thư mục")
        self.pc_tree.heading("date", text="Ngày sửa")
        self.pc_tree.heading("size", text="Dung lượng")

        self.pc_tree.column("name", width=220, anchor="w")
        self.pc_tree.column("date", width=125, anchor="center")
        self.pc_tree.column("size", width=85, anchor="e")

        pc_scroll = tk.Scrollbar(pc_tree_frame, orient="vertical", command=self.pc_tree.yview)
        self.pc_tree.configure(yscrollcommand=pc_scroll.set)
        self.pc_tree.pack(side="left", fill="both", expand=True)
        pc_scroll.pack(side="right", fill="y")

        # Nút dưới bảng PC
        pc_btn_row = tk.Frame(pc_frame)
        pc_btn_row.pack(fill="x", pady=(4, 0))

        tk.Button(
            pc_btn_row,
            text="☑ Chọn tất cả",
            font=("Segoe UI", 9),
            padx=8,
            command=lambda: self._select_all_tree(self.pc_tree)
        ).pack(side="left", padx=2)

        tk.Button(
            pc_btn_row,
            text="✖ Xóa file PC",
            bg="#dc3545",
            fg="white",
            font=("Segoe UI", 9),
            padx=8,
            command=self._delete_selected_pc
        ).pack(side="left", padx=4)

        self.pc_count_lbl = tk.Label(pc_btn_row, text="0 mục", font=("Segoe UI", 9), fg="#555555")
        self.pc_count_lbl.pack(side="right", padx=4)

        # -------------------------------------------------------------
        # 2.2 CỘT GIỮA: CÁC NÚT ĐIỀU HƯỚNG TRUYỀN TẢI
        # -------------------------------------------------------------
        mid_frame = tk.Frame(main_panes, width=110, padx=6)
        mid_frame.pack(side="left", fill="y", padx=2)

        # Căn giữa theo chiều dọc
        mid_inner = tk.Frame(mid_frame)
        mid_inner.place(relx=0.5, rely=0.5, anchor="center")

        self.btn_upload_cnc = tk.Button(
            mid_inner,
            text="→\nNạp CNC",
            bg="#28a745",
            fg="white",
            font=("Segoe UI", 11, "bold"),
            width=8,
            pady=10,
            relief="raised",
            cursor="hand2",
            state="disabled",
            command=self._upload_selected_to_cnc
        )
        self.btn_upload_cnc.pack(pady=8)

        self.btn_download_pc = tk.Button(
            mid_inner,
            text="←\nTải về",
            bg="#17a2b8",
            fg="white",
            font=("Segoe UI", 11, "bold"),
            width=8,
            pady=10,
            relief="raised",
            cursor="hand2",
            state="disabled",
            command=self._download_selected_to_pc
        )
        self.btn_download_pc.pack(pady=8)

        # -------------------------------------------------------------
        # 2.3 BẢNG PHẢI: MÁY CNC
        # -------------------------------------------------------------
        self.cnc_frame = tk.LabelFrame(
            main_panes,
            text=" 📠 Máy CNC (192.168.1.145) ",
            font=("Segoe UI", 10, "bold"),
            padx=8,
            pady=6
        )
        self.cnc_frame.pack(side="left", fill="both", expand=True)
        cnc_frame = self.cnc_frame

        # Thanh đường dẫn / thư mục trên CNC
        cnc_path_row = tk.Frame(cnc_frame)
        cnc_path_row.pack(fill="x", pady=(0, 4))

        tk.Label(cnc_path_row, text="Thư mục CNC:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.cnc_dir_var = tk.StringVar(value="/")
        self.cnc_dir_cb = ttk.Combobox(
            cnc_path_row,
            textvariable=self.cnc_dir_var,
            values=["/"],
            width=20,
            font=("Segoe UI", 9)
        )
        self.cnc_dir_cb.pack(side="left", fill="x", expand=True, padx=(4, 4))
        self.cnc_dir_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_cnc_files())
        self.cnc_dir_cb.bind("<Return>", lambda e: self._refresh_cnc_files())

        self.btn_up_cnc = tk.Button(
            cnc_path_row,
            text="⬆ Thư mục cha",
            font=("Segoe UI", 9),
            padx=6,
            command=self._go_up_cnc
        )
        self.btn_up_cnc.pack(side="left", padx=2)

        self.btn_refresh_cnc = tk.Button(
            cnc_path_row,
            text="🔄 Làm mới",
            font=("Segoe UI", 9),
            padx=6,
            command=self._refresh_cnc_files
        )
        self.btn_refresh_cnc.pack(side="left", padx=2)

        # Bảng danh sách file trên CNC (Treeview)
        cnc_tree_frame = tk.Frame(cnc_frame)
        cnc_tree_frame.pack(fill="both", expand=True)

        self.cnc_tree = ttk.Treeview(
            cnc_tree_frame,
            columns=("name", "date", "size"),
            show="headings",
            selectmode="extended"
        )
        self.cnc_tree.bind("<Double-1>", self._on_cnc_tree_double_click)
        self.cnc_tree.bind("<<TreeviewSelect>>", self._on_cnc_select)
        self.cnc_tree.heading("name", text="Tên file trong Máy CNC")
        self.cnc_tree.heading("date", text="Ngày tạo")
        self.cnc_tree.heading("size", text="Dung lượng")

        self.cnc_tree.column("name", width=220, anchor="w")
        self.cnc_tree.column("date", width=125, anchor="center")
        self.cnc_tree.column("size", width=85, anchor="e")

        cnc_scroll = tk.Scrollbar(cnc_tree_frame, orient="vertical", command=self.cnc_tree.yview)
        self.cnc_tree.configure(yscrollcommand=cnc_scroll.set)
        self.cnc_tree.pack(side="left", fill="both", expand=True)
        cnc_scroll.pack(side="right", fill="y")

        # Nút dưới bảng CNC
        cnc_btn_row = tk.Frame(cnc_frame)
        cnc_btn_row.pack(fill="x", pady=(4, 0))

        tk.Button(
            cnc_btn_row,
            text="☑ Chọn tất cả",
            font=("Segoe UI", 9),
            padx=8,
            command=lambda: self._select_all_tree(self.cnc_tree)
        ).pack(side="left", padx=2)

        tk.Button(
            cnc_btn_row,
            text="✖ Xóa file trên CNC",
            bg="#dc3545",
            fg="white",
            font=("Segoe UI", 9),
            padx=8,
            command=self._delete_selected_cnc
        ).pack(side="left", padx=4)

        self.cnc_count_lbl = tk.Label(cnc_btn_row, text="0 mục", font=("Segoe UI", 9), fg="#555555")
        self.cnc_count_lbl.pack(side="right", padx=4)

        # -------------------------------------------------------------
        # 2.4 BẢNG PHẢI: XEM TRƯỚC ĐƯỜNG DAO G-CODE (CNC TOOLPATH PREVIEW)
        # -------------------------------------------------------------
        self.preview_frame = GCodePreviewFrame(main_panes)
        self.preview_frame.pack(side="left", fill="both", expand=True, padx=(6, 0))

        # ======================================================================
        # 3. TIẾN TRÌNH TRUYỀN TẢI & LOG
        # ======================================================================
        bottom_frame = tk.Frame(self.root)
        bottom_frame.pack(fill="both", expand=False, padx=10, pady=(2, 6))

        # Thanh tiến trình
        prog_row = tk.Frame(bottom_frame)
        prog_row.pack(fill="x", pady=2)

        self.prog_label = tk.Label(
            prog_row,
            text="Sẵn sàng truyền tải dữ liệu.",
            font=("Segoe UI", 9, "bold"),
            fg="#333333",
            anchor="w"
        )
        self.prog_label.pack(side="left")

        self.progress_bar = ttk.Progressbar(bottom_frame, mode="determinate")
        self.progress_bar.pack(fill="x", pady=(2, 4))

        # Khu vực hàng ngang chứa [Nhật ký truyền tải bên trái] và [Logo + Tạo bởi CLV bên phải]
        log_and_brand_row = tk.Frame(bottom_frame)
        log_and_brand_row.pack(fill="x", pady=(0, 2))

        # 3.1 Bên Trái: Nhật Ký Truyền Tải (Log)
        log_frame = tk.LabelFrame(
            log_and_brand_row,
            text=" Nhật Ký Truyền Tải (Log) ",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=4
        )
        log_frame.pack(side="left", fill="both", expand=True)

        self.log_text = tk.Text(log_frame, height=5, font=("Consolas", 9), wrap="word", bg="#f8f9fa")
        self.log_text.pack(side="left", fill="both", expand=True)

        log_scroll = tk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scroll.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=log_scroll.set)

        # 3.2 Bên Phải: Box Logo & Bản Quyền CLV (Xếp dọc theo cột bên phải Log)
        author_box = tk.LabelFrame(
            log_and_brand_row,
            text=" Tác Giả ",
            font=("Segoe UI", 9, "bold"),
            fg="#666666",
            padx=10,
            pady=4,
            cursor="hand2"
        )
        author_box.pack(side="right", fill="y", padx=(8, 0))

        # Container dọc bên trong box tác giả
        brand_inner = tk.Frame(author_box, cursor="hand2")
        brand_inner.pack(expand=True, fill="both")

        # Nạp logo CLV (kích thước lớn)
        self.logo_clv_photo = None
        logo_path = Path(__file__).resolve().parent.parent.parent / "assets" / "logo_clv.png"
        if not logo_path.exists() and hasattr(sys, "_MEIPASS"):
            logo_path = Path(sys._MEIPASS) / "assets" / "logo_clv.png"

        if HAS_PIL and logo_path.exists():
            try:
                img = Image.open(logo_path)
                img = img.resize((76, 76), Image.Resampling.LANCZOS)
                self.logo_clv_photo = ImageTk.PhotoImage(img)
                lbl_logo = tk.Label(brand_inner, image=self.logo_clv_photo, cursor="hand2")
                lbl_logo.pack(side="top", pady=(0, 4))
                lbl_logo.bind("<Button-1>", lambda e: self._open_author_zalo())
            except Exception:
                pass

        lbl_author = tk.Label(
            brand_inner,
            text="Tạo bởi CLV",
            font=("Segoe UI", 11, "bold"),
            fg="#b30000",
            cursor="hand2"
        )
        lbl_author.pack(side="top")
        lbl_author.bind("<Button-1>", lambda e: self._open_author_zalo())
        author_box.bind("<Button-1>", lambda e: self._open_author_zalo())
        brand_inner.bind("<Button-1>", lambda e: self._open_author_zalo())

        # Chú thích phiên bản ở góc dưới
        lbl_info = tk.Label(
            bottom_frame,
            text="CNC LAN Transfer v1.1 • Hỗ trợ hệ điều khiển LNC / Syntec / Shanlong",
            font=("Segoe UI", 8),
            fg="#6c757d",
            anchor="w"
        )
        lbl_info.pack(fill="x", side="bottom", padx=2, pady=(2, 0))

        self._log("Phần mềm đã khởi động. Máy CNC đích: 192.168.1.145")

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
        """Xử lý khi đóng ứng dụng: lưu lại đường dẫn thư mục PC lần cuối."""
        try:
            if hasattr(self, "current_pc_dir") and self.current_pc_dir and self.current_pc_dir.exists():
                self.config_mgr.set_last_pc_dir(self.current_pc_dir)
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
            self.preview_frame.pack_forget()
            self.preview_visible = False
            self.btn_toggle_preview.config(text="👁 Mở Xem Trước Dao", bg="#007acc")
        else:
            self.preview_frame.pack(side="left", fill="both", expand=True, padx=(6, 0))
            self.preview_visible = True
            self.btn_toggle_preview.config(text="👁 Ẩn Xem Trước Dao", bg="#6c757d")
            self.preview_frame.reset_view()

    def _on_pc_select(self, event=None):
        """Khi người dùng chọn tệp/thư mục bên bảng PC -> Xem trước đường dao."""
        if not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        sel = self.pc_tree.selection()
        if not sel or sel[0] == "__UP_PC__":
            return
        p = Path(sel[0])
        if p.exists() and p.is_file():
            if p.suffix.lower() in (".nc", ".tap", ".gcode", ".txt"):
                self.preview_frame.load_file(p)
            else:
                self.preview_frame.clear(f"Tệp '{p.name}' không phải định dạng G-Code.")
        elif p.exists() and p.is_dir():
            self.preview_frame.clear(f"📁 Thư mục máy tính: {p.name}\n(Nhấp vào tệp .nc để xem trước đường cắt)")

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

        # Hiển thị nút quay lại thư mục cha nếu không phải root của ổ đĩa
        if folder.parent and folder.parent != folder:
            self.pc_tree.insert(
                "",
                "end",
                iid="__UP_PC__",
                values=("📂 .. [Lên thư mục cha]", "", "")
            )

        items = self.lnc_client.list_local_files(folder)
        for it in items:
            name_display = f"📂 {it['name']}" if it["is_folder"] else f"📄 {it['name']}"
            size_display = "<Thư mục>" if it["is_folder"] else f"{it['size']:,}"
            self.pc_tree.insert(
                "",
                "end",
                iid=it["path"],
                values=(name_display, it["date"], size_display)
            )

        self.pc_count_lbl.config(text=f"{len(items)} mục")
        self._log(f"Đã cập nhật danh sách máy tính ({len(items)} tệp/thư mục).")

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

    def _on_cnc_select(self, event=None):
        """Khi người dùng chọn tệp/thư mục bên bảng CNC -> Xem trước đường dao từ CNC."""
        if not hasattr(self, "preview_frame") or not self.preview_visible:
            return
        sel = self.cnc_tree.selection()
        if not sel or sel[0] == "__UP_CNC__":
            return
        raw_name = sel[0].strip().lstrip("/")
        p = Path(raw_name)
        if p.suffix.lower() not in (".nc", ".tap", ".gcode", ".txt"):
            self.preview_frame.clear(f"📁 Thư mục CNC: {raw_name}\n(Nhấp vào tệp .nc để xem trước đường cắt)")
            return

        # 1. Kiểm tra nếu tệp đã có sẵn trong thư mục PC hiện tại
        local_cand = Path(self.current_pc_dir) / raw_name
        if local_cand.exists() and local_cand.is_file():
            self.preview_frame.load_file(local_cand)
            return

        # 2. Hoặc kiểm tra trong bộ nhớ đệm preview cache
        import tempfile
        cache_dir = Path(tempfile.gettempdir()) / "cnc_lan_preview_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached_file = cache_dir / raw_name

        if cached_file.exists() and cached_file.stat().st_size > 0:
            self.preview_frame.load_file(cached_file)
            return

        # 3. Tải tệp tạm thời từ máy CNC về bộ nhớ đệm để phân tích
        remote_folder = self.cnc_dir_var.get().strip() or "/"

        def _fetch_cnc_preview():
            self._schedule_ui(lambda: self.preview_frame.clear(f"⏳ Đang đọc bản vẽ '{raw_name}' từ máy CNC..."))
            client = self.get_active_client()
            ok, msg = client.download_file_to_pc(raw_name, dest_dir=cache_dir, remote_folder=remote_folder)
            if ok and cached_file.exists():
                self._schedule_ui(lambda: self.preview_frame.load_file(cached_file))
            else:
                self._schedule_ui(lambda: self.preview_frame.clear(f"Không thể tải bản vẽ '{raw_name}' từ CNC."))

        threading.Thread(target=_fetch_cnc_preview, daemon=True).start()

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
        if "📂" in disp_name or sel.startswith("/"):
            clean_sub = sel.strip().lstrip("/")
            cur = self.cnc_dir_var.get().strip().strip("/")
            if cur and cur not in ("/", "ncfiles_0"):
                new_folder = f"/{cur}/{clean_sub}"
            else:
                new_folder = f"/{clean_sub}"
            self.cnc_dir_var.set(new_folder)
            self._refresh_cnc_files()
        elif "📄" in disp_name:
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
        raw_dir = self.cnc_dir_var.get().strip() or "/"
        clean_dir = raw_dir.strip().lstrip("/")
        if not clean_dir or clean_dir == "ncfiles_0":
            remote_query = "ncfiles_0"
            display_path = "/"
        else:
            remote_query = f"ncfiles_0/{clean_dir}" if not clean_dir.startswith("ncfiles_0") else clean_dir
            display_path = f"/{clean_dir}"

        ip = self.ip_var.get().strip() or "192.168.1.145"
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
                if display_path != "/":
                    self.cnc_tree.insert(
                        "",
                        "end",
                        iid="__UP_CNC__",
                        values=("📂 .. [Quay lại thư mục cha]", "", "")
                    )

                if items:
                    self.is_connected = True
                    self.status_badge.config(text=f"🟢 Đã kết nối ({ip})", fg="#28a745")
                    self.btn_ping.config(state="disabled")
                    self.btn_disconnect.config(state="normal")
                    self.btn_upload_cnc.config(state="normal")
                    self.btn_download_pc.config(state="normal")

                    subfolders = ["/"]
                    for it in items:
                        is_f = it.get("is_folder", False)
                        name_display = f"📂 {it['name']}" if is_f else f"📄 {it['name']}"
                        size_display = f"{it.get('size', 0):,}"
                        self.cnc_tree.insert(
                            "",
                            "end",
                            iid=it["name"],
                            values=(name_display, it.get("date", ""), size_display)
                        )
                        if is_f and display_path == "/":
                            subfolders.append(it["name"] if it["name"].startswith("/") else f"/{it['name']}")

                    if display_path == "/":
                        self.cnc_dir_cb["values"] = subfolders

                    self.cnc_count_lbl.config(text=f"{len(items)} mục trên CNC")
                    self._log(f"✔ Đã nạp thư mục '{display_path}' ({len(items)} mục).")
                else:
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
            item_vals = self.cnc_tree.item(item_name, "values")
            disp_name = item_vals[0] if item_vals else item_name
            is_folder = "📂" in disp_name or item_name.startswith("/")
            items_to_delete.append((item_name, is_folder))

        cur_ip = self.ip_var.get().strip() or "192.168.1.145"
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
        conflicts = []
        for p_str in selected:
            p_obj = Path(p_str)
            cands = [p_obj.name, p_obj.name.lower()]
            if proto in ("lnc", "auto"):
                norm_n = (
                    LNCClient.normalize_folder_name(p_obj.name)
                    if p_obj.is_dir()
                    else LNCClient.normalize_file_name(p_obj.name)
                )
                cands.extend([norm_n, norm_n.lower()])
            if any(c in existing_cnc for c in cands):
                conflicts.append(p_obj.name)

        if conflicts:
            conflict_names = ", ".join(conflicts[:5])
            if len(conflicts) > 5:
                conflict_names += f" và {len(conflicts) - 5} mục khác..."
            remote_dir = self.cnc_dir_var.get().strip() or "/"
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
        ip = self.ip_var.get().strip() or "192.168.1.145"
        self._upload_results = []
        self._log(f"Bắt đầu nạp {len(selected)} mục từ PC sang Máy CNC ({ip})...")
        self.btn_upload_cnc.config(state="disabled")

        # Đưa TẤT CẢ mục vào hàng đợi TRƯỚC, rồi trigger worker 1 lần duy nhất
        # (tránh race condition khi worker kết thúc trước khi enqueue hết)
        paths = [Path(item_path) for item_path in selected if Path(item_path).exists()]
        added = self.engine.enqueue_items(paths)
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
                item_vals = self.cnc_tree.item(name, "values")
                disp_name = item_vals[0] if item_vals else name
                is_folder = "📂" in disp_name or name.startswith("/")

                def _update_prog(i=idx, n=name):
                    self.prog_label.config(text=f"Đang tải [{i}/{total_items}]: {n}...", fg="#007acc")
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
                self.prog_label.config(text=f"✔ Hoàn thành tải {downloaded}/{total_items} mục về máy tính.", fg="#28a745")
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
                "host": "192.168.1.145",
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
            disp = nm if name_counts[nm] == 1 else f"{nm} ({m.get('host', '192.168.1.145')})"
            display_list.append(disp)
            self.machine_display_to_id[disp] = m.get("id")

        self.machine_cb["values"] = display_list

        # Chọn máy đang active hoặc máy đầu tiên
        active_m = self.config_mgr.get_active_machine() or machines[0]
        act_name = active_m.get("name", "Máy CNC").strip() or "Máy CNC"
        active_disp = act_name if name_counts.get(act_name, 1) == 1 else f"{act_name} ({active_m.get('host', '192.168.1.145')})"
        self.selected_machine_display_var.set(active_disp)
        self._load_machine_details(active_m)

    def _load_machine_details(self, m):
        """Nạp thông số của máy CNC cụ thể lên giao diện."""
        if not m:
            return
        self.current_machine_id = m.get("id")
        name = m.get("name", "Máy CNC")
        host = m.get("host", "192.168.1.145")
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
        self.root.title(f"CNC LAN Transfer v1.02 - Quản Lý & Truyền Tệp CNC [{name} - {host}]")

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
        ip = self.ip_var.get().strip() or "192.168.1.145"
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
        dlg.geometry("780x520")
        dlg.minsize(700, 460)
        dlg.transient(self.root)
        dlg.grab_set()

        # Cố gắng đặt icon cho dialog
        if hasattr(self, "icon_path") and self.icon_path and self.icon_path.exists():
            try:
                dlg.iconbitmap(default=str(self.icon_path))
            except Exception:
                pass

        # Header Frame
        head_f = tk.Frame(dlg, bg="#f8f9fa", padx=14, pady=10, relief="groove", bd=1)
        head_f.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(
            head_f,
            text="⚙️ Cài Đặt & Quản Lý Danh Sách Máy CNC",
            font=("Segoe UI", 11, "bold"),
            bg="#f8f9fa",
            fg="#0d47a1"
        ).pack(anchor="w")
        tk.Label(
            head_f,
            text="Thêm máy CNC mới, điều chỉnh địa chỉ IP, cổng kết nối và loại hệ điều khiển.\nDanh sách này được đồng bộ trực tiếp ra ô chọn ở màn hình chính.",
            font=("Segoe UI", 9),
            bg="#f8f9fa",
            fg="#495057"
        ).pack(anchor="w", pady=(2, 0))

        # Body Frame: Left (List) & Right (Form)
        body_f = tk.Frame(dlg, padx=10, pady=4)
        body_f.pack(fill="both", expand=True)

        # --- CỘT TRÁI: DANH SÁCH MÁY CNC ---
        left_frame = tk.LabelFrame(
            body_f,
            text=" 📋 Danh Sách Máy CNC ",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=8
        )
        left_frame.pack(side="left", fill="both", expand=False, padx=(0, 6))

        tree_cols = ("name", "ip_port", "proto")
        tree = ttk.Treeview(left_frame, columns=tree_cols, show="headings", height=12, selectmode="browse")
        tree.heading("name", text="Tên Máy")
        tree.heading("ip_port", text="Địa Chỉ IP : Cổng")
        tree.heading("proto", text="Hệ ĐK")

        tree.column("name", width=125, anchor="w")
        tree.column("ip_port", width=135, anchor="center")
        tree.column("proto", width=75, anchor="center")

        sb = ttk.Scrollbar(left_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="top", fill="both", expand=True)
        sb.pack(in_=tree, side="right", fill="y")

        # Nút thao tác dưới danh sách
        btn_left_f = tk.Frame(left_frame, pady=6)
        btn_left_f.pack(fill="x")

        # --- CỘT PHẢI: CHI TIẾT CẤU HÌNH ---
        right_frame = tk.LabelFrame(
            body_f,
            text=" ⚙️ Chi Tiết Cấu Hình Máy ",
            font=("Segoe UI", 9, "bold"),
            padx=14,
            pady=10
        )
        right_frame.pack(side="right", fill="both", expand=True)

        # Form variables
        var_m_id = tk.StringVar()
        var_name = tk.StringVar()
        var_ip = tk.StringVar()
        var_port = tk.StringVar()
        var_proto_disp = tk.StringVar()
        var_folder = tk.StringVar(value="/")
        var_user = tk.StringVar(value="1111")
        var_pwd = tk.StringVar(value="1111")

        grid_f = tk.Frame(right_frame)
        grid_f.pack(fill="x", pady=2)

        # 1. Tên máy
        tk.Label(grid_f, text="Tên máy CNC:", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", pady=5)
        e_name = tk.Entry(grid_f, textvariable=var_name, font=("Segoe UI", 9, "bold"), fg="#004085")
        e_name.grid(row=0, column=1, columnspan=2, sticky="ew", pady=5)

        # 2. IP & Dò IP
        tk.Label(grid_f, text="Địa chỉ IP:", font=("Segoe UI", 9, "bold")).grid(row=1, column=0, sticky="w", pady=5)
        e_ip = tk.Entry(grid_f, textvariable=var_ip, font=("Segoe UI", 9, "bold"), fg="#0056b3")
        e_ip.grid(row=1, column=1, sticky="ew", pady=5)

        def _on_ip_found_from_scan(found_ip, found_type=""):
            var_ip.set(found_ip)
            if "Syntec" in found_type or "SMB" in found_type:
                var_proto_disp.set("Syntec / Shanlong (Port 445 SMB)")
                var_port.set("445")
            elif "FTP" in found_type and "LNC" not in found_type:
                var_proto_disp.set("FTP Service (Port 21)")
                var_port.set("21")
            else:
                var_proto_disp.set("LNC Controller (Khuyên dùng)")
                var_port.set("5555")

        btn_scan = tk.Button(
            grid_f,
            text="🔍 Dò IP LAN",
            font=("Segoe UI", 8, "bold"),
            bg="#fff3cd",
            fg="#856404",
            relief="groove",
            cursor="hand2",
            padx=6,
            pady=1,
            command=lambda: self._scan_network_for_cnc(on_ip_selected=_on_ip_found_from_scan)
        )
        btn_scan.grid(row=1, column=2, padx=(6, 0), sticky="w")

        # 3. Cổng
        tk.Label(grid_f, text="Cổng kết nối:", font=("Segoe UI", 9)).grid(row=2, column=0, sticky="w", pady=5)
        e_port = tk.Entry(grid_f, textvariable=var_port, font=("Segoe UI", 9))
        e_port.grid(row=2, column=1, sticky="w", pady=5)

        # 4. Hệ điều khiển
        tk.Label(grid_f, text="Hệ điều khiển:", font=("Segoe UI", 9, "bold")).grid(row=3, column=0, sticky="w", pady=5)
        cb_proto = ttk.Combobox(
            grid_f,
            textvariable=var_proto_disp,
            values=list(self.proto_map.keys()),
            state="readonly",
            font=("Segoe UI", 9)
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
        tk.Label(grid_f, text="Thư mục trên CNC:", font=("Segoe UI", 9)).grid(row=4, column=0, sticky="w", pady=5)
        e_folder = tk.Entry(grid_f, textvariable=var_folder, font=("Segoe UI", 9))
        e_folder.grid(row=4, column=1, columnspan=2, sticky="ew", pady=5)

        # 6. Tài khoản / Mật khẩu (FTP/SMB)
        tk.Label(grid_f, text="Tài khoản / MK:", font=("Segoe UI", 9)).grid(row=5, column=0, sticky="w", pady=5)
        creds_f = tk.Frame(grid_f)
        creds_f.grid(row=5, column=1, columnspan=2, sticky="ew", pady=5)
        tk.Entry(creds_f, textvariable=var_user, width=12, font=("Segoe UI", 9)).pack(side="left")
        tk.Label(creds_f, text=" / ", font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(creds_f, textvariable=var_pwd, width=12, font=("Segoe UI", 9), show="*").pack(side="left")

        grid_f.columnconfigure(1, weight=1)

        lbl_status = tk.Label(right_frame, text="", font=("Segoe UI", 9, "bold"), fg="#28a745")
        lbl_status.pack(fill="x", pady=6)

        # Action buttons for right frame
        act_f = tk.Frame(right_frame)
        act_f.pack(fill="x", pady=(8, 0))

        def _populate_form(m):
            if not m:
                return
            var_m_id.set(m.get("id", ""))
            var_name.set(m.get("name", "Máy CNC"))
            var_ip.set(m.get("host", "192.168.1.145"))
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
                host = m.get("host", "192.168.1.145")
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
            ip = var_ip.get().strip() or "192.168.1.145"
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
            lbl_status.config(text=f"✓ Đã lưu máy '{name}' ({ip})!", fg="#28a745")
            self._log(f"✓ Cấu hình máy CNC '{name}' ({ip}) đã được lưu lại.")

        def _test_conn_dialog():
            ip = var_ip.get().strip()
            try:
                port = int(var_port.get().strip() or 5555)
            except ValueError:
                port = 5555
            lbl_status.config(text=f"⏳ Đang kiểm tra kết nối đến {ip}:{port}...", fg="#e67e22")
            dlg.update_idletasks()

            def _run_test():
                reachable = LNCClient.ping_host(ip, timeout_ms=1000)
                port_open = False
                if reachable:
                    try:
                        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        s.settimeout(1.2)
                        port_open = (s.connect_ex((ip, port)) == 0)
                        s.close()
                    except Exception:
                        pass

                def _update_ui():
                    if reachable and port_open:
                        lbl_status.config(text=f"✓ Kết nối TỐT! Máy CNC {ip}:{port} đang sẵn sàng.", fg="#28a745")
                    elif reachable and not port_open:
                        lbl_status.config(text=f"⚠️ Có Ping tới {ip} nhưng Cổng {port} chưa mở! (Kiểm tra lại máy CNC)", fg="#d35400")
                    else:
                        lbl_status.config(text=f"❌ Không kết nối được {ip}. Máy CNC đang tắt hoặc rút dây mạng.", fg="#dc3545")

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
            lbl_status.config(text=f"+ Đã thêm máy mới '{new_name}'. Hãy nhập IP rồi bấm Lưu!", fg="#0b5ed7")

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
            lbl_status.config(text=f"🗑 Đã xóa máy '{name}'.", fg="#6c757d")

        def _activate_machine_dialog():
            sel = tree.selection()
            if not sel:
                return
            m_id = sel[0]
            curr = self.config_mgr.get_machine(m_id)
            if not curr:
                return
            if self.is_connected and curr.get("host") != self.ip_var.get().strip():
                self._disconnect_cnc()
            self.config_mgr.set_active_machine(m_id)
            self._load_machine_details(curr)
            self._refresh_machine_combobox()
            name = curr.get("name", "Máy CNC")
            lbl_status.config(text=f"⭐ Đã kích hoạt máy '{name}' làm việc trên màn hình chính!", fg="#0b5ed7")

        # Nút bấm bên trái
        btn_add = tk.Button(
            btn_left_f,
            text="➕ Thêm Máy Mới",
            font=("Segoe UI", 9, "bold"),
            bg="#e8f5e9",
            fg="#1b5e20",
            relief="groove",
            cursor="hand2",
            padx=6,
            pady=2,
            command=_add_machine_dialog
        )
        btn_add.pack(side="left", padx=2)

        btn_del = tk.Button(
            btn_left_f,
            text="🗑 Xóa",
            font=("Segoe UI", 9),
            bg="#ffebee",
            fg="#b71c1c",
            relief="groove",
            cursor="hand2",
            padx=6,
            pady=2,
            command=_delete_machine_dialog
        )
        btn_del.pack(side="left", padx=2)

        btn_use = tk.Button(
            btn_left_f,
            text="⭐ Dùng Máy Này",
            font=("Segoe UI", 9, "bold"),
            bg="#e3f2fd",
            fg="#0d47a1",
            relief="groove",
            cursor="hand2",
            padx=6,
            pady=2,
            command=_activate_machine_dialog
        )
        btn_use.pack(side="left", padx=2)

        # Nút bấm bên phải
        btn_save = tk.Button(
            act_f,
            text="💾 Lưu Thay Đổi",
            font=("Segoe UI", 9, "bold"),
            bg="#0d6efd",
            fg="white",
            padx=14,
            pady=3,
            relief="raised",
            cursor="hand2",
            command=_save_machine_from_dialog
        )
        btn_save.pack(side="left", padx=(0, 6))

        btn_test = tk.Button(
            act_f,
            text="⚡ Thử Kết Nối (Ping)",
            font=("Segoe UI", 9),
            bg="#f8f9fa",
            fg="#212529",
            padx=10,
            pady=3,
            relief="groove",
            cursor="hand2",
            command=_test_conn_dialog
        )
        btn_test.pack(side="left")

        # Bottom Frame
        bottom_f = tk.Frame(dlg, padx=12, pady=10)
        bottom_f.pack(fill="x", side="bottom")

        btn_close = tk.Button(
            bottom_f,
            text="✓ Hoàn Tất & Đóng",
            font=("Segoe UI", 9, "bold"),
            bg="#6c757d",
            fg="white",
            padx=16,
            pady=4,
            relief="raised",
            cursor="hand2",
            command=dlg.destroy
        )
        btn_close.pack(side="right")

        # Khởi động nạp dữ liệu vào tree
        _refresh_tree(select_id=getattr(self, "current_machine_id", None))

    def _add_new_machine(self):
        """Thêm một cấu hình máy CNC mới vào danh sách."""
        machines = self.config_mgr.get_machines()
        idx = len(machines) + 1
        new_name = f"Máy Cắt CNC {idx}"
        new_id = f"cnc_{int(time.time() * 1000)}"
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
        self.config_mgr.set_active_machine(new_id)
        self._refresh_machine_combobox()

        self._log(f"+ Đã thêm máy mới: '{new_name}'. Hãy bấm '⚙️ Cài Đặt Danh Sách' để điều chỉnh thông số.")
        if hasattr(self, "name_entry"):
            self.name_entry.focus_set()
            self.name_entry.select_range(0, tk.END)

    def _delete_current_machine(self):
        """Xóa cấu hình máy CNC đang chọn."""
        machines = self.config_mgr.get_machines()
        if len(machines) <= 1:
            messagebox.showwarning("Không Thể Xóa", "Hệ thống cần ít nhất một cấu hình máy CNC, không thể xóa máy cuối cùng!")
            return

        m_id = getattr(self, "current_machine_id", None)
        curr = self.config_mgr.get_machine(m_id)
        name = curr.get("name", "Máy CNC") if curr else "máy này"

        confirm = messagebox.askyesno(
            "Xác Nhận Xóa Máy CNC",
            f"Bạn có chắc chắn muốn xóa cấu hình '{name}' khỏi danh sách không?",
            icon="warning"
        )
        if not confirm:
            return

        if self.is_connected:
            self._disconnect_cnc()

        self.config_mgr.delete_machine(m_id)
        self._refresh_machine_combobox()
        self._log(f"🗑 Đã xóa cấu hình máy: '{name}'.")

    def _on_ip_entry_change(self, event=None):
        """Tự động đồng bộ địa chỉ IP ngay khi người dùng gõ vào ô IP."""
        new_ip = self.ip_var.get().strip()
        if new_ip:
            self.lnc_client.host = new_ip
            m_id = getattr(self, "current_machine_id", None)
            if m_id:
                curr = self.config_mgr.get_machine(m_id)
                if curr:
                    curr["host"] = new_ip

    def _scan_network_for_cnc(self, on_ip_selected=None):
        """Cửa sổ Dò Tìm IP Máy CNC và Chẩn Đoán Mạng LAN."""
        dlg = tk.Toplevel(self.root)
        dlg.title("🔍 Dò Tìm Máy CNC Trong Mạng LAN & Chẩn Đoán Mạng")
        dlg.geometry("660x430")
        dlg.minsize(580, 360)
        dlg.transient(self.root)
        dlg.grab_set()

        local_ips = LNCClient.get_local_ips()
        top_box = tk.Frame(dlg, padx=12, pady=8, bg="#f8f9fa", bd=1, relief="groove")
        top_box.pack(fill="x", padx=10, pady=8)

        tk.Label(
            top_box,
            text="📡 Dò quét thiết bị CNC kết nối mạng LAN (LNC, Syntec, FTP):",
            font=("Segoe UI", 10, "bold"),
            bg="#f8f9fa",
            fg="#0d47a1"
        ).pack(anchor="w")

        tk.Label(
            top_box,
            text=f"• IP Máy tính hiện tại: {', '.join(local_ips) if local_ips else 'Chưa kết nối mạng'}",
            font=("Consolas", 9),
            bg="#f8f9fa",
            fg="#333333"
        ).pack(anchor="w")

        status_lbl = tk.Label(
            top_box,
            text="⏳ Đang quét mạng LAN tìm máy CNC, vui lòng chờ trong giây lát...",
            font=("Segoe UI", 9, "italic"),
            bg="#f8f9fa",
            fg="#e67e22"
        )
        status_lbl.pack(anchor="w", pady=(2, 0))

        # Bảng danh sách thiết bị tìm thấy
        tree_frame = tk.Frame(dlg, padx=10)
        tree_frame.pack(fill="both", expand=True)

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

        btn_frame = tk.Frame(dlg, padx=10, pady=10)
        btn_frame.pack(fill="x")

        def _select_and_connect():
            sel = scan_tree.selection()
            if not sel:
                messagebox.showwarning("Chưa chọn", "Vui lòng chọn một máy CNC trong danh sách để kết nối!", parent=dlg)
                return
            item = scan_tree.item(sel[0])
            vals = item["values"]
            chosen_ip = str(vals[0])
            chosen_type = str(vals[1])

            if on_ip_selected:
                on_ip_selected(chosen_ip, chosen_type)
                dlg.destroy()
                return

            self.ip_var.set(chosen_ip)
            self.lnc_client.host = chosen_ip
            if "Syntec" in chosen_type or "SMB" in chosen_type:
                self.proto_display_var.set("Syntec / Shanlong (Port 445 SMB)")
                self.port_var.set("445")
            elif "FTP" in chosen_type and "LNC" not in chosen_type:
                self.proto_display_var.set("FTP Service (Port 21)")
                self.port_var.set("21")
            else:
                self.proto_display_var.set("LNC Controller (Khuyên dùng)")
                self.port_var.set("5555")

            dlg.destroy()
            self._save_current_machine()
            self._check_connection()

        btn_apply = tk.Button(
            btn_frame,
            text="✔ Chọn Máy Này & Kết Nối Ngay",
            font=("Segoe UI", 9, "bold"),
            bg="#28a745",
            fg="white",
            padx=12,
            pady=4,
            relief="raised",
            cursor="hand2",
            command=_select_and_connect
        )
        btn_apply.pack(side="left", padx=4)

        btn_rescan = tk.Button(
            btn_frame,
            text="🔄 Quét Lại",
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            command=lambda: threading.Thread(target=_do_scan, daemon=True).start()
        )
        btn_rescan.pack(side="left", padx=4)

        btn_close = tk.Button(
            btn_frame,
            text="Đóng",
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            command=dlg.destroy
        )
        btn_close.pack(side="right", padx=4)

        def _do_scan():
            status_lbl.config(text="⏳ Đang dò quét mạng LAN, vui lòng đợi...", fg="#e67e22")
            for it in scan_tree.get_children():
                scan_tree.delete(it)

            devices = LNCClient.scan_network_cnc(timeout_sec=3.0)

            def _show_results():
                if devices:
                    status_lbl.config(text=f"✔ Đã tìm thấy {len(devices)} thiết bị có cổng mở trong mạng LAN!", fg="#28a745")
                    for d in devices:
                        scan_tree.insert("", "end", values=(d["ip"], d["type"], d["mac"], d["port"]))
                    first = scan_tree.get_children()[0]
                    scan_tree.selection_set(first)
                else:
                    status_lbl.config(
                        text=f"❌ Không tìm thấy máy CNC. Hãy kiểm tra cáp mạng LAN hoặc lệch dải mạng (IP PC: {', '.join(local_ips)}).",
                        fg="#dc3545"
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
        ip = self.ip_var.get().strip() or "192.168.1.145"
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
            self.port_var.set("21")
            self.cnc_dir_var.set("/")
        else:
            self.port_var.set("445")
            self.cnc_dir_var.set("GCode")

    def _check_connection(self):
        machine = self._save_machine_from_ui()
        ip = machine.get("host", "").strip() or "192.168.1.145"
        name = machine.get("name", "Máy CNC")
        proto = machine.get("protocol", "lnc")

        self.btn_ping.config(state="disabled")
        self.status_badge.config(text=f"⏳ Đang kết nối: {name} ({ip})...", fg="#e67e22")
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

                # THÔNG MINH: Nếu LNC 5555 thất bại nhưng phát hiện máy CNC đang mở cổng 21 (FTP):
                if not success and ("đang mở cổng 21" in msg or "Chuẩn FTP" in msg):
                    ftp_test = FTPClient(
                        host=ip,
                        port=21,
                        username=machine.get("username", "1111"),
                        password=machine.get("password", "1111"),
                        timeout=3
                    )
                    ftp_ok, ftp_msg = ftp_test.test_connection(machine.get("remote_folder", "/"))
                    if ftp_ok:
                        proto = "ftp"
                        success = True
                        msg = f"Đã tự động nhận diện và kết nối thành công máy CNC qua chuẩn FTP (Port 21)!\n{ftp_msg}"
                        self._schedule_ui(lambda: (
                            self.proto_display_var.set("FTP Service (Port 21)"),
                            self.port_var.set("21")
                        ))
                        machine["protocol"] = "ftp"
                        machine["port"] = 21
                        self.config_mgr.add_or_update_machine(machine)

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
                    self.status_badge.config(text=f"🟢 Đã kết nối: {name} ({ip})", fg="#28a745")
                    self.btn_ping.config(state="disabled")
                    self.btn_disconnect.config(state="normal")
                    self.btn_upload_cnc.config(state="normal")
                    self.btn_download_pc.config(state="normal")
                    if hasattr(self, "cnc_frame"):
                        self.cnc_frame.config(text=f" 📠 Máy CNC: {name} ({ip}) ")
                    self._log(f"Kết nối '{name}' ({ip}) THÀNH CÔNG:\n{msg}")
                    # Tự động nạp danh sách file trên CNC
                    self._refresh_cnc_files()
                else:
                    self.is_connected = False
                    self.status_badge.config(text=f"🔴 Mất kết nối: {name} ({ip})", fg="#dc3545")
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
        ip = self.ip_var.get().strip() or "192.168.1.145"
        self.is_connected = False
        self.status_badge.config(text=f"🔴 Đã ngắt kết nối: {name}", fg="#dc3545")
        self.btn_disconnect.config(state="disabled")
        self.btn_ping.config(state="normal", text="⚡ Kết Nối Máy CNC")
        self.btn_upload_cnc.config(state="disabled")
        self.btn_download_pc.config(state="disabled")

        # Xóa danh sách file CNC trên giao diện để thể hiện trạng thái đã ngắt kết nối
        for item in self.cnc_tree.get_children():
            self.cnc_tree.delete(item)
        self.cnc_count_lbl.config(text="0 mục (Đã ngắt kết nối)")

        self.prog_label.config(text=f"Đã ngắt kết nối với {name}.", fg="#666666")
        self.progress_bar["value"] = 0
        self._log(f"Đã ngắt kết nối với {name} ({ip}).")

    # --------------------------------------------------------------------------
    # CALLBACKS ENGINE
    # --------------------------------------------------------------------------
    def _on_start(self, item_name, is_folder, machine_name):
        def _ui():
            kind = "thư mục" if is_folder else "tệp"
            curr_name = self.machine_name_var.get().strip() or machine_name
            self.prog_label.config(text=f"Đang nạp {kind}: {item_name} sang {curr_name}...", fg="#007acc")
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
                self.prog_label.config(text=f"✔ Hoàn thành nạp: {item_name}", fg="#28a745")
                self._log(f"✔ THÀNH CÔNG: {item_name} - {message}")
                self.root.bell()
            else:
                self.prog_label.config(text=f"✖ Thất bại: {item_name}", fg="#dc3545")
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
