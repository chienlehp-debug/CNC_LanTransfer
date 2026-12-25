# -*- coding: utf-8 -*-
"""
Bảng màu ZoneLock (Dark Neutral #121215 + Crimson #B91C2E + Amber #D58A0A),
RoundedPanel dùng 4 góc sprite siêu nhẹ (0 di ảnh khi co kéo),
RoundedButton anti-aliased và tiện ích cửa sổ không viền bo tròn chuẩn ZoneLock.
"""

import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

try:
    from PIL import Image, ImageDraw, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageTk = None
    HAS_PIL = False

APP_VERSION = "v2.0"
DEFAULT_CNC_HOST = "192.168.1.145"

# ==============================================================================
# BẢNG MÀU ZONELOCK (DARK NEUTRAL #121215 + CRIMSON #B91C2E + AMBER #D58A0A)
# ==============================================================================
BG = "#121215"             # Nền chính cửa sổ (khớp ZoneLock outer_bg)
SURFACE = "#17171B"        # Nền khung panel (khớp ZoneLock row_card)
SURFACE_2 = "#1A1A1E"      # Nền bảng Treeview, Log, Input (khớp ZoneLock input_field)
SURFACE_3 = "#232328"      # Nền header bảng, nút phụ (khớp ZoneLock sidebar_card)
SURFACE_HOVER = "#2E2E35"  # Hover nút phụ
BORDER = "#34343C"         # Viền mảnh chuẩn ZoneLock
BORDER_RED = "#6B242D"     # Viền nhấn đỏ trầm

TEXT = "#E8E8EC"           # Chữ chính dịu mắt
TEXT_MUTED = "#9B9BA5"     # Chữ phụ
TEXT_DIM = "#72727C"       # Chú thích phụ

RED = "#B91C2E"            # Đỏ thương hiệu ZoneLock (Chia & Khóa / Nạp CNC)
RED_HOVER = "#CE2538"      # Đỏ hover
RED_PRESS = "#9A1626"      # Đỏ khi nhấn
RED_SOFT_BG = "#28171A"    # Nền đỏ dịu cho nút phụ / cảnh báo
RED_SOFT_HOVER = "#381E23"
RED_SOFT_FG = "#E8A2AA"    # Chữ đỏ nhạt êm mắt
SELECT_BG = "#3F1B21"      # Dòng đang chọn (đồng bộ tông ZoneLock)
SELECT_FG = "#F4F4F5"

GREEN_BG = "#255C45"       # Nút Kết nối dịu mắt
GREEN_ACTIVE = "#2F7256"
GREEN_TEXT = "#6EE7A8"     # Trạng thái đã kết nối

TEAL_BG = "#265564"
TEAL_TEXT = "#6BCBD9"      # Đường dao cắt G01/G02/G03 dịu
AMBER_TEXT = "#E6A23C"     # Cam ấm ZoneLock (Tự do / cảnh báo >21)
ERROR_TEXT = "#E57A84"     # Lỗi / mất kết nối / chữ tác giả

CANVAS_BG = "#141418"      # Nền khung vẽ G-code khớp ZoneLock
CANVAS_GRID = "#1F1F25"
RAPID_COLOR = "#D58A0A"
DRILL_FILL = "#EBD16B"

# Fonts chuẩn Windows
FONT_UI = ("Segoe UI", 9)
FONT_UI_BOLD = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI", 10, "bold")
FONT_BTN_LG = ("Segoe UI", 11, "bold")
FONT_SM = ("Segoe UI", 8)
FONT_SM_BOLD = ("Segoe UI", 8, "bold")
FONT_MONO = ("Consolas", 9)
FONT_MONO_SM = ("Consolas", 8)

# Cache sprite góc bo tròn (chỉ vài chục pixel mỗi góc -> vẽ 0.05ms, KHÔNG di ảnh!)
_CORNER_CACHE: dict[tuple[Any, ...], tuple[Any, Any, Any, Any]] = {}
_IMG_CACHE: dict[tuple[Any, ...], Any] = {}
_MAX_CACHE = 240


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (23, 23, 27)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _shift_hex(hex_color: str, delta: int) -> str:
    r, g, b = _hex_to_rgb(hex_color)
    r = max(0, min(255, r + delta))
    g = max(0, min(255, g + delta))
    b = max(0, min(255, b + delta))
    return f"#{r:02x}{g:02x}{b:02x}"


def _get_corner_sprites(radius: int, fill: str, outer_bg: str, border: Optional[str]) -> Optional[tuple[Any, Any, Any, Any]]:
    """Tạo đúng 1 lần 4 sprite góc (r x r) anti-aliased 4x supersampling cho 9-slice Canvas."""
    if not HAS_PIL or Image is None or ImageDraw is None or ImageTk is None or radius <= 1:
        return None
    key = (radius, fill, outer_bg, border)
    cached = _CORNER_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    d = radius * 2
    sd = d * scale
    img = Image.new("RGB", (sd, sd), _hex_to_rgb(outer_bg))
    draw = ImageDraw.Draw(img)
    if border:
        draw.ellipse([0, 0, sd - 1, sd - 1], fill=_hex_to_rgb(fill), outline=_hex_to_rgb(border), width=scale)
    else:
        draw.ellipse([0, 0, sd - 1, sd - 1], fill=_hex_to_rgb(fill))

    small = img.resize((d, d), Image.Resampling.LANCZOS)
    tl = ImageTk.PhotoImage(small.crop((0, 0, radius, radius)))
    tr = ImageTk.PhotoImage(small.crop((radius, 0, d, radius)))
    bl = ImageTk.PhotoImage(small.crop((0, radius, radius, d)))
    br = ImageTk.PhotoImage(small.crop((radius, radius, d, d)))
    sprites = (tl, tr, bl, br)
    _CORNER_CACHE[key] = sprites
    return sprites


def _make_rounded_photo(
    width: int,
    height: int,
    radius: int,
    fill: str,
    outer_bg: str,
    border: Optional[str] = None,
    border_width: int = 1,
) -> Any:
    """Tạo ảnh nền bo tròn anti-aliased (dùng cho nút bấm kích thước cố định, có cache)."""
    if not HAS_PIL or Image is None or ImageDraw is None or ImageTk is None:
        return None
    w = max(8, width)
    h = max(8, height)
    r = max(0, min(radius, w // 2, h // 2))
    key = (w, h, r, fill, outer_bg, border, border_width)
    cached = _IMG_CACHE.get(key)
    if cached is not None:
        return cached
    if len(_IMG_CACHE) >= _MAX_CACHE:
        _IMG_CACHE.clear()

    scale = 3
    sw, sh, sr = w * scale, h * scale, r * scale
    sbw = max(1, border_width * scale) if border else 0
    img = Image.new("RGB", (sw, sh), _hex_to_rgb(outer_bg))
    draw = ImageDraw.Draw(img)
    if border and border_width > 0:
        draw.rounded_rectangle(
            [0, 0, sw - 1, sh - 1], radius=sr,
            fill=_hex_to_rgb(fill), outline=_hex_to_rgb(border), width=sbw,
        )
    else:
        draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=_hex_to_rgb(fill))

    photo = ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))
    _IMG_CACHE[key] = photo
    return photo


class RoundedPanel(tk.Frame):
    """
    Khung chứa bo tròn 9-slice siêu nhẹ:
    - KHÔNG tạo lại ảnh PIL khi kéo cửa sổ.
    - Cập nhật đồng bộ tức thì (<0.05ms) -> hết hoàn toàn hiện tượng di ảnh/lag khi resize.
    """

    def __init__(
        self,
        master: Any,
        text: str = "",
        bg: str = SURFACE,
        outer_bg: Optional[str] = None,
        border: str = BORDER,
        border_width: int = 1,
        radius: int = 10,
        padx: int = 10,
        pady: int = 8,
        title_fg: str = TEXT,
        title_font: tuple[Any, ...] = FONT_TITLE,
        accent_dot: bool = False,
        accent_top: Optional[str] = None,
        cursor: str = "",
        **kwargs: Any,
    ) -> None:
        if outer_bg is None:
            try:
                outer_bg = str(master.cget("bg"))
            except Exception:
                outer_bg = BG

        super().__init__(master, bg=outer_bg, bd=0, highlightthickness=0, cursor=cursor, **kwargs)
        self._panel_bg = bg
        self._outer_bg = outer_bg
        self._border = border
        self._border_width = border_width
        self._radius = radius
        self._accent_top = accent_top
        self._title_text = text.strip()
        self._last_size = (0, 0)
        self._corners: Optional[tuple[Any, Any, Any, Any]] = None
        self._items_ready = False

        self._bg_canvas = tk.Canvas(
            self, bg=outer_bg, bd=0, highlightthickness=0, relief="flat", cursor=cursor
        )
        self._bg_canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)

        self.body = tk.Frame(self, bg=bg, bd=0, highlightthickness=0, cursor=cursor)
        self.body.pack(fill="both", expand=True, padx=padx, pady=pady)

        self._header_frame: Optional[tk.Frame] = None
        self._title_lbl: Optional[tk.Label] = None
        if self._title_text:
            self._header_frame = tk.Frame(self.body, bg=bg)
            self._header_frame.pack(fill="x", pady=(0, 6))
            if accent_dot:
                dot = tk.Canvas(self._header_frame, width=8, height=8, bg=bg, highlightthickness=0, bd=0)
                dot.create_oval(1, 1, 7, 7, fill=RED, outline="")
                dot.pack(side="left", padx=(0, 6))
            self._title_lbl = tk.Label(
                self._header_frame,
                text=self._title_text,
                font=title_font,
                bg=bg,
                fg=title_fg,
                anchor="w",
            )
            self._title_lbl.pack(side="left", fill="x", expand=True)

        tk.Misc.lower(self._bg_canvas)
        self._bg_canvas.bind("<Configure>", self._on_configure)

    def _init_canvas_items(self) -> None:
        c = self._bg_canvas
        c.delete("all")
        self._corners = _get_corner_sprites(self._radius, self._panel_bg, self._outer_bg, self._border)

        self._fill_h = c.create_rectangle(0, 0, 1, 1, fill=self._panel_bg, outline="")
        self._fill_v = c.create_rectangle(0, 0, 1, 1, fill=self._panel_bg, outline="")
        if self._corners is not None:
            tl, tr, bl, br = self._corners
            self._c_tl = c.create_image(0, 0, image=tl, anchor="nw")
            self._c_tr = c.create_image(0, 0, image=tr, anchor="nw")
            self._c_bl = c.create_image(0, 0, image=bl, anchor="nw")
            self._c_br = c.create_image(0, 0, image=br, anchor="nw")
        else:
            self._c_tl = self._c_tr = self._c_bl = self._c_br = None

        bcol = self._border if self._border else self._panel_bg
        self._l_top = c.create_line(0, 0, 1, 0, fill=self._accent_top or bcol, width=2 if self._accent_top else 1)
        self._l_bot = c.create_line(0, 0, 1, 0, fill=bcol, width=1)
        self._l_lft = c.create_line(0, 0, 0, 1, fill=bcol, width=1)
        self._l_rgt = c.create_line(0, 0, 0, 1, fill=bcol, width=1)
        self._items_ready = True

    def _on_configure(self, event: Any) -> None:
        w, h = event.width, event.height
        if w < 4 or h < 4 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        if not self._items_ready:
            self._init_canvas_items()

        r = max(0, min(self._radius, w // 2, h // 2))
        c = self._bg_canvas
        # 2 hình chữ nhật thân giữa (nhanh tuyệt đối, không cấp phát ảnh)
        c.coords(self._fill_h, 1, r, w - 1, h - r)
        c.coords(self._fill_v, r, 1, w - r, h - 1)
        # 4 sprite góc nhỏ
        if (
            self._corners is not None
            and self._c_tl is not None
            and self._c_tr is not None
            and self._c_bl is not None
            and self._c_br is not None
        ):
            c.coords(self._c_tl, 0, 0)
            c.coords(self._c_tr, w - r, 0)
            c.coords(self._c_bl, 0, h - r)
            c.coords(self._c_br, w - r, h - r)
        # 4 cạnh viền
        top_y = 1 if self._accent_top else 0
        c.coords(self._l_top, r, top_y, w - r, top_y)
        c.coords(self._l_bot, r, h - 1, w - r, h - 1)
        c.coords(self._l_lft, 0, r, 0, h - r)
        c.coords(self._l_rgt, w - 1, r, w - 1, h - r)

    def configure(self, cnf: Any = None, **kwargs: Any) -> Any:
        if "text" in kwargs:
            new_t = str(kwargs.pop("text")).strip()
            self._title_text = new_t
            if self._title_lbl is not None:
                self._title_lbl.config(text=new_t)
        if "border" in kwargs:
            self._border = str(kwargs.pop("border"))
            self._items_ready = False
            self._last_size = (0, 0)
            w, h = self._bg_canvas.winfo_width(), self._bg_canvas.winfo_height()
            if w >= 4 and h >= 4:
                class _E:
                    width = w
                    height = h
                self._on_configure(_E())
        if not cnf and not kwargs:
            return None
        return super().configure(cnf, **kwargs)

    config = configure

    def bind_click(self, handler: Callable[[Any], Any]) -> None:
        for widget in (self, self._bg_canvas, self.body):
            widget.bind("<Button-1>", handler)
        if self._header_frame is not None:
            self._header_frame.bind("<Button-1>", handler)
        if self._title_lbl is not None:
            self._title_lbl.bind("<Button-1>", handler)


class RoundedButton(tk.Canvas):
    """Nút bấm bo tròn anti-aliased hỗ trợ hover, press, disabled, nhiều dòng và API tương thích tk.Button."""

    def __init__(
        self,
        master: Any,
        text: str = "",
        command: Optional[Callable[[], Any]] = None,
        font: tuple[Any, ...] = FONT_UI_BOLD,
        bg: str = SURFACE_3,
        fg: str = TEXT,
        hover_bg: Optional[str] = None,
        active_bg: Optional[str] = None,
        border: Optional[str] = BORDER,
        disabled_bg: str = "#1D1D22",
        disabled_fg: str = "#5E5E67",
        radius: int = 8,
        padx: int = 12,
        pady: int = 5,
        width: Optional[int] = None,
        height: Optional[int] = None,
        state: str = "normal",
        outer_bg: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        if outer_bg is None:
            try:
                outer_bg = str(master.cget("bg"))
            except Exception:
                outer_bg = SURFACE

        self._text = text
        self._command = command
        self._font = font
        self._bg_normal = bg
        self._fg_normal = fg
        self._bg_hover = hover_bg or _shift_hex(bg, 14)
        self._bg_active = active_bg or _shift_hex(bg, -14)
        self._border = border
        self._disabled_bg = disabled_bg
        self._disabled_fg = disabled_fg
        self._radius = radius
        self._padx = padx
        self._pady = pady
        self._state = state
        self._outer_bg = outer_bg
        self._fixed_w = width
        self._fixed_h = height
        self._hovered = False
        self._pressed = False
        self._photo: Any = None

        cw, ch = self._calc_size()
        super().__init__(
            master,
            width=cw,
            height=ch,
            bg=outer_bg,
            bd=0,
            highlightthickness=0,
            takefocus=1,
            cursor="hand2" if state == "normal" else "arrow",
            **kwargs,
        )
        self._btn_w = cw
        self._btn_h = ch
        self._draw()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda e: self._invoke())
        self.bind("<space>", lambda e: self._invoke())

    def _calc_size(self) -> tuple[int, int]:
        import tkinter.font as tkfont
        f = tkfont.Font(font=self._font)
        lines = self._text.splitlines() or [""]
        max_tw = max(f.measure(line) for line in lines)
        line_h = f.metrics("linespace")
        th = line_h * len(lines)
        w = self._fixed_w if self._fixed_w is not None else max_tw + self._padx * 2
        h = self._fixed_h if self._fixed_h is not None else th + self._pady * 2
        return max(26, w), max(24, h)

    def _current_colors(self) -> tuple[str, str, Optional[str]]:
        if self._state == "disabled":
            return self._disabled_bg, self._disabled_fg, BORDER
        if self._pressed:
            return self._bg_active, self._fg_normal, self._border
        if self._hovered:
            return self._bg_hover, self._fg_normal, self._border
        return self._bg_normal, self._fg_normal, self._border

    def _draw(self) -> None:
        self.delete("all")
        fill, fg, border = self._current_colors()
        photo = _make_rounded_photo(self._btn_w, self._btn_h, self._radius, fill, self._outer_bg, border=border, border_width=1)
        if photo is not None:
            self._photo = photo
            self.create_image(0, 0, image=photo, anchor="nw")
        else:
            self.create_rectangle(0, 0, self._btn_w - 1, self._btn_h - 1, fill=fill, outline=border or fill)
        self.create_text(
            self._btn_w / 2,
            self._btn_h / 2,
            text=self._text,
            fill=fg,
            font=self._font,
            justify="center",
        )

    def _on_enter(self, _e: Any) -> None:
        if self._state == "normal":
            self._hovered = True
            self._draw()

    def _on_leave(self, _e: Any) -> None:
        self._hovered = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e: Any) -> None:
        if self._state == "normal":
            self._pressed = True
            self._draw()

    def _on_release(self, event: Any) -> None:
        if self._state == "normal" and self._pressed:
            self._pressed = False
            inside = 0 <= event.x <= self._btn_w and 0 <= event.y <= self._btn_h
            self._draw()
            if inside:
                self._invoke()

    def _invoke(self) -> None:
        if self._state == "normal" and self._command is not None:
            self._command()

    def configure(self, cnf: Any = None, **kwargs: Any) -> Any:
        dirty = False
        resize = False
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
            dirty = True
            resize = True
        if "state" in kwargs:
            self._state = str(kwargs.pop("state"))
            super().configure(cursor="hand2" if self._state == "normal" else "arrow")
            if self._state != "normal":
                self._hovered = False
                self._pressed = False
            dirty = True
        if "bg" in kwargs:
            new_bg = str(kwargs.pop("bg"))
            self._bg_normal = new_bg
            self._bg_hover = _shift_hex(new_bg, 14)
            self._bg_active = _shift_hex(new_bg, -14)
            dirty = True
        if "fg" in kwargs:
            self._fg_normal = str(kwargs.pop("fg"))
            dirty = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "border" in kwargs:
            self._border = kwargs.pop("border")
            dirty = True
        if resize:
            cw, ch = self._calc_size()
            self._btn_w, self._btn_h = cw, ch
            super().configure(width=cw, height=ch)
        if dirty:
            self._draw()
        if cnf or kwargs:
            return super().configure(cnf, **kwargs)
        return None

    config = configure

    def __getitem__(self, key: str) -> Any:
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        if key == "bg":
            return self._bg_normal
        if key == "fg":
            return self._fg_normal
        return super().__getitem__(key)


def button_preset(kind: str = "secondary") -> dict[str, Any]:
    """Trả về bộ màu chuẩn ZoneLock cho RoundedButton."""
    if kind == "primary_red":
        return {
            "bg": RED, "fg": "#F4F4F5", "hover_bg": RED_HOVER, "active_bg": RED_PRESS,
            "border": "#D13B4C", "disabled_bg": "#2B1B1E", "disabled_fg": "#7C5A5F",
        }
    if kind == "red_outline":
        return {
            "bg": RED_SOFT_BG, "fg": RED_SOFT_FG, "hover_bg": RED_SOFT_HOVER, "active_bg": "#221215",
            "border": BORDER_RED, "disabled_bg": "#1D1D22", "disabled_fg": "#5E5E67",
        }
    if kind == "amber":
        return {
            "bg": "#261E11", "fg": "#F0B44C", "hover_bg": "#362A17", "active_bg": "#1D170D",
            "border": "#8A5E12", "disabled_bg": "#1D1D22", "disabled_fg": "#5E5E67",
        }
    if kind == "green":
        return {
            "bg": GREEN_BG, "fg": "#F2F7F4", "hover_bg": GREEN_ACTIVE, "active_bg": "#1D4A37",
            "border": "#367E5F", "disabled_bg": "#1E2824", "disabled_fg": "#566C62",
        }
    if kind == "ghost":
        return {
            "bg": SURFACE, "fg": TEXT_MUTED, "hover_bg": SURFACE_3, "active_bg": SURFACE_2,
            "border": BORDER, "disabled_bg": SURFACE, "disabled_fg": "#595963",
        }
    if kind == "win_close":
        return {
            "bg": SURFACE_2, "fg": TEXT_MUTED, "hover_bg": RED, "active_bg": RED_PRESS,
            "border": BORDER, "disabled_bg": SURFACE_2, "disabled_fg": "#595963",
        }
    return {
        "bg": SURFACE_3, "fg": TEXT, "hover_bg": SURFACE_HOVER, "active_bg": SURFACE_2,
        "border": BORDER, "disabled_bg": "#1D1D22", "disabled_fg": "#5E5E67",
    }


def apply_ttk_theme(style: ttk.Style) -> None:
    """Áp dụng theme ttk 'clam' đồng bộ ZoneLock."""
    style.theme_use("clam")

    style.configure(".", background=SURFACE, foreground=TEXT, fieldbackground=SURFACE_2, font=FONT_UI)
    style.configure(
        "Treeview",
        background=SURFACE_2,
        fieldbackground=SURFACE_2,
        foreground=TEXT,
        bordercolor=SURFACE_2,
        lightcolor=SURFACE_2,
        darkcolor=SURFACE_2,
        borderwidth=0,
        rowheight=26,
        font=FONT_UI,
    )
    style.configure(
        "Treeview.Heading",
        background=SURFACE_3,
        foreground=TEXT_MUTED,
        bordercolor=BORDER,
        lightcolor=SURFACE_3,
        darkcolor=SURFACE_3,
        relief="flat",
        font=FONT_UI_BOLD,
        padding=(7, 5),
    )
    style.map("Treeview.Heading", background=[("active", SURFACE_HOVER)], foreground=[("active", TEXT)])
    style.map("Treeview", background=[("selected", SELECT_BG)], foreground=[("selected", SELECT_FG)])

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(2, 2, 2, 0))
    style.configure(
        "TNotebook.Tab",
        background=SURFACE_3,
        foreground=TEXT_MUTED,
        bordercolor=BORDER,
        padding=(12, 5),
        font=FONT_UI_BOLD,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", SURFACE), ("active", SURFACE_HOVER)],
        foreground=[("selected", TEXT), ("active", TEXT)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=SURFACE_2,
        background=SURFACE_3,
        foreground=TEXT,
        arrowcolor=TEXT_MUTED,
        bordercolor=BORDER,
        lightcolor=SURFACE_2,
        darkcolor=SURFACE_2,
        selectbackground=SELECT_BG,
        selectforeground=SELECT_FG,
        padding=(6, 4),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", SURFACE_2), ("focus", SURFACE_2)],
        foreground=[("readonly", TEXT), ("disabled", TEXT_DIM)],
        background=[("active", SURFACE_HOVER)],
        bordercolor=[("focus", BORDER_RED)],
        arrowcolor=[("active", RED_SOFT_FG)],
    )

    style.configure(
        "Vertical.TScrollbar",
        background=SURFACE_3,
        troughcolor=SURFACE_2,
        bordercolor=SURFACE_2,
        arrowcolor=TEXT_MUTED,
        relief="flat",
        width=11,
    )
    style.map("Vertical.TScrollbar", background=[("active", "#464C5A"), ("pressed", RED)])

    style.configure(
        "TCheckbutton",
        background=SURFACE,
        foreground=TEXT_MUTED,
        indicatorbackground=SURFACE_2,
        indicatorcolor=SURFACE_2,
        font=FONT_SM_BOLD,
    )
    style.map(
        "TCheckbutton",
        background=[("active", SURFACE)],
        foreground=[("active", TEXT)],
        indicatorcolor=[("selected", RED)],
    )

    style.configure(
        "Red.Horizontal.TProgressbar",
        troughcolor=SURFACE_2,
        background=RED,
        bordercolor=SURFACE_2,
        lightcolor=RED,
        darkcolor=RED,
        thickness=9,
    )


# ==============================================================================
# TIỆN ÍCH CỬA SỔ KHÔNG VIỀN BO TRÒN KIỂU ZONELOCK (WIN32)
# ==============================================================================
def get_hwnd(window: Any) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes
    try:
        window.update_idletasks()
        return int(ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id())
    except Exception:
        return 0


def setup_frameless_taskbar(window: Any) -> int:
    """Đảm bảo cửa sổ overrideredirect vẫn hiển thị trên Taskbar, Alt+Tab và hỗ trợ thu nhỏ."""
    if sys.platform != "win32":
        return 0
    import ctypes
    hwnd = get_hwnd(window)
    if not hwnd:
        return 0
    try:
        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        GWL_STYLE = -16
        WS_MINIMIZEBOX = 0x00020000
        ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        st = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_STYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_STYLE, st | WS_MINIMIZEBOX)
    except Exception:
        pass
    return hwnd


def set_window_round_corners(hwnd: int, width: int, height: int, radius: int = 14, enabled: bool = True) -> None:
    """Bo tròn góc thật của cửa sổ trên Windows 10/11 bằng Win32 Region (xóa object nếu lỗi)."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    try:
        if enabled and width > 20 and height > 20:
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2)
            if rgn:
                res = ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)
                if res == 0:
                    ctypes.windll.gdi32.DeleteObject(rgn)
        else:
            ctypes.windll.user32.SetWindowRgn(hwnd, 0, True)
    except Exception:
        pass


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Lấy phạm vi toàn bộ màn hình ảo (hỗ trợ đa màn hình)."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    import ctypes
    u = ctypes.windll.user32
    vx = int(u.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    vy = int(u.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    vw = int(u.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    vh = int(u.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    if vw <= 0 or vh <= 0:
        return (0, 0, int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1)))
    return (vx, vy, vw, vh)


def move_window_fast(hwnd: int, x: int, y: int) -> None:
    """Di chuyển cửa sổ mượt, an toàn tuyệt đối (không dùng WM_NCLBUTTONDOWN gây mất cửa sổ)."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    # SWP_NOSIZE(0x1) | SWP_NOZORDER(0x4) | SWP_NOACTIVATE(0x10) = 0x0015
    ctypes.windll.user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0015)


def resize_window_fast(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    """Đổi kích thước cửa sổ mượt không xóa ảnh đệm (SWP_NOZORDER | SWP_NOACTIVATE)."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    ctypes.windll.user32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0014)


def minimize_window(hwnd: int) -> None:
    """Thu nhỏ cửa sổ overrideredirect xuống Taskbar."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    try:
        ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
    except Exception:
        pass


def get_work_area() -> tuple[int, int, int, int]:
    """Lấy vùng làm việc của màn hình chính (trừ Taskbar)."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1040)
    import ctypes
    import ctypes.wintypes as wt
    rect = wt.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def apply_dark_titlebar(window: Any) -> None:
    """Bật thanh tiêu đề tối cho các hộp thoại con (Toplevel)."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        hwnd = get_hwnd(window)
        if not hwnd:
            return
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
        caption_color = ctypes.c_int(0x00151212)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color)
        )
    except Exception:
        pass
