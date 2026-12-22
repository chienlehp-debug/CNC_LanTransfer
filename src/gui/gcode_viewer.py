# -*- coding: utf-8 -*-
"""
G-Code Toolpath Viewer: Xem trước đường dao cắt máy CNC gỗ công nghiệp (Nesting).
- Đọc và phân tích trực tiếp cú pháp G-Code (.nc, .tap, .gcode, .txt).
- Vẽ mô phỏng 2D đường chạy dao (đường cắt, chạy dao nhanh, điểm khoan mồi).
- Hỗ trợ phóng to, thu nhỏ (Zoom), kéo di chuyển (Pan), vừa khung (Fit View).
- Hiển thị kích thước phôi, chiều sâu cắt, chiều dài đường dao, tọa độ gốc X0 Y0.
"""

import math
import re
from typing import Any
import tkinter as tk
from tkinter import ttk
from pathlib import Path

from . import theme as T


class GCodeParser:
    _RE_COORD = re.compile(r'([XYZIJGxyzijg])\s*(-?\d+(?:\.\d*)?)')

    @classmethod
    def parse_file(cls, file_path):
        """Phân tích tệp G-code và trích xuất danh sách đường dao (tối ưu hiệu năng cao)."""
        p = Path(file_path)
        if not p.exists() or not p.is_file():
            return None

        # Đọc nội dung tệp với đa dạng encoding phổ biến
        content = None
        for enc in ("utf-8", "cp1258", "latin1", "cp1252"):
            try:
                content = p.read_text(encoding=enc, errors="ignore")
                break
            except Exception:
                continue

        if not content:
            return None

        lines = content.splitlines()

        cur_x, cur_y, cur_z = 0.0, 0.0, 0.0
        motion = "G00"

        # Chuỗi đường chạy liên tục để vẽ polyline tối ưu hiệu năng
        cut_chains = []       # Danh sách các chuỗi điểm cắt [ [(x0, y0), (x1, y1), ...], ... ]
        rapid_chains = []     # Danh sách các chuỗi chạy dao nhanh G00
        drill_points = []     # Điểm khoan/chấm mồi [(x, y, z)]

        min_x, max_x = float("inf"), float("-inf")
        min_y, max_y = float("inf"), float("-inf")
        min_z, max_z = float("inf"), float("-inf")

        total_cut_len = 0.0
        total_rapid_len = 0.0

        cur_cut_chain = []
        cur_rapid_chain = []

        coord_finder = cls._RE_COORD.findall

        for line in lines:
            s = line.strip()
            if not s or s[0] in (';', '('):
                continue
            clean = s.split(';')[0].split('(')[0]

            matches = coord_finder(clean)
            if not matches:
                continue

            nx = cur_x
            ny = cur_y
            nz = cur_z
            i_val = None
            j_val = None
            has_pos = False

            for letter, val_str in matches:
                c = letter.upper()
                if c == 'X':
                    nx = float(val_str)
                    has_pos = True
                elif c == 'Y':
                    ny = float(val_str)
                    has_pos = True
                elif c == 'Z':
                    nz = float(val_str)
                    has_pos = True
                elif c == 'I':
                    i_val = float(val_str)
                elif c == 'J':
                    j_val = float(val_str)
                elif c == 'G':
                    try:
                        g_code = int(float(val_str))
                    except ValueError:
                        continue
                    if g_code in (0, 1, 2, 3):
                        new_motion = f"G0{g_code}"
                        if new_motion != motion:
                            motion = new_motion
                            if cur_cut_chain and len(cur_cut_chain) >= 2:
                                cut_chains.append(cur_cut_chain)
                            cur_cut_chain = []
                            if cur_rapid_chain and len(cur_rapid_chain) >= 2:
                                rapid_chains.append(cur_rapid_chain)
                            cur_rapid_chain = []

            if not has_pos and i_val is None and j_val is None:
                continue

            min_x = min(min_x, nx)
            max_x = max(max_x, nx)
            min_y = min(min_y, ny)
            max_y = max(max_y, ny)
            min_z = min(min_z, nz)
            max_z = max(max_z, nz)

            dist_2d = math.hypot(nx - cur_x, ny - cur_y)

            # Cắt thẳng (G01) hoặc cung tròn (G02/G03)
            if motion in ("G01", "G1"):
                if not cur_cut_chain:
                    cur_cut_chain.append((cur_x, cur_y))
                cur_cut_chain.append((nx, ny))
                total_cut_len += dist_2d

                if dist_2d < 0.1 and nz < cur_z:
                    drill_points.append((nx, ny, nz))

            elif motion in ("G02", "G03", "G2", "G3") and (i_val is not None or j_val is not None):
                i = i_val if i_val is not None else 0.0
                j = j_val if j_val is not None else 0.0
                is_cw = motion in ("G02", "G2")
                pts = cls._interpolate_arc(cur_x, cur_y, nx, ny, i, j, is_cw)
                if not cur_cut_chain:
                    cur_cut_chain.append((cur_x, cur_y))
                prev = (cur_x, cur_y)
                for pt in pts:
                    cur_cut_chain.append(pt)
                    total_cut_len += math.hypot(pt[0] - prev[0], pt[1] - prev[1])
                    prev = pt

            else:
                # G00: Chạy dao nhanh
                if not cur_rapid_chain:
                    cur_rapid_chain.append((cur_x, cur_y))
                cur_rapid_chain.append((nx, ny))
                total_rapid_len += dist_2d

            cur_x, cur_y, cur_z = nx, ny, nz

        if cur_cut_chain and len(cur_cut_chain) >= 2:
            cut_chains.append(cur_cut_chain)
        if cur_rapid_chain and len(cur_rapid_chain) >= 2:
            rapid_chains.append(cur_rapid_chain)

        if min_x == float("inf"):
            min_x, max_x = 0.0, 0.0
            min_y, max_y = 0.0, 0.0
            min_z, max_z = 0.0, 0.0

        return {
            "file_name": p.name,
            "file_path": str(p),
            "file_size": p.stat().st_size,
            "cut_chains": cut_chains,
            "rapid_chains": rapid_chains,
            "drill_points": drill_points,
            "min_x": min_x, "max_x": max_x,
            "min_y": min_y, "max_y": max_y,
            "min_z": min_z, "max_z": max_z,
            "width": max_x - min_x,
            "height": max_y - min_y,
            "cut_length_m": total_cut_len / 1000.0,
            "total_lines": len(lines)
        }

    @classmethod
    def _interpolate_arc(cls, x1, y1, x2, y2, i, j, is_cw=True):
        cx = x1 + i
        cy = y1 + j
        r = math.hypot(i, j)
        if r < 1e-4:
            return [(x2, y2)]
        start_angle = math.atan2(y1 - cy, x1 - cx)
        end_angle = math.atan2(y2 - cy, x2 - cx)
        if is_cw:
            if end_angle >= start_angle:
                end_angle -= 2 * math.pi
        else:
            if end_angle <= start_angle:
                end_angle += 2 * math.pi
        delta = end_angle - start_angle
        steps = max(4, min(24, int(abs(delta) / (math.pi / 8))))
        pts = []
        for s in range(1, steps + 1):
            a = start_angle + delta * (s / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        return pts


class GCodePreviewFrame(T.RoundedPanel):
    """Khung giao diện xem trước đường dao G-Code bo tròn, tương tác cao."""

    def __init__(self, master, **kwargs):
        kwargs.setdefault("text", "Xem Trước Đường Dao (2D)")
        kwargs.setdefault("title_font", T.FONT_TITLE)
        kwargs.setdefault("bg", T.SURFACE)
        kwargs.setdefault("border", T.BORDER)
        kwargs.setdefault("radius", 10)
        kwargs.setdefault("padx", 10)
        kwargs.setdefault("pady", 8)
        kwargs.setdefault("accent_dot", True)
        super().__init__(master, **kwargs)

        self.parsed_data = None
        self.show_rapids = tk.BooleanVar(value=True)
        self.rotation_angle = 90  # Mặc định xoay 90 độ để tấm ván theo chiều dọc

        # Trạng thái tọa độ hiển thị (View transform)
        self.scale = 1.0
        self.base_scale = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.drag_start = None
        self._resize_job = None

        self._cw_half = 150.0
        self._ch_half = 100.0
        self._cx_real = 0.0
        self._cy_real = 0.0
        self._rot_w = 100.0
        self._rot_h = 100.0

        self._build_ui()

    def _build_ui(self):
        # 1. Thanh thông số & Nút điều khiển nhanh
        top_bar = tk.Frame(self.body, bg=T.SURFACE)
        top_bar.pack(fill="x", pady=(0, 6))

        self.lbl_info = tk.Label(
            top_bar,
            text="Chưa chọn tệp NC nào.",
            font=T.FONT_SM_BOLD,
            bg=T.SURFACE,
            fg=T.TEAL_TEXT,
            anchor="w"
        )
        self.lbl_info.pack(side="left", fill="x", expand=True)

        btn_kw: dict[str, Any] = T.button_preset("secondary")

        # Nút Fit View
        self.btn_fit = T.RoundedButton(
            top_bar, text="Vừa", font=T.FONT_SM_BOLD, padx=8, pady=3, radius=6,
            command=self.reset_view, **btn_kw
        )
        self.btn_fit.pack(side="right", padx=(2, 0))

        # Nút Zoom In / Zoom Out
        self.btn_zin = T.RoundedButton(
            top_bar, text="+", font=T.FONT_SM_BOLD, width=26, height=24, radius=6,
            command=lambda: self._zoom(1.25), **btn_kw
        )
        self.btn_zin.pack(side="right", padx=2)

        self.btn_zout = T.RoundedButton(
            top_bar, text="−", font=T.FONT_SM_BOLD, width=26, height=24, radius=6,
            command=lambda: self._zoom(0.8), **btn_kw
        )
        self.btn_zout.pack(side="right", padx=2)

        # Nút Xoay góc nhìn 90°
        self.btn_rotate = T.RoundedButton(
            top_bar, text=f"Xoay {self.rotation_angle}°", font=T.FONT_SM_BOLD, padx=8, pady=3, radius=6,
            command=self.rotate_90, **btn_kw
        )
        self.btn_rotate.pack(side="right", padx=2)

        # Checkbox ẩn/hiện đường G0
        self.chk_rapids = ttk.Checkbutton(
            top_bar,
            text="G0",
            variable=self.show_rapids,
            command=self.redraw
        )
        self.chk_rapids.pack(side="right", padx=5)

        # 2. Khung vẽ Canvas mô phỏng CAD (bo tròn ngoài)
        canvas_container = T.RoundedPanel(
            self.body, bg=T.CANVAS_BG, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        canvas_container.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(
            canvas_container.body,
            bg=T.CANVAS_BG,
            highlightthickness=0,
            bd=0,
            cursor="crosshair"
        )
        self.canvas.pack(fill="both", expand=True)

        # Gắn sự kiện chuột tương tác
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_drag_end)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Double-Button-1>", lambda e: self.reset_view())

        # 3. Thanh chân trang hiển thị chi tiết kích thước & thông số gia công
        self.status_bar = tk.Frame(self.body, bg=T.SURFACE)
        self.status_bar.pack(fill="x", pady=(6, 0))

        self.lbl_dims = tk.Label(
            self.status_bar,
            text="Kích thước: 0 x 0 mm  |  Z: 0.0 mm  |  Dài cắt: 0.0 m",
            font=T.FONT_MONO_SM,
            bg=T.SURFACE,
            fg=T.TEXT_MUTED,
            anchor="w"
        )
        self.lbl_dims.pack(side="left")

        self.lbl_hint = tk.Label(
            self.status_bar,
            text="Cuộn: Zoom | Kéo: Pan | Đúp: Vừa",
            font=("Segoe UI", 8, "italic"),
            bg=T.SURFACE,
            fg=T.TEXT_DIM,
            anchor="e"
        )
        self.lbl_hint.pack(side="right")

    # --------------------------------------------------------------------------
    # TẢI VÀ HIỂN THỊ FILE
    # --------------------------------------------------------------------------
    def rotate_90(self):
        """Xoay góc nhìn thêm 90 độ (theo chu kỳ 0° -> 90° -> 180° -> 270° -> 0°)."""
        self.rotation_angle = (self.rotation_angle + 90) % 360
        self.btn_rotate.config(text=f"Xoay {self.rotation_angle}°")
        if self.parsed_data:
            self._update_geometry_cache()
            self._update_dim_labels()
            self.reset_view()

    def _rotate_pt(self, x, y):
        """Xoay tọa độ điểm (x, y) theo góc rotation_angle hiện tại."""
        ang = self.rotation_angle % 360
        if ang == 90:
            return -y, x
        elif ang == 180:
            return -x, -y
        elif ang == 270:
            return y, -x
        return x, y

    def _update_geometry_cache(self):
        """Tính toán kích thước bao và tâm xoay để tối ưu hóa render cực nhanh."""
        if not self.parsed_data:
            return
        cw = self.canvas.winfo_width() or 300
        ch = self.canvas.winfo_height() or 200
        self._cw_half = cw / 2.0
        self._ch_half = ch / 2.0

        min_x, max_x = self.parsed_data["min_x"], self.parsed_data["max_x"]
        min_y, max_y = self.parsed_data["min_y"], self.parsed_data["max_y"]

        corners = [
            self._rotate_pt(min_x, min_y),
            self._rotate_pt(max_x, min_y),
            self._rotate_pt(max_x, max_y),
            self._rotate_pt(min_x, max_y)
        ]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        self._rot_min_x, self._rot_max_x = min(xs), max(xs)
        self._rot_min_y, self._rot_max_y = min(ys), max(ys)
        self._rot_w = max(self._rot_max_x - self._rot_min_x, 10.0)
        self._rot_h = max(self._rot_max_y - self._rot_min_y, 10.0)
        self._cx_real = (self._rot_min_x + self._rot_max_x) / 2.0
        self._cy_real = (self._rot_min_y + self._rot_max_y) / 2.0

    def _update_dim_labels(self):
        """Cập nhật thông số kích thước phôi theo góc nhìn xoay thực tế."""
        if not self.parsed_data:
            return
        w = getattr(self, "_rot_w", self.parsed_data["width"])
        h = getattr(self, "_rot_h", self.parsed_data["height"])
        min_z = self.parsed_data["min_z"]
        max_z = self.parsed_data["max_z"]
        cut_len = self.parsed_data["cut_length_m"]
        orient_txt = "Dọc" if h >= w else "Ngang"
        self.lbl_dims.config(
            text=f"Kích thước ({orient_txt}): {w:,.1f} x {h:,.1f} mm ({self.rotation_angle}°)  |  Độ sâu Z: {min_z:.1f} .. {max_z:.1f} mm  |  Dài dao: {cut_len:,.2f} m"
        )

    def load_file(self, file_path):
        """Nạp tệp G-code và vẽ ngay lên Canvas."""
        p = Path(file_path)
        if not p.exists() or p.is_dir():
            self.clear("Vui lòng chọn một tệp .nc/.tap/.gcode để xem trước.")
            return

        data = GCodeParser.parse_file(p)
        if not data or not data.get("cut_chains"):
            self.clear(f"Không thể phân tích đường dao của '{p.name}'.")
            return

        self.parsed_data = data
        self._update_geometry_cache()

        total_lines = data["total_lines"]
        self.lbl_info.config(
            text=f"{data['file_name']}  ({data['file_size']:,} B, {total_lines:,} dòng)",
            fg=T.TEAL_TEXT
        )
        self._update_dim_labels()
        self.reset_view()

    def clear(self, message="Chưa chọn tệp NC nào."):
        """Xóa canvas và hiển thị thông điệp chờ."""
        self.parsed_data = None
        self.lbl_info.config(text=message, fg=T.TEXT_MUTED)
        self.lbl_dims.config(text="Kích thước: 0 x 0 mm  |  Z: 0.0 mm  |  Dài cắt: 0.0 m")
        self.canvas.delete("all")
        w = self.canvas.winfo_width() or 300
        h = self.canvas.winfo_height() or 200
        self.canvas.create_text(
            w / 2, h / 2,
            text=message,
            fill=T.TEXT_DIM,
            font=("Segoe UI", 9, "italic"),
            tags="placeholder"
        )

    # --------------------------------------------------------------------------
    # TỌA ĐỘ VÀ VẼ CANVAS (HIGH PERFORMANCE RENDERING)
    # --------------------------------------------------------------------------
    def reset_view(self):
        """Căn chỉnh toàn bộ bản vẽ nằm trọn vẹn trong Canvas (Fit View)."""
        if not self.parsed_data:
            return

        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return

        self._update_geometry_cache()

        w = getattr(self, "_rot_w", 10.0)
        h = getattr(self, "_rot_h", 10.0)

        # Padding 40px mỗi bên
        avail_w = max(cw - 80, 20)
        avail_h = max(ch - 80, 20)

        self.scale = min(avail_w / w, avail_h / h)
        self.base_scale = self.scale
        self.offset_x = 0.0
        self.offset_y = 0.0

        self.redraw()

    def _to_pixel(self, x, y):
        """Chuyển đổi tọa độ CNC mm sang pixel Canvas (có hỗ trợ xoay tọa độ)."""
        rx, ry = self._rotate_pt(x, y)
        cw_half = getattr(self, "_cw_half", self.canvas.winfo_width() / 2.0)
        ch_half = getattr(self, "_ch_half", self.canvas.winfo_height() / 2.0)
        cx = getattr(self, "_cx_real", 0.0)
        cy = getattr(self, "_cy_real", 0.0)

        px = cw_half + (rx - cx) * self.scale + self.offset_x
        py = ch_half - (ry - cy) * self.scale + self.offset_y
        return px, py

    def redraw(self):
        """Vẽ lại toàn bộ đường dao với màu sắc chuẩn CAD."""
        self.canvas.delete("all")
        if not self.parsed_data:
            return

        # 1. Vẽ nền tấm ván phôi (Board Bounding Box)
        min_x, max_x = self.parsed_data["min_x"], self.parsed_data["max_x"]
        min_y, max_y = self.parsed_data["min_y"], self.parsed_data["max_y"]
        c1 = self._to_pixel(min_x, min_y)
        c2 = self._to_pixel(max_x, min_y)
        c3 = self._to_pixel(max_x, max_y)
        c4 = self._to_pixel(min_x, max_y)

        self.canvas.create_polygon(
            [c1[0], c1[1], c2[0], c2[1], c3[0], c3[1], c4[0], c4[1]],
            fill=T.SURFACE_2,
            outline=T.BORDER,
            dash=(4, 4),
            width=1,
            tags="bbox"
        )

        # 2. Vẽ gốc tọa độ X0 Y0 (Datum Origin Marker) theo chiều xoay
        ox, oy = self._to_pixel(0.0, 0.0)
        ang = self.rotation_angle % 360
        if ang == 90:
            ax_x, ay_x = 0, -32
            ax_y, ay_y = -32, 0
        elif ang == 180:
            ax_x, ay_x = -32, 0
            ax_y, ay_y = 0, 32
        elif ang == 270:
            ax_x, ay_x = 0, 32
            ax_y, ay_y = 32, 0
        else:
            ax_x, ay_x = 32, 0
            ax_y, ay_y = 0, -32

        # Trục X (Đỏ dịu) và Trục Y (Xanh lá dịu)
        self.canvas.create_line(ox, oy, ox + ax_x, oy + ay_x, fill=T.ERROR_TEXT, width=2, arrow=tk.LAST, tags="axis")
        lx = ox + ax_x + (8 if ax_x > 0 else (-8 if ax_x < 0 else 0))
        ly = oy + ay_x + (8 if ay_x > 0 else (-8 if ay_x < 0 else 0))
        self.canvas.create_text(lx, ly, text="X", fill=T.ERROR_TEXT, font=("Consolas", 8, "bold"), tags="axis")

        self.canvas.create_line(ox, oy, ox + ax_y, oy + ay_y, fill=T.GREEN_TEXT, width=2, arrow=tk.LAST, tags="axis")
        ly_x = ox + ax_y + (8 if ax_y > 0 else (-8 if ax_y < 0 else 0))
        ly_y = oy + ay_y + (8 if ay_y > 0 else (-8 if ay_y < 0 else 0))
        self.canvas.create_text(ly_x, ly_y, text="Y", fill=T.GREEN_TEXT, font=("Consolas", 8, "bold"), tags="axis")

        self.canvas.create_oval(ox - 3, oy - 3, ox + 3, oy + 3, fill=T.TEXT, outline=T.BG, tags="axis")
        self.canvas.create_text(ox + 10, oy + 10, text="0,0", fill=T.TEXT_DIM, font=("Consolas", 8), tags="axis")

        # 3. Vẽ đường chạy dao nhanh G00 (Rapid Travel) - Nét đứt màu cam nhạt
        if self.show_rapids.get():
            for chain in self.parsed_data.get("rapid_chains", []):
                if len(chain) < 2:
                    continue
                coords = []
                for pt in chain:
                    px, py = self._to_pixel(pt[0], pt[1])
                    coords.extend((px, py))
                self.canvas.create_line(
                    coords,
                    fill=T.RAPID_COLOR,
                    dash=(3, 3),
                    width=1,
                    tags="rapid"
                )

        # 4. Vẽ đường dao cắt thật G01, G02, G03 - Màu xanh Cyan sắc nét
        for chain in self.parsed_data.get("cut_chains", []):
            if len(chain) < 2:
                continue
            coords = []
            for pt in chain:
                px, py = self._to_pixel(pt[0], pt[1])
                coords.extend((px, py))
            self.canvas.create_line(
                coords,
                fill=T.TEAL_TEXT,
                width=1.5,
                capstyle=tk.ROUND,
                joinstyle=tk.ROUND,
                tags="cut"
            )

        # 5. Vẽ các điểm mồi khoan (Drill / Plunge Points)
        for dp in self.parsed_data.get("drill_points", []):
            dpx, dpy = self._to_pixel(dp[0], dp[1])
            self.canvas.create_oval(
                dpx - 2.5, dpy - 2.5, dpx + 2.5, dpy + 2.5,
                fill=T.DRILL_FILL,
                outline=T.RED,
                tags="drill"
            )

    # --------------------------------------------------------------------------
    # TƯƠNG TÁC CHUỘT: ZOOM & PAN
    # --------------------------------------------------------------------------
    def _zoom(self, factor):
        """Phóng to hoặc thu nhỏ góc nhìn tâm Canvas."""
        if not self.parsed_data:
            return
        self.scale *= factor
        self.redraw()

    def _on_mousewheel(self, event):
        """Phóng to / thu nhỏ tại đúng vị trí trỏ chuột (tính chuẩn tương đối theo tâm Canvas)."""
        if not self.parsed_data:
            return
        factor = 1.15 if event.delta > 0 else (1.0 / 1.15)
        cw_half = getattr(self, "_cw_half", self.canvas.winfo_width() / 2.0)
        ch_half = getattr(self, "_ch_half", self.canvas.winfo_height() / 2.0)

        rel_x = event.x - cw_half
        rel_y = event.y - ch_half
        self.offset_x = rel_x - factor * (rel_x - self.offset_x)
        self.offset_y = rel_y - factor * (rel_y - self.offset_y)
        self.scale *= factor
        self.redraw()

    def _on_drag_start(self, event):
        self.drag_start = (event.x, event.y)

    def _on_drag(self, event):
        if self.drag_start and self.parsed_data:
            dx = event.x - self.drag_start[0]
            dy = event.y - self.drag_start[1]
            self.offset_x += dx
            self.offset_y += dy
            self.drag_start = (event.x, event.y)
            self.redraw()

    def _on_drag_end(self, event):
        self.drag_start = None

    def _on_resize(self, event=None):
        """Debounce sự kiện đổi kích thước cửa sổ để tránh vẽ lại liên tục gây giật lag."""
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.after(80, self._apply_resize)

    def _apply_resize(self):
        self._resize_job = None
        if self.parsed_data:
            self.reset_view()
        else:
            self.clear()

