# -*- coding: utf-8 -*-
"""
G-Code Toolpath Viewer: Xem trước & kiểm tra đường dao cắt máy CNC gỗ công nghiệp (Nesting).
- Đọc cú pháp G-Code (.nc, .tap, .gcode, .txt): G00/G01/G02/G03 (I/J và R), G90/G91, T, F.
- Phân tích & mô phỏng đường dao chạy (Play/Pause, thanh trượt tiến độ, tốc độ, mũi tên hướng, điểm đầu/cuối).
- Tô màu theo độ sâu Z, theo dao (T1/T2...), hoặc đơn sắc; cảnh báo đỏ trực tiếp đoạn lỗi.
- Tự nhận diện độ dày ván (comment / tên file / ước tính từ Z) & chế độ gốc Z0 (Tự động / Mặt ván / Mặt bàn).
- Cảnh báo dao chạy cao hơn độ dày ván (cắt hụt trên không), G00 thấp hơn mặt ván, hoặc cắt quá sâu lẹm bàn.
- Mặt cắt ngang 2D (Side View Z) trực quan hiển thị tấm ván, các cao độ cắt và Z an toàn.
"""

import bisect
import hashlib
import math
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
import tkinter as tk
from tkinter import ttk

from . import theme as T


STANDARD_THICKNESSES = (3.0, 5.0, 6.0, 7.0, 8.0, 9.0, 12.0, 15.0, 17.0, 17.5, 18.0, 20.0, 22.0, 25.0, 30.0, 36.0)
TOOL_PALETTE = (
    "#6BCBD9",  # Cyan
    "#E6A23C",  # Amber
    "#A78BFA",  # Violet
    "#6EE7A8",  # Emerald
    "#F472B6",  # Pink
    "#60A5FA",  # Blue
    "#FACC15",  # Yellow
    "#FB923C",  # Orange
)

# Color tokens for Z-depth rendering & errors
COLOR_CUT_ABOVE = "#FF5A65"      # Đỏ tươi: cắt cao hơn mặt ván / độ dày ván!
COLOR_CUT_DEEP = "#FF7A45"       # Đỏ cam: ăn sâu lẹm bàn hút
COLOR_CUT_THROUGH = "#6EE7A8"    # Xanh ngọc: cắt đứt xuyên ván
COLOR_CUT_MID = "#6BCBD9"        # Cyan: cắt sâu trung bình / khoan
COLOR_CUT_SHALLOW = "#E6A23C"    # Vàng cam: phay rãnh nông / soi huỳnh
COLOR_DIM_FUTURE = "#3A3A44"     # Đường chưa chạy tới khi mô phỏng
COLOR_START = "#22C55E"          # Điểm bắt đầu
COLOR_END = "#EF4444"            # Điểm kết thúc


class GCodeParser:
    DANGER_CODES = ("CUT_ABOVE_BOARD", "CUT_ABOVE_THICKNESS", "CUT_TOO_DEEP")
    CUSTOM_THICKNESS_KEYWORDS: list[dict[str, Any]] = []
    DEFAULT_FALLBACK_THICKNESS: Optional[float] = None
    _RE_COORD = re.compile(r'([XYZIJRFGTxyzijrfgt])\s*(-?\d+(?:\.\d*)?)')

    @classmethod
    def set_default_thickness(cls, val):
        """Đặt độ dày mặc định khi tên file không khớp bất kỳ keyword nào (None = tự dò)."""
        if val is None or str(val).strip() == "":
            cls.DEFAULT_FALLBACK_THICKNESS = None
            return
        try:
            f = float(str(val).replace(",", "."))
            cls.DEFAULT_FALLBACK_THICKNESS = f if 0.5 <= f <= 100.0 else None
        except (TypeError, ValueError):
            cls.DEFAULT_FALLBACK_THICKNESS = None

    @classmethod
    def set_thickness_keywords(cls, rules):
        """Cập nhật danh sách từ khóa nhận biết độ dày ván từ tên file."""
        cleaned = []
        for item in rules or []:
            if not isinstance(item, dict):
                continue
            kw = str(item.get("keyword", "")).strip()
            try:
                thk = float(str(item.get("thickness", "")).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if kw and 0.5 <= thk <= 100.0:
                cleaned.append({"keyword": kw, "thickness": thk})
        # Sắp xếp ưu tiên từ khóa dài nhất trước để tránh khớp nhầm từ khóa ngắn
        cleaned.sort(key=lambda r: len(r["keyword"]), reverse=True)
        cls.CUSTOM_THICKNESS_KEYWORDS = cleaned

    @staticmethod
    def _fold_text(text: str) -> str:
        s = str(text or "").replace("đ", "d").replace("Đ", "D")
        s = unicodedata.normalize("NFD", s)
        return "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()

    @classmethod
    def _extract_keyword_thickness(cls, file_name, rules=None):
        """Khớp từ khóa trong tên file (không phân biệt hoa/thường & dấu tiếng Việt)."""
        active_rules = cls.CUSTOM_THICKNESS_KEYWORDS if rules is None else rules
        if not active_rules:
            return None, ""
        folded_name = cls._fold_text(file_name)
        best_match = None
        for r in active_rules:
            kw = str(r.get("keyword", "")).strip()
            if not kw:
                continue
            folded_kw = cls._fold_text(kw)
            if folded_kw and folded_kw in folded_name:
                if best_match is None or len(folded_kw) > len(best_match[2]):
                    best_match = (float(r["thickness"]), kw, folded_kw)
        if best_match is not None:
            return best_match[0], best_match[1]
        return None, ""

    @classmethod
    def get_z_danger_codes(cls, analysis) -> list[str]:
        """Trả về danh sách mã lỗi nguy hiểm (dao chưa chạm mặt ván hoặc đâm xuống mặt bàn)."""
        if not analysis:
            return []
        return [
            w["code"] for w in analysis.get("warnings", [])
            if w.get("code") in cls.DANGER_CODES
        ]

    @classmethod
    def check_file_z_danger(cls, file_path) -> tuple[bool, list[str]]:
        """Kiểm tra nhanh 1 tệp G-code có lỗi cao hơn ván hoặc ăn sâu xuống bàn hút không."""
        try:
            data = cls.parse_file(file_path)
            if not data:
                return False, []
            codes = cls.get_z_danger_codes(data.get("analysis"))
            return bool(codes), codes
        except Exception:
            return False, []
    _RE_COMMENT_THK = re.compile(
        r'(?:THICKNESS|THK|BOARD\s*THK|PANEL\s*THK|MAT(?:ERIAL)?\s*THK|DO\s*DAY(?:\s*VAN)?|DAY\s*VAN|V[AÁ]N)'
        r'\s*[:=]\s*(\d{1,2}(?:\.\d{1,2})?)\s*(?:mm)?',
        re.IGNORECASE,
    )
    _RE_FILENAME_THK = re.compile(r'(?<![\d.])(\d{1,2}(?:\.\d{1,2})?)\s*mm(?![a-zA-Z])', re.IGNORECASE)

    @classmethod
    def _extract_comment_thickness(cls, lines):
        """Tìm độ dày ván trong comment đầu file (nếu post-processor có ghi)."""
        for line in lines[:80]:
            s = line.strip()
            if not s:
                continue
            comment_parts = []
            if ";" in s:
                comment_parts.append(s.split(";", 1)[1])
            for m_paren in re.findall(r'\(([^)]*)\)', s):
                comment_parts.append(m_paren)
            for c_txt in comment_parts:
                m = cls._RE_COMMENT_THK.search(c_txt)
                if m:
                    val = float(m.group(1))
                    if 2.0 <= val <= 60.0:
                        return val
        return None

    @classmethod
    def _extract_filename_thickness(cls, file_name):
        """Tìm độ dày ván theo quy ước tên file xưởng (VD: 001_KL_608_17.5MM_1TRUOC.nc)."""
        matches = cls._RE_FILENAME_THK.findall(str(file_name))
        for raw in reversed(matches):
            try:
                val = float(raw)
                if 2.0 <= val <= 60.0:
                    return val
            except ValueError:
                continue
        return None

    @classmethod
    def _estimate_thickness_from_depth(cls, cut_depth):
        """Ước tính độ dày ván gần nhất từ độ sâu cắt (khi tên file/comment không ghi)."""
        if cut_depth <= 0.1:
            return None
        best = min(STANDARD_THICKNESSES, key=lambda t: abs(t - cut_depth))
        if abs(best - cut_depth) <= 1.2:
            return best
        return round(cut_depth * 2.0) / 2.0

    @classmethod
    def parse_file(cls, file_path):
        """Phân tích tệp G-code và trích xuất đầy đủ đường dao, Z, dao T, tốc độ F, cảnh báo."""
        p = Path(file_path)
        if not p.exists() or not p.is_file():
            return None

        raw_bytes = p.read_bytes()
        if not raw_bytes:
            return None
        file_hash = hashlib.sha256(raw_bytes).hexdigest()[:6]
        stat = p.stat()
        file_mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y/%m/%d %H:%M:%S")

        content = None
        for enc in ("utf-8", "cp1258", "latin1", "cp1252"):
            try:
                content = raw_bytes.decode(enc, errors="ignore")
                break
            except Exception:
                continue
        if not content:
            return None

        lines = content.splitlines()
        comment_thk = cls._extract_comment_thickness(lines)
        filename_thk = cls._extract_filename_thickness(p.name)
        keyword_thk, keyword_matched = cls._extract_keyword_thickness(p.name)

        cur_x, cur_y, cur_z = 0.0, 0.0, 0.0
        z_initialized = False
        first_z_seg_idx = None
        motion = "G00"
        abs_mode = True
        cur_tool = "T0"
        cur_feed = 0.0

        cut_chains = []
        rapid_chains = []
        drill_points = []
        # Segment tuple: (x1, y1, z1, x2, y2, z2, motion, tool, feed, line_no)
        segments = []
        tools_seen = []
        flat_z_counts: dict[float, int] = {}
        ramp_z_set = set()

        min_x, max_x = float("inf"), float("-inf")
        min_y, max_y = float("inf"), float("-inf")
        min_z, max_z = float("inf"), float("-inf")

        min_cut_z, max_cut_z = float("inf"), float("-inf")
        rapid_z_min, rapid_z_max = float("inf"), float("-inf")
        has_cut_xy = False

        total_cut_len = 0.0
        total_rapid_len = 0.0
        est_time_sec = 0.0

        cur_cut_chain = []
        cur_rapid_chain = []
        coord_finder = cls._RE_COORD.findall

        for line_no, line in enumerate(lines, start=1):
            s = line.strip()
            if not s or s[0] in (";", "("):
                continue
            clean = s.split(";", 1)[0]
            clean = re.sub(r'\([^)]*\)', '', clean).strip()
            if not clean:
                continue

            matches = coord_finder(clean)
            if not matches:
                continue

            dx_val = dy_val = dz_val = None
            i_val = j_val = r_val = None
            has_pos = False
            new_motion = None

            for letter, val_str in matches:
                c = letter.upper()
                try:
                    num = float(val_str)
                except ValueError:
                    continue
                if c == "X":
                    dx_val = num
                    has_pos = True
                elif c == "Y":
                    dy_val = num
                    has_pos = True
                elif c == "Z":
                    dz_val = num
                    has_pos = True
                elif c == "I":
                    i_val = num
                elif c == "J":
                    j_val = num
                elif c == "R":
                    r_val = num
                elif c == "F":
                    if num > 0:
                        cur_feed = num
                elif c == "T":
                    t_label = f"T{int(num)}"
                    cur_tool = t_label
                    if t_label not in tools_seen:
                        tools_seen.append(t_label)
                elif c == "G":
                    g_code = int(num)
                    if g_code in (0, 1, 2, 3):
                        new_motion = f"G0{g_code}"
                    elif g_code == 90:
                        abs_mode = True
                    elif g_code == 91:
                        abs_mode = False

            if new_motion is not None and new_motion != motion:
                motion = new_motion
                if cur_cut_chain and len(cur_cut_chain) >= 2:
                    cut_chains.append(cur_cut_chain)
                cur_cut_chain = []
                if cur_rapid_chain and len(cur_rapid_chain) >= 2:
                    rapid_chains.append(cur_rapid_chain)
                cur_rapid_chain = []

            if not has_pos and i_val is None and j_val is None and r_val is None:
                continue

            nx = (dx_val if abs_mode else cur_x + dx_val) if dx_val is not None else cur_x
            ny = (dy_val if abs_mode else cur_y + dy_val) if dy_val is not None else cur_y
            if dz_val is not None:
                nz = dz_val if (abs_mode or not z_initialized) else cur_z + dz_val
                if not z_initialized:
                    # Tránh giả định dao bắt đầu chôn ở Z=0 trước lệnh Z đầu tiên
                    cur_z = nz
                    z_initialized = True
                    if first_z_seg_idx is None:
                        first_z_seg_idx = len(segments)
            else:
                nz = cur_z

            min_x = min(min_x, nx)
            max_x = max(max_x, nx)
            min_y = min(min_y, ny)
            max_y = max(max_y, ny)
            min_z = min(min_z, nz)
            max_z = max(max_z, nz)

            dist_2d = math.hypot(nx - cur_x, ny - cur_y)
            dist_3d = math.sqrt((nx - cur_x) ** 2 + (ny - cur_y) ** 2 + (nz - cur_z) ** 2)

            if motion == "G01":
                if not cur_cut_chain:
                    cur_cut_chain.append((cur_x, cur_y))
                cur_cut_chain.append((nx, ny))
                total_cut_len += dist_2d
                est_time_sec += (dist_3d / (cur_feed if cur_feed > 0 else 4000.0)) * 60.0

                min_cut_z = min(min_cut_z, nz)
                max_cut_z = max(max_cut_z, nz)
                if dist_2d >= 0.01:
                    has_cut_xy = True
                    # Chỉ gom vào cao độ cắt thật khi chạy phẳng (không gom từng nấc dốc ramp/xoắn ốc!)
                    if abs(nz - cur_z) < 0.05:
                        z_key = round(nz, 1)
                        flat_z_counts[z_key] = flat_z_counts.get(z_key, 0) + 1
                    else:
                        ramp_z_set.add(round(nz, 1))
                elif nz < cur_z:
                    drill_points.append((nx, ny, nz))
                    z_key = round(nz, 1)
                    flat_z_counts[z_key] = flat_z_counts.get(z_key, 0) + 1

                segments.append((cur_x, cur_y, cur_z, nx, ny, nz, motion, cur_tool, cur_feed, line_no))

            elif motion in ("G02", "G03") and (i_val is not None or j_val is not None or r_val is not None):
                is_cw = motion == "G02"
                if i_val is not None or j_val is not None:
                    pts = cls._interpolate_arc(
                        cur_x, cur_y, nx, ny,
                        i_val if i_val is not None else 0.0,
                        j_val if j_val is not None else 0.0,
                        is_cw=is_cw,
                    )
                else:
                    pts = cls._interpolate_arc_r(cur_x, cur_y, nx, ny, r_val, is_cw=is_cw)

                if not cur_cut_chain:
                    cur_cut_chain.append((cur_x, cur_y))
                px, py, pz = cur_x, cur_y, cur_z
                n_pts = max(1, len(pts))
                arc_len = 0.0
                for idx, pt in enumerate(pts, start=1):
                    tz = cur_z + (nz - cur_z) * (idx / n_pts)
                    cur_cut_chain.append(pt)
                    step_d = math.hypot(pt[0] - px, pt[1] - py)
                    arc_len += step_d
                    segments.append((px, py, pz, pt[0], pt[1], tz, motion, cur_tool, cur_feed, line_no))
                    px, py, pz = pt[0], pt[1], tz

                total_cut_len += arc_len
                est_time_sec += (arc_len / (cur_feed if cur_feed > 0 else 4000.0)) * 60.0
                min_cut_z = min(min_cut_z, cur_z, nz)
                max_cut_z = max(max_cut_z, cur_z, nz)
                if arc_len >= 0.01:
                    has_cut_xy = True
                    # Chỉ ghi nhận cung cắt phẳng Z cố định (bỏ qua cung xoắn ốc lead-in)
                    if abs(nz - cur_z) < 0.05:
                        z_key = round(nz, 1)
                        flat_z_counts[z_key] = flat_z_counts.get(z_key, 0) + 1
                    else:
                        ramp_z_set.add(round(nz, 1))

            else:
                # G00: Chạy dao nhanh
                if not cur_rapid_chain:
                    cur_rapid_chain.append((cur_x, cur_y))
                cur_rapid_chain.append((nx, ny))
                total_rapid_len += dist_2d
                est_time_sec += (dist_3d / 15000.0) * 60.0
                rapid_z_min = min(rapid_z_min, nz)
                rapid_z_max = max(rapid_z_max, nz)
                segments.append((cur_x, cur_y, cur_z, nx, ny, nz, "G00", cur_tool, cur_feed, line_no))

            cur_x, cur_y, cur_z = nx, ny, nz

        if cur_cut_chain and len(cur_cut_chain) >= 2:
            cut_chains.append(cur_cut_chain)
        if cur_rapid_chain and len(cur_rapid_chain) >= 2:
            rapid_chains.append(cur_rapid_chain)

        if min_x == float("inf"):
            min_x = max_x = min_y = max_y = min_z = max_z = 0.0
        if min_cut_z == float("inf"):
            min_cut_z = max_cut_z = 0.0
        if rapid_z_min == float("inf"):
            rapid_z_min = rapid_z_max = max_z

        if not tools_seen:
            tools_seen = [cur_tool]

        # Gom cụm các cao độ phẳng thực tế (khử trùng trong 0.2mm để cột Z không bị nát hàng chục vạch)
        raw_levels = flat_z_counts if flat_z_counts else {round(z, 1): 1 for z in (min_cut_z, max_cut_z)}
        clustered_levels = []
        for zv in sorted(raw_levels.keys()):
            if clustered_levels and abs(zv - clustered_levels[-1][0]) <= 0.2:
                prev_z, prev_c = clustered_levels[-1]
                new_c = prev_c + raw_levels[zv]
                # Giữ mức Z xuất hiện nhiều hơn trong cụm
                chosen_z = zv if raw_levels[zv] > prev_c else prev_z
                clustered_levels[-1] = (chosen_z, new_c)
            else:
                clustered_levels.append((zv, raw_levels[zv]))
        # Nếu file vẫn có quá nhiều cao độ (VD phay 3D), giữ tối đa 12 mức quan trọng nhất (luôn giữ min/max)
        if len(clustered_levels) > 12:
            keep = {clustered_levels[0][0], clustered_levels[-1][0]}
            top_by_freq = sorted(clustered_levels[1:-1], key=lambda it: it[1], reverse=True)[:10]
            keep.update(it[0] for it in top_by_freq)
            clean_cut_z_levels = sorted(keep)
        else:
            clean_cut_z_levels = [it[0] for it in clustered_levels]

        data = {
            "file_name": p.name,
            "file_path": str(p),
            "file_size": stat.st_size,
            "file_mtime": file_mtime,
            "file_hash": file_hash,
            "cut_chains": cut_chains,
            "rapid_chains": rapid_chains,
            "drill_points": drill_points,
            "segments": segments,
            "tools": tools_seen,
            "cut_z_levels": clean_cut_z_levels,
            "has_cut_xy": has_cut_xy,
            "min_x": min_x, "max_x": max_x,
            "min_y": min_y, "max_y": max_y,
            "min_z": min_z, "max_z": max_z,
            "min_cut_z": min_cut_z, "max_cut_z": max_cut_z,
            "rapid_z_min": rapid_z_min, "rapid_z_max": rapid_z_max,
            "first_z_seg_idx": first_z_seg_idx if first_z_seg_idx is not None else 0,
            "comment_thickness": comment_thk,
            "filename_thickness": filename_thk,
            "keyword_thickness": keyword_thk,
            "keyword_matched": keyword_matched,
            "width": max_x - min_x,
            "height": max_y - min_y,
            "cut_length_m": total_cut_len / 1000.0,
            "rapid_length_m": total_rapid_len / 1000.0,
            "est_time_sec": est_time_sec,
            "total_lines": len(lines),
        }
        data["analysis"] = cls.analyze_z_and_thickness(data, datum_mode="auto", manual_thickness=None)
        return data

    @classmethod
    def analyze_z_and_thickness(cls, data, datum_mode="auto", manual_thickness=None):
        """Phân tích độ dày ván, gốc tọa độ Z0, cảnh báo an toàn & danh sách đoạn lỗi."""
        min_cut_z = data.get("min_cut_z", 0.0)
        max_cut_z = data.get("max_cut_z", 0.0)
        rapid_z_max = data.get("rapid_z_max", data.get("max_z", 0.0))
        segments = data.get("segments", [])

        # 1. Xác định gốc Z0 ('top' = mặt ván, 'bottom' = mặt bàn hút)
        if datum_mode in ("top", "bottom"):
            datum = datum_mode
        else:
            datum = "top" if min_cut_z < -0.05 else "bottom"

        # 2. Xác định độ dày ván theo ưu tiên: thủ công -> keyword tùy chỉnh -> mặc định (nếu đặt) -> comment -> tên file -> ước tính từ Z
        thickness = None
        thickness_source = "unknown"
        kw_thk = data.get("keyword_thickness")
        kw_name = data.get("keyword_matched", "")
        if kw_thk is None and data.get("file_name"):
            kw_thk, kw_name = cls._extract_keyword_thickness(data["file_name"])
        if manual_thickness is not None and manual_thickness > 0:
            thickness = float(manual_thickness)
            thickness_source = "nhập tay"
        elif kw_thk is not None:
            thickness = float(kw_thk)
            thickness_source = f"keyword: {kw_name}"
        elif cls.DEFAULT_FALLBACK_THICKNESS is not None:
            thickness = float(cls.DEFAULT_FALLBACK_THICKNESS)
            thickness_source = "mặc định"
        elif data.get("comment_thickness") is not None:
            thickness = float(data["comment_thickness"])
            thickness_source = "trong G-code"
        elif data.get("filename_thickness") is not None:
            thickness = float(data["filename_thickness"])
            thickness_source = "tên file"
        else:
            depth_hint = abs(min_cut_z) if datum == "top" else max_cut_z
            est = cls._estimate_thickness_from_depth(depth_hint)
            if est is not None:
                thickness = est
                thickness_source = "ước tính Z"

        # 3. Quét từng đoạn để phát hiện đoạn dao cắt CAO HƠN ván / G00 thấp hơn ván
        above_board_indices = set()
        rapid_low_indices = set()
        deep_cut_indices = set()
        max_above_z = None
        min_low_rapid_z = None
        cut_xy_min_z = None
        cut_xy_max_z = None

        first_z_seg_idx = data.get("first_z_seg_idx", 0)
        tol = 0.05
        for idx, seg in enumerate(segments):
            x1, y1, z1, x2, y2, z2, motion, _tool, _feed, _ln = seg
            dist_2d = math.hypot(x2 - x1, y2 - y1)

            if motion in ("G01", "G02", "G03"):
                if dist_2d >= 0.01:
                    s_min = min(z1, z2)
                    s_max = max(z1, z2)
                    cut_xy_min_z = s_min if cut_xy_min_z is None else min(cut_xy_min_z, s_min)
                    cut_xy_max_z = s_max if cut_xy_max_z is None else max(cut_xy_max_z, s_max)

                    if datum == "top":
                        # Cả 2 đầu đoạn cắt XY đều nằm hẳn trên mặt ván (bỏ qua đoạn lao dao thẳng đứng)
                        if z1 > tol and z2 > tol:
                            above_board_indices.add(idx)
                            max_above_z = s_max if max_above_z is None else max(max_above_z, s_max)
                        if thickness is not None and s_min < -(thickness + 1.0):
                            deep_cut_indices.add(idx)
                    else:
                        # Gốc Z0 ở mặt bàn hút: mặt trên ván ở Z = +thickness
                        if thickness is not None and z1 > thickness + tol and z2 > thickness + tol:
                            above_board_indices.add(idx)
                            max_above_z = s_max if max_above_z is None else max(max_above_z, s_max)
                        if s_min < -1.0:
                            deep_cut_indices.add(idx)
            elif motion == "G00" and dist_2d >= 0.5 and idx >= first_z_seg_idx:
                # Chỉ cảnh báo G00 khi chạy ngang hoặc hạ xuống thấp hơn mặt ván (bỏ qua nhấc dao lên Z an toàn)
                s_min = min(z1, z2)
                is_retracting_up = (z2 - z1) > 0.5
                if is_retracting_up:
                    continue
                if datum == "top":
                    if s_min <= tol:
                        rapid_low_indices.add(idx)
                        min_low_rapid_z = s_min if min_low_rapid_z is None else min(min_low_rapid_z, s_min)
                else:
                    if thickness is not None and s_min <= thickness + tol:
                        rapid_low_indices.add(idx)
                        min_low_rapid_z = s_min if min_low_rapid_z is None else min(min_low_rapid_z, s_min)

        # 4. Tạo danh sách cảnh báo rõ ràng cho thợ vận hành
        warnings = []
        if datum == "top":
            max_depth = abs(min_cut_z) if min_cut_z < 0 else 0.0
            if above_board_indices:
                thk_note = f" (ván {thickness:g} mm)" if thickness is not None else ""
                warnings.append({
                    "level": "error",
                    "code": "CUT_ABOVE_BOARD",
                    "message": (
                        f"⚠ CẢNH BÁO: Dao cắt đang chạy CAO HƠN mặt ván{thk_note}! "
                        f"Có {len(above_board_indices)} đoạn ở Z = +{max_above_z:.2f} mm (> 0 mm — cắt hụt trên không)."
                    ),
                })
            if rapid_low_indices:
                warnings.append({
                    "level": "warn",
                    "code": "RAPID_IN_BOARD",
                    "message": (
                        f"⚠ Dao chạy nhanh G00 đang thấp hơn/chạm mặt ván "
                        f"(Z = {min_low_rapid_z:.2f} mm ≤ 0 mm — nguy cơ cày mặt ván)."
                    ),
                })
            if thickness is not None and max_depth > thickness + 1.0:
                warnings.append({
                    "level": "warn",
                    "code": "CUT_TOO_DEEP",
                    "message": (
                        f"⚠ Cắt sâu {max_depth:.2f} mm > độ dày ván {thickness:g} mm "
                        f"(lẹm bàn hút +{max_depth - thickness:.2f} mm)."
                    ),
                })
            elif thickness is not None and 0.0 < max_depth < thickness - 0.5:
                warnings.append({
                    "level": "info",
                    "code": "SHALLOW_CUT",
                    "message": f"Cắt sâu nhất {max_depth:.2f} mm < ván {thickness:g} mm (phay rãnh / khoan mặt).",
                })
        else:
            # datum == "bottom" (Z0 ở mặt bàn hút)
            max_depth = (thickness - min_cut_z) if thickness is not None else 0.0
            if thickness is not None and above_board_indices:
                warnings.append({
                    "level": "error",
                    "code": "CUT_ABOVE_THICKNESS",
                    "message": (
                        f"⚠ CẢNH BÁO: Dao cắt đang chạy CAO HƠN độ dày ván! "
                        f"Z cắt = +{max_above_z:.2f} mm > ván {thickness:g} mm "
                        f"(cao hơn mặt ván +{max_above_z - thickness:.2f} mm — kiểm tra lại độ dày / gốc Z0)."
                    ),
                })
            if thickness is not None and rapid_low_indices:
                warnings.append({
                    "level": "warn",
                    "code": "RAPID_IN_BOARD",
                    "message": (
                        f"⚠ Dao chạy nhanh G00 thấp hơn độ dày ván "
                        f"(Z = {min_low_rapid_z:.2f} mm ≤ {thickness:g} mm — nguy cơ cày mặt ván)."
                    ),
                })
            if min_cut_z < -1.0:
                warnings.append({
                    "level": "warn",
                    "code": "CUT_TOO_DEEP",
                    "message": f"⚠ Cắt âm xuống dưới mặt bàn hút {min_cut_z:.2f} mm (nguy cơ lẹm bàn!).",
                })

        return {
            "datum": datum,
            "datum_mode": datum_mode,
            "thickness": thickness,
            "thickness_source": thickness_source,
            "max_depth": max_depth,
            "safe_z": rapid_z_max,
            "cut_xy_min_z": cut_xy_min_z,
            "cut_xy_max_z": cut_xy_max_z,
            "above_board_indices": above_board_indices,
            "rapid_low_indices": rapid_low_indices,
            "deep_cut_indices": deep_cut_indices,
            "warnings": warnings,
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
        return [
            (cx + r * math.cos(start_angle + delta * (s / steps)),
             cy + r * math.sin(start_angle + delta * (s / steps)))
            for s in range(1, steps + 1)
        ]

    @classmethod
    def _interpolate_arc_r(cls, x1, y1, x2, y2, r_signed, is_cw=True):
        """Nội suy cung tròn G02/G03 dùng bán kính R."""
        dx, dy = x2 - x1, y2 - y1
        chord = math.hypot(dx, dy)
        r = abs(r_signed)
        if chord < 1e-4 or r < chord / 2.0 - 1e-4:
            return [(x2, y2)]
        r = max(r, chord / 2.0)
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        h = math.sqrt(max(0.0, r * r - (chord / 2.0) ** 2))
        nx, ny = -dy / chord, dx / chord
        # Chọn tâm cung theo chiều quay và dấu R
        choose_left = (not is_cw) if r_signed > 0 else is_cw
        cx = mx + (nx * h if choose_left else -nx * h)
        cy = my + (ny * h if choose_left else -ny * h)
        return cls._interpolate_arc(x1, y1, x2, y2, cx - x1, cy - y1, is_cw=is_cw)


SPEED_STOPS = (0.2, 0.5, 0.8, 1.0, 2.0)


class GCodePreviewFrame(T.RoundedPanel):
    """Khung giao diện xem trước, mô phỏng đường dao và kiểm tra độ dày ván."""

    def __init__(self, master, on_reload: Optional[Callable[[], None]] = None, **kwargs):
        kwargs.setdefault("text", "Xem Trước Đường Dao (2D)")
        kwargs.setdefault("title_font", T.FONT_TITLE)
        kwargs.setdefault("bg", T.SURFACE)
        kwargs.setdefault("border", T.BORDER)
        kwargs.setdefault("radius", 10)
        kwargs.setdefault("padx", 10)
        kwargs.setdefault("pady", 8)
        kwargs.setdefault("accent_dot", True)
        super().__init__(master, **kwargs)

        self.on_reload = on_reload
        self.parsed_data = None
        self.source_label = ""
        self.show_rapids = tk.BooleanVar(value=True)
        self.show_z_view = tk.BooleanVar(value=True)
        self.show_sheet_frame = tk.BooleanVar(value=True)
        self.color_mode = tk.StringVar(value="Theo Z")
        self.datum_mode = tk.StringVar(value="Tự động")
        self.thickness_var = tk.StringVar(value="")
        self.sim_speed = 1.0
        self._setting_speed_internally = False
        self._sim_float = 1000.0
        self._cum_dist = []
        self._total_dist = 1.0
        self._sim_drawn_idx = 0
        self._sim_base_ready = False
        self._last_tick_t = None
        self._z_ctx = None
        self.rotation_angle = 0

        # Trạng thái mô phỏng
        self.sim_progress = 1000  # 0..1000 (mặc định 100% hiện toàn bộ)
        self.is_playing = False
        self._play_job = None
        self._setting_scale_internally = False

        # View transform
        self.scale = 1.0
        self.base_scale = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self._drag_origin = None
        self._inspected_point = None
        self.drag_start = None
        self._resize_job = None

        self._cw_half = 150.0
        self._ch_half = 100.0
        self._cx_real = 0.0
        self._cy_real = 0.0
        self._rot_w = 100.0
        self._rot_h = 100.0
        self._tool_colors = {}

        self._build_ui()

    def _build_ui(self):
        btn_kw: dict[str, Any] = T.button_preset("secondary")

        # 1. Dòng thông tin tệp + nguồn [PC]/[CNC] + nút Tải lại (pack nút phải trước để không bị đẩy mất)
        info_bar = tk.Frame(self.body, bg=T.SURFACE)
        info_bar.pack(fill="x", pady=(0, 4))

        self.btn_reload = T.RoundedButton(
            info_bar, text="⟳ Tải lại", font=T.FONT_SM_BOLD, padx=8, pady=2, radius=6,
            command=self._handle_reload_click, **btn_kw,
        )
        self.btn_reload.pack(side="right", padx=(4, 0))

        self.lbl_info = tk.Label(
            info_bar,
            text="Chưa chọn tệp NC nào.",
            font=T.FONT_SM_BOLD,
            bg=T.SURFACE,
            fg=T.TEAL_TEXT,
            anchor="w",
        )
        self.lbl_info.pack(side="left", fill="x", expand=True)

        # 2. Thanh công cụ góc nhìn & hiển thị
        ctrl_bar = tk.Frame(self.body, bg=T.SURFACE)
        ctrl_bar.pack(fill="x", pady=(0, 4))

        self.chk_rapids = ttk.Checkbutton(
            ctrl_bar, text="G0", variable=self.show_rapids, command=self.redraw
        )
        self.chk_rapids.pack(side="left", padx=(0, 4))

        self.chk_z_view = ttk.Checkbutton(
            ctrl_bar, text="Cột Z", variable=self.show_z_view, command=self._toggle_z_view
        )
        self.chk_z_view.pack(side="left", padx=(0, 4))

        self.chk_sheet = ttk.Checkbutton(
            ctrl_bar, text="Khổ ván", variable=self.show_sheet_frame, command=self._on_toggle_sheet
        )
        self.chk_sheet.pack(side="left", padx=(0, 6))

        tk.Label(ctrl_bar, text="Màu:", font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        self.cb_color = ttk.Combobox(
            ctrl_bar, textvariable=self.color_mode,
            values=("Theo Z", "Theo Dao", "Đơn sắc"),
            width=8, state="readonly", font=T.FONT_SM,
        )
        self.cb_color.pack(side="left", padx=(2, 6))
        self.cb_color.bind("<<ComboboxSelected>>", lambda e: self.redraw())

        self.btn_fit = T.RoundedButton(
            ctrl_bar, text="Vừa", font=T.FONT_SM_BOLD, padx=7, pady=2, radius=6,
            command=self.reset_view, **btn_kw,
        )
        self.btn_fit.pack(side="right", padx=(2, 0))

        self.btn_zin = T.RoundedButton(
            ctrl_bar, text="+", font=T.FONT_SM_BOLD, width=24, height=22, radius=6,
            command=lambda: self._zoom(1.25), **btn_kw,
        )
        self.btn_zin.pack(side="right", padx=1)

        self.btn_zout = T.RoundedButton(
            ctrl_bar, text="−", font=T.FONT_SM_BOLD, width=24, height=22, radius=6,
            command=lambda: self._zoom(0.8), **btn_kw,
        )
        self.btn_zout.pack(side="right", padx=1)

        self.btn_rotate = T.RoundedButton(
            ctrl_bar, text=f"{self.rotation_angle}°", font=T.FONT_SM_BOLD, padx=7, pady=2, radius=6,
            command=self.rotate_90, **btn_kw,
        )
        self.btn_rotate.pack(side="right", padx=(0, 2))

        # 3. Thanh độ dày ván & gốc Z0
        meta_bar = tk.Frame(self.body, bg=T.SURFACE)
        meta_bar.pack(fill="x", pady=(0, 4))

        tk.Label(meta_bar, text="Ván:", font=T.FONT_SM_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        self.entry_thk = tk.Entry(
            meta_bar, textvariable=self.thickness_var, width=5, font=T.FONT_MONO_SM,
            bg=T.SURFACE_2, fg=T.TEXT, insertbackground=T.RED_HOVER,
            relief="solid", bd=1, highlightthickness=1,
            highlightbackground=T.BORDER, highlightcolor=T.RED,
        )
        self.entry_thk.pack(side="left", padx=(3, 2))
        self.entry_thk.bind("<Return>", lambda e: self._reanalyze_from_ui())
        self.entry_thk.bind("<FocusOut>", lambda e: self._reanalyze_from_ui())

        tk.Label(meta_bar, text="mm", font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left", padx=(0, 6))

        tk.Label(meta_bar, text="Z0:", font=T.FONT_SM_BOLD, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left")
        self.cb_datum = ttk.Combobox(
            meta_bar, textvariable=self.datum_mode,
            values=("Tự động", "Mặt ván", "Mặt bàn"),
            width=8, state="readonly", font=T.FONT_SM,
        )
        self.cb_datum.pack(side="left", padx=(2, 6))
        self.cb_datum.bind("<<ComboboxSelected>>", lambda e: self._reanalyze_from_ui())

        self.lbl_meta = tk.Label(
            meta_bar, text="", font=T.FONT_MONO_SM, bg=T.SURFACE, fg=T.TEXT_MUTED, anchor="w"
        )
        self.lbl_meta.pack(side="left", fill="x", expand=True)

        # 4. Thanh cảnh báo an toàn (ẩn khi không có lỗi/cảnh báo)
        self.warn_bar = tk.Frame(self.body, bg="#3A161C", bd=1, relief="solid", highlightbackground=T.RED)
        self.lbl_warn = tk.Label(
            self.warn_bar, text="", font=T.FONT_SM_BOLD, bg="#3A161C", fg="#FFD5D8",
            justify="left", anchor="w", padx=6, pady=3, wraplength=320,
        )
        self.lbl_warn.pack(fill="x")
        self.warn_bar.bind("<Configure>", lambda e: self.lbl_warn.config(wraplength=max(160, e.width - 14)))

        # 5. Hàng hiển thị chính: CỘT CHIỀU CAO DAO (TRÁI) | CANVAS ĐƯỜNG DAO 2D (PHẢI)
        self.view_row = tk.Frame(self.body, bg=T.SURFACE)
        self.view_row.pack(fill="both", expand=True)

        # Cột đứng hiển thị Chiều cao dao / Mặt ván / Mặt bàn ở bên trái khung review
        self.z_container = T.RoundedPanel(
            self.view_row, bg=T.CANVAS_BG, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=3, pady=4
        )
        self.z_container.pack(side="left", fill="y", padx=(0, 6))
        self.z_canvas = tk.Canvas(
            self.z_container.body, width=136, bg=T.CANVAS_BG, highlightthickness=0, bd=0
        )
        self.z_canvas.pack(fill="both", expand=True)
        self.z_canvas.bind("<Configure>", lambda e: self._draw_z_section())

        # Canvas vẽ đường dao 2D
        self.canvas_container = T.RoundedPanel(
            self.view_row, bg=T.CANVAS_BG, outer_bg=T.SURFACE, border=T.BORDER, radius=8, padx=4, pady=4
        )
        self.canvas_container.pack(side="left", fill="both", expand=True)

        self.canvas = tk.Canvas(
            self.canvas_container.body,
            bg=T.CANVAS_BG, highlightthickness=0, bd=0, cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True)

        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_drag_end)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Double-Button-1>", lambda e: self.reset_view())

        # 7. Thanh mô phỏng chạy dao (Play/Pause + thanh trượt + tốc độ)
        sim_bar = tk.Frame(self.body, bg=T.SURFACE)
        sim_bar.pack(fill="x", pady=(4, 0))

        self.btn_play = T.RoundedButton(
            sim_bar, text="▶", font=T.FONT_SM_BOLD, width=28, height=22, radius=6,
            command=self.toggle_play, **btn_kw,
        )
        self.btn_play.pack(side="left", padx=(0, 3))

        self.btn_sim_reset = T.RoundedButton(
            sim_bar, text="⏭", font=T.FONT_SM_BOLD, width=26, height=22, radius=6,
            command=self._show_full_toolpath, **btn_kw,
        )
        self.btn_sim_reset.pack(side="left", padx=(0, 4))

        self.sim_scale = ttk.Scale(
            sim_bar, from_=0, to=1000, orient="horizontal", command=self._on_sim_scrub
        )
        self._set_scale_value(1000)
        self.sim_scale.pack(side="left", fill="x", expand=True, padx=(0, 8))

        # Thanh kéo tốc độ dạng rời rạc: 0.2x | 0.5x | 0.8x | 1x | 2x
        tk.Label(sim_bar, text="Tốc độ:", font=T.FONT_SM, bg=T.SURFACE, fg=T.TEXT_MUTED).pack(side="left", padx=(0, 2))
        self.speed_scale = ttk.Scale(
            sim_bar, from_=0, to=len(SPEED_STOPS) - 1, orient="horizontal", length=86, command=self._on_speed_change
        )
        self._setting_speed_internally = True
        self.speed_scale.set(SPEED_STOPS.index(1.0))
        self._setting_speed_internally = False
        self.speed_scale.pack(side="left", padx=(0, 4))

        self.lbl_speed = tk.Label(
            sim_bar, text="1x", font=T.FONT_MONO_SM, bg=T.SURFACE, fg=T.TEAL_TEXT, width=4, anchor="w"
        )
        self.lbl_speed.pack(side="right")

        # 8. Thanh chân trang hiển thị kích thước / tọa độ tức thời
        self.status_bar = tk.Frame(self.body, bg=T.SURFACE)
        self.status_bar.pack(fill="x", pady=(4, 0))

        self.lbl_dims = tk.Label(
            self.status_bar,
            text="Kích thước: 0 x 0 mm  |  Dài cắt: 0.0 m",
            font=T.FONT_MONO_SM, bg=T.SURFACE, fg=T.TEXT_MUTED, anchor="w",
        )
        self.lbl_dims.pack(side="left", fill="x", expand=True)

        self.lbl_hint = tk.Label(
            self.status_bar,
            text="Cuộn: Zoom | Kéo: Pan | Đúp: Vừa",
            font=("Segoe UI", 8, "italic"), bg=T.SURFACE, fg=T.TEXT_DIM, anchor="e",
        )
        self.lbl_hint.pack(side="right")

    # --------------------------------------------------------------------------
    # SỰ KIỆN & PHÂN TÍCH LẠI
    # --------------------------------------------------------------------------
    def _handle_reload_click(self):
        if self.on_reload:
            self.on_reload()
        elif self.parsed_data and self.parsed_data.get("file_path"):
            self.load_file(self.parsed_data["file_path"], source_label=self.source_label)

    def _toggle_z_view(self):
        if self.show_z_view.get():
            self.z_container.pack(side="left", fill="y", padx=(0, 6), before=self.canvas_container)
            self._draw_z_section()
        else:
            self.z_container.pack_forget()

    def _datum_mode_key(self):
        disp = self.datum_mode.get()
        if disp == "Mặt ván":
            return "top"
        if disp == "Mặt bàn":
            return "bottom"
        return "auto"

    def _reanalyze_from_ui(self):
        if not self.parsed_data:
            return
        raw_t = self.thickness_var.get().strip().replace(",", ".")
        manual_t = None
        if raw_t:
            try:
                val = float(raw_t)
                if 0.5 <= val <= 100.0:
                    manual_t = val
            except ValueError:
                pass
        analysis = GCodeParser.analyze_z_and_thickness(
            self.parsed_data, datum_mode=self._datum_mode_key(), manual_thickness=manual_t
        )
        self.parsed_data["analysis"] = analysis
        self._update_analysis_ui()
        self._update_dim_labels()
        self.redraw()

    def _update_analysis_ui(self):
        if not self.parsed_data:
            return
        a = self.parsed_data.get("analysis") or {}
        thk = a.get("thickness")
        src = a.get("thickness_source", "")
        datum_txt = "Mặt ván" if a.get("datum") == "top" else "Mặt bàn"
        tools_txt = ", ".join(self.parsed_data.get("tools", [])) or "T0"
        safe_z = a.get("safe_z", 0.0)
        thk_part = f"({src})" if src else "(chưa rõ)"
        self.lbl_meta.config(
            text=f"{thk_part} | Gốc:{datum_txt} | Z an toàn:{safe_z:+.1f} | Dao:{tools_txt}"
        )

        warnings = a.get("warnings", [])
        errors_or_warns = [w for w in warnings if w["level"] in ("error", "warn")]
        if errors_or_warns:
            has_err = any(w["level"] == "error" for w in errors_or_warns)
            bg = "#3A161C" if has_err else "#2E2312"
            fg = "#FFD5D8" if has_err else "#FDE68A"
            self.warn_bar.config(bg=bg, highlightbackground=T.RED if has_err else T.AMBER_TEXT)
            self.lbl_warn.config(
                text="\n".join(w["message"] for w in errors_or_warns),
                bg=bg, fg=fg,
            )
            if not self.warn_bar.winfo_ismapped():
                self.warn_bar.pack(fill="x", pady=(0, 4), before=self.view_row)
        else:
            if self.warn_bar.winfo_ismapped():
                self.warn_bar.pack_forget()

        self._draw_z_section()

    # --------------------------------------------------------------------------
    # TẢI VÀ HIỂN THỊ FILE
    # --------------------------------------------------------------------------
    def rotate_90(self):
        self.rotation_angle = (self.rotation_angle + 90) % 360
        self.btn_rotate.config(text=f"{self.rotation_angle}°")
        if self.parsed_data:
            self._update_geometry_cache()
            self._update_dim_labels()
            self.reset_view()

    def _rotate_pt(self, x, y):
        ang = self.rotation_angle % 360
        if ang == 90:
            return -y, x
        if ang == 180:
            return -x, -y
        if ang == 270:
            return y, -x
        return x, y

    def _on_toggle_sheet(self):
        if self.parsed_data:
            self._update_geometry_cache()
            self.reset_view()

    def _on_speed_change(self, val):
        if self._setting_speed_internally:
            return
        idx = max(0, min(len(SPEED_STOPS) - 1, int(round(float(val)))))
        spd = SPEED_STOPS[idx]
        self.sim_speed = spd
        self.lbl_speed.config(text=f"{spd:g}x")
        if abs(float(val) - idx) > 0.01:
            self._setting_speed_internally = True
            try:
                self.speed_scale.set(idx)
            finally:
                self._setting_speed_internally = False

    def _get_sheet_bounds(self):
        """Tính tọa độ tấm ván chuẩn 1220x2440 và phần mở rộng 1220x2800 bám theo gốc (0,0) & vùng cắt."""
        if not self.parsed_data:
            return None
        w = self.parsed_data["width"]
        h = self.parsed_data["height"]
        cx = (self.parsed_data["min_x"] + self.parsed_data["max_x"]) / 2.0
        cy = (self.parsed_data["min_y"] + self.parsed_data["max_y"]) / 2.0
        sx = -1.0 if cx < -10.0 else 1.0
        sy = -1.0 if cy < -10.0 else 1.0

        if w >= h:
            # Tấm nằm ngang: dài theo trục X (2440 -> 2800), rộng theo trục Y (1220)
            main_rect = (0.0, 0.0, sx * 2440.0, sy * 1220.0)
            ext_rect = (sx * 2440.0, 0.0, sx * 2800.0, sy * 1220.0)
            full_rect = (0.0, 0.0, sx * 2800.0, sy * 1220.0)
        else:
            # Tấm đứng dọc: rộng theo trục X (1220), dài theo trục Y (2440 -> 2800)
            main_rect = (0.0, 0.0, sx * 1220.0, sy * 2440.0)
            ext_rect = (0.0, sy * 2440.0, sx * 1220.0, sy * 2800.0)
            full_rect = (0.0, 0.0, sx * 1220.0, sy * 2800.0)
        return {
            "main": (min(main_rect[0], main_rect[2]), min(main_rect[1], main_rect[3]),
                     max(main_rect[0], main_rect[2]), max(main_rect[1], main_rect[3])),
            "ext": (min(ext_rect[0], ext_rect[2]), min(ext_rect[1], ext_rect[3]),
                    max(ext_rect[0], ext_rect[2]), max(ext_rect[1], ext_rect[3])),
            "full": (min(full_rect[0], full_rect[2]), min(full_rect[1], full_rect[3]),
                     max(full_rect[0], full_rect[2]), max(full_rect[1], full_rect[3])),
        }

    def _update_geometry_cache(self):
        if not self.parsed_data:
            return
        cw = self.canvas.winfo_width() or 300
        ch = self.canvas.winfo_height() or 200
        self._cw_half = cw / 2.0
        self._ch_half = ch / 2.0

        min_x, max_x = self.parsed_data["min_x"], self.parsed_data["max_x"]
        min_y, max_y = self.parsed_data["min_y"], self.parsed_data["max_y"]
        if self.show_sheet_frame.get():
            sb = self._get_sheet_bounds()
            if sb:
                fx1, fy1, fx2, fy2 = sb["full"]
                min_x = min(min_x, fx1)
                max_x = max(max_x, fx2)
                min_y = min(min_y, fy1)
                max_y = max(max_y, fy2)
        corners = [
            self._rotate_pt(min_x, min_y),
            self._rotate_pt(max_x, min_y),
            self._rotate_pt(max_x, max_y),
            self._rotate_pt(min_x, max_y),
        ]
        xs = [pt[0] for pt in corners]
        ys = [pt[1] for pt in corners]
        self._rot_min_x, self._rot_max_x = min(xs), max(xs)
        self._rot_min_y, self._rot_max_y = min(ys), max(ys)
        self._rot_w = max(self._rot_max_x - self._rot_min_x, 10.0)
        self._rot_h = max(self._rot_max_y - self._rot_min_y, 10.0)
        self._cx_real = (self._rot_min_x + self._rot_max_x) / 2.0
        self._cy_real = (self._rot_min_y + self._rot_max_y) / 2.0

    def _format_duration(self, seconds):
        s = int(max(0, round(seconds)))
        if s < 60:
            return f"{s}s"
        return f"{s // 60}p{s % 60:02d}s"

    def _update_dim_labels(self):
        if not self.parsed_data:
            return
        w = getattr(self, "_rot_w", self.parsed_data["width"])
        h = getattr(self, "_rot_h", self.parsed_data["height"])
        cut_len = self.parsed_data["cut_length_m"]
        est_txt = self._format_duration(self.parsed_data.get("est_time_sec", 0))
        a = self.parsed_data.get("analysis") or {}
        max_d = a.get("max_depth", abs(self.parsed_data["min_cut_z"]))
        orient_txt = "Dọc" if h >= w else "Ngang"
        self.lbl_dims.config(
            text=f"{orient_txt}: {w:,.1f}×{h:,.1f}mm | Sâu:{max_d:.1f}mm | Cắt:{cut_len:,.2f}m | ~{est_txt}"
        )

    def load_file(self, file_path, source_label="", display_name=None, modified_hint=None):
        """Nạp tệp G-code mới (luôn đọc lại từ đĩa, gắn badge nguồn + hash để phân biệt trùng tên)."""
        self.stop_play()
        self._inspected_point = None
        p = Path(file_path)
        if not p.exists() or p.is_dir():
            self.clear("Vui lòng chọn một tệp .nc/.tap/.gcode để xem trước.")
            return

        data = GCodeParser.parse_file(p)
        if not data or not data.get("segments"):
            self.clear(f"Không thể phân tích đường dao của '{display_name or p.name}'.")
            return

        self.source_label = source_label
        self.parsed_data = data
        self._tool_colors = {
            t: TOOL_PALETTE[i % len(TOOL_PALETTE)]
            for i, t in enumerate(data.get("tools", []))
        }

        # Áp dụng chế độ Z0 hiện tại và nạp độ dày ván tự phát hiện vào ô nhập
        datum_key = self._datum_mode_key()
        if datum_key != "auto":
            data["analysis"] = GCodeParser.analyze_z_and_thickness(data, datum_mode=datum_key, manual_thickness=None)
        auto_thk = (data.get("analysis") or {}).get("thickness")
        self.thickness_var.set(f"{auto_thk:g}" if auto_thk is not None else "")

        self._update_geometry_cache()

        shown_name = display_name or data["file_name"]
        badge = f"[{source_label}] " if source_label else ""
        mtime_txt = modified_hint or data.get("file_mtime", "")
        self.lbl_info.config(
            text=f"{badge}{shown_name}  ({data['file_size']:,} B • #{data['file_hash']} • {mtime_txt})",
            fg=T.AMBER_TEXT if source_label == "CNC" else T.TEAL_TEXT,
        )

        self.sim_progress = 1000
        self._sim_float = 1000.0
        self._build_sim_timeline(data.get("segments", []))
        self._sim_base_ready = False
        self._set_scale_value(1000)
        self._update_analysis_ui()
        self._update_dim_labels()
        self.reset_view()

    def clear(self, message="Chưa chọn tệp NC nào."):
        self.stop_play()
        self.parsed_data = None
        self.source_label = ""
        self.lbl_info.config(text=message, fg=T.TEXT_MUTED)
        self.lbl_meta.config(text="")
        self.lbl_dims.config(text="Kích thước: 0 × 0 mm  |  Dài cắt: 0.0 m")
        if self.warn_bar.winfo_ismapped():
            self.warn_bar.pack_forget()
        self.canvas.delete("all")
        self.z_canvas.delete("all")
        w = self.canvas.winfo_width() or 300
        h = self.canvas.winfo_height() or 200
        self.canvas.create_text(
            w / 2, h / 2, text=message, fill=T.TEXT_DIM,
            font=("Segoe UI", 9, "italic"), tags="placeholder",
        )

    # --------------------------------------------------------------------------
    # TỌA ĐỘ & MÀU SẮC
    # --------------------------------------------------------------------------
    def reset_view(self):
        if not self.parsed_data:
            return
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return
        self._update_geometry_cache()
        w = getattr(self, "_rot_w", 10.0)
        h = getattr(self, "_rot_h", 10.0)
        avail_w = max(cw - 70, 20)
        avail_h = max(ch - 70, 20)
        self.scale = min(avail_w / w, avail_h / h)
        self.base_scale = self.scale
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.redraw()

    def _to_pixel(self, x, y):
        rx, ry = self._rotate_pt(x, y)
        px = self._cw_half + (rx - self._cx_real) * self.scale + self.offset_x
        py = self._ch_half - (ry - self._cy_real) * self.scale + self.offset_y
        return px, py

    def _segment_color(self, idx, seg, analysis):
        """Chọn màu vẽ cho từng đoạn đường dao theo chế độ màu + cảnh báo."""
        if idx in analysis.get("above_board_indices", ()):
            return COLOR_CUT_ABOVE, 2.2
        if idx in analysis.get("deep_cut_indices", ()):
            return COLOR_CUT_DEEP, 2.0

        motion = seg[6]
        tool = seg[7]
        if motion == "G00":
            if idx in analysis.get("rapid_low_indices", ()):
                return COLOR_CUT_ABOVE, 1.5
            return T.RAPID_COLOR, 1.0

        mode = self.color_mode.get()
        if mode == "Theo Dao":
            return self._tool_colors.get(tool, T.TEAL_TEXT), 1.6
        if mode == "Đơn sắc":
            return T.TEAL_TEXT, 1.5

        # Mặc định: "Theo Z"
        z_mid = (seg[2] + seg[5]) / 2.0
        thk = analysis.get("thickness")
        datum = analysis.get("datum", "top")
        if thk and thk > 0:
            depth = (-z_mid) if datum == "top" else (thk - z_mid)
            if depth >= thk - 0.6:
                return COLOR_CUT_THROUGH, 1.6
            if depth >= thk * 0.45:
                return COLOR_CUT_MID, 1.6
            return COLOR_CUT_SHALLOW, 1.5
        return T.TEAL_TEXT, 1.5

    def _build_sim_timeline(self, segments):
        """Tính quãng đường tích lũy để đầu dao chạy đều mượt (không giật đoạn dài/ngắn)."""
        cum = []
        total = 0.0
        for seg in segments:
            d3 = math.sqrt((seg[3] - seg[0]) ** 2 + (seg[4] - seg[1]) ** 2 + (seg[5] - seg[2]) ** 2)
            # G00 nhanh hơn ~3x so với cắt thật để giống chuyển động máy CNC thực tế
            w_d = max(0.5, d3 * (0.35 if seg[6] == "G00" else 1.0))
            total += w_d
            cum.append(total)
        self._cum_dist = cum
        self._total_dist = max(total, 1e-6)

    def _eval_sim_pose(self):
        """Trả về (seg_idx, x, y, z, seg) nội suy liên tục tại vị trí _sim_float hiện tại."""
        segs = (self.parsed_data or {}).get("segments", [])
        if not segs:
            return 0, 0.0, 0.0, 0.0, None
        n = len(segs)
        if not self._cum_dist or len(self._cum_dist) != n:
            self._build_sim_timeline(segs)
        if self._sim_float >= 1000.0:
            s = segs[-1]
            return n, s[3], s[4], s[5], s
        if self._sim_float <= 0.0:
            s = segs[0]
            return 0, s[0], s[1], s[2], s

        target_d = (self._sim_float / 1000.0) * self._total_dist
        idx = bisect.bisect_left(self._cum_dist, target_d)
        if idx >= n:
            s = segs[-1]
            return n, s[3], s[4], s[5], s
        prev_d = self._cum_dist[idx - 1] if idx > 0 else 0.0
        span = max(self._cum_dist[idx] - prev_d, 1e-9)
        frac = max(0.0, min(1.0, (target_d - prev_d) / span))
        s = segs[idx]
        x = s[0] + (s[3] - s[0]) * frac
        y = s[1] + (s[4] - s[1]) * frac
        z = s[2] + (s[5] - s[2]) * frac
        return idx, x, y, z, s

    def _append_trail_range(self, start_idx, end_idx, analysis, show_rapids, arrow_step):
        """Vẽ bổ sung chỉ các đoạn mới hoàn thành (tags='sim_trail') — tránh xóa/vẽ lại toàn bộ canvas."""
        segs = self.parsed_data.get("segments", [])
        cur_pts = []
        cur_style = None
        prev_end = None

        def _flush(pts, style):
            if len(pts) < 4 or style is None:
                return
            kw: dict[str, Any] = {
                "fill": style[0], "width": style[1],
                "capstyle": tk.ROUND, "joinstyle": tk.ROUND, "tags": "sim_trail",
            }
            if style[2]:
                kw["dash"] = style[2]
            self.canvas.create_line(pts, **kw)

        for idx in range(start_idx, end_idx):
            seg = segs[idx]
            motion = seg[6]
            if motion == "G00" and not show_rapids:
                continue
            p1 = self._to_pixel(seg[0], seg[1])
            p2 = self._to_pixel(seg[3], seg[4])
            color, width = self._segment_color(idx, seg, analysis)
            dash = (3, 3) if motion == "G00" else None
            style = (color, width, dash)
            is_cont = (
                style == cur_style
                and prev_end is not None
                and abs(p1[0] - prev_end[0]) < 0.2
                and abs(p1[1] - prev_end[1]) < 0.2
            )
            if not is_cont:
                _flush(cur_pts, cur_style)
                cur_style = style
                cur_pts = [p1[0], p1[1], p2[0], p2[1]]
            else:
                cur_pts.extend((p2[0], p2[1]))
            prev_end = p2

            if motion != "G00" and idx % arrow_step == 0 and math.hypot(p2[0] - p1[0], p2[1] - p1[1]) >= 22:
                mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
                self.canvas.create_line(
                    p1[0] + (p2[0] - p1[0]) * 0.35,
                    p1[1] + (p2[1] - p1[1]) * 0.35,
                    mx + (p2[0] - p1[0]) * 0.15,
                    my + (p2[1] - p1[1]) * 0.15,
                    fill=color, width=1.4, arrow=tk.LAST, arrowshape=(6, 7, 3), tags="sim_trail",
                )
        _flush(cur_pts, cur_style)

    def _update_sim_frame(self, force_trail_rebuild=False):
        """Cập nhật cực mượt đúng 1 khung hình mô phỏng (0 nhấp nháy, không vẽ lại nền)."""
        if not self.parsed_data:
            return
        if not self._sim_base_ready:
            self.redraw()
            return

        segs = self.parsed_data.get("segments", [])
        n_total = len(segs)
        if not n_total:
            return
        analysis = self.parsed_data.get("analysis") or {}
        show_rapids = self.show_rapids.get()
        arrow_step = max(1, n_total // 28)

        idx, cx, cy, cz, cur_seg = self._eval_sim_pose()
        target_done = min(n_total, idx)

        if force_trail_rebuild or target_done < self._sim_drawn_idx:
            self.canvas.delete("sim_trail")
            self._sim_drawn_idx = 0

        if target_done > self._sim_drawn_idx:
            self._append_trail_range(self._sim_drawn_idx, target_done, analysis, show_rapids, arrow_step)
            self._sim_drawn_idx = target_done

        # Vẽ đúng 1 đoạn cắt dở đang di chuyển + con trỏ đầu dao
        self.canvas.delete("sim_partial", "sim_head", "sim_end")

        if cur_seg is not None and target_done < n_total:
            motion = cur_seg[6]
            if motion != "G00" or show_rapids:
                p1 = self._to_pixel(cur_seg[0], cur_seg[1])
                p2 = self._to_pixel(cx, cy)
                color, width = self._segment_color(target_done, cur_seg, analysis)
                kw: dict[str, Any] = {
                    "fill": color, "width": width,
                    "capstyle": tk.ROUND, "joinstyle": tk.ROUND, "tags": "sim_partial",
                }
                if motion == "G00":
                    kw["dash"] = (3, 3)
                self.canvas.create_line(p1[0], p1[1], p2[0], p2[1], **kw)

        # Đảm bảo điểm S luôn nằm nổi trên nét vẽ
        self.canvas.tag_raise("marker_s")

        is_bad = target_done in analysis.get("above_board_indices", ())
        is_rapid = (cur_seg is not None and cur_seg[6] == "G00")
        if target_done >= n_total:
            # Hiện điểm E khi đã tới cuối
            end_seg = next((s for s in reversed(segs) if s[6] != "G00"), segs[-1])
            ex, ey = self._to_pixel(end_seg[3], end_seg[4])
            self.canvas.create_rectangle(
                ex - 4, ey - 4, ex + 4, ey + 4,
                fill=COLOR_END, outline="#FFFFFF", width=1.2, tags="sim_end",
            )
            self.canvas.create_text(
                ex, ey - 11, text="E", fill=COLOR_END, font=("Consolas", 8, "bold"), tags="sim_end",
            )
            self._update_dim_labels()
            self._draw_z_live()
        else:
            tx, ty = self._to_pixel(cx, cy)
            head_col = COLOR_CUT_ABOVE if is_bad else ("#FACC15" if is_rapid else "#38BDF8")
            self.canvas.create_oval(tx - 8, ty - 8, tx + 8, ty + 8, outline=head_col, width=2, tags="sim_head")
            self.canvas.create_oval(tx - 3, ty - 3, tx + 3, ty + 3, fill=head_col, outline="#FFFFFF", tags="sim_head")
            if cur_seg is not None:
                self.lbl_dims.config(
                    text=(
                        f"X:{cx:.1f} Y:{cy:.1f} Z:{cz:+.2f} "
                        f"| {cur_seg[6]} {cur_seg[7]} F:{cur_seg[8]:.0f} | Dòng {cur_seg[9]}"
                    )
                )
            self._draw_z_live(cur_z=cz, is_bad=is_bad, is_rapid=is_rapid)

    def redraw(self):
        self.canvas.delete("all")
        self._sim_base_ready = False
        self._sim_drawn_idx = 0
        if not self.parsed_data:
            return

        analysis = self.parsed_data.get("analysis") or {}
        segments = self.parsed_data.get("segments", [])
        n_total = len(segments)
        show_rapids = self.show_rapids.get()

        # 1. Vẽ viền khổ tấm ván chuẩn 1220x2440 & phần mở rộng 1220x2800
        if self.show_sheet_frame.get():
            sb = self._get_sheet_bounds()
            if sb:
                mx1, my1, mx2, my2 = sb["main"]
                ex1, ey1, ex2, ey2 = sb["ext"]

                ep = [
                    self._to_pixel(ex1, ey1), self._to_pixel(ex2, ey1),
                    self._to_pixel(ex2, ey2), self._to_pixel(ex1, ey2),
                ]
                self.canvas.create_polygon(
                    [c for pt in ep for c in pt],
                    fill="#151820", outline="#64748B", dash=(6, 4), width=1.4, tags="sheet_ext",
                )
                ecx = sum(pt[0] for pt in ep) / 4.0
                ecy = sum(pt[1] for pt in ep) / 4.0
                self.canvas.create_text(
                    ecx, ecy, text="1220×2800\n(mở rộng)", fill="#8FA3BD",
                    font=("Consolas", 7, "bold"), justify="center", tags="sheet_ext",
                )

                mp = [
                    self._to_pixel(mx1, my1), self._to_pixel(mx2, my1),
                    self._to_pixel(mx2, my2), self._to_pixel(mx1, my2),
                ]
                self.canvas.create_polygon(
                    [c for pt in mp for c in pt],
                    fill="#18181D", outline="#9CA3AF", width=1.6, tags="sheet_main",
                )
                mx_lbl = max(pt[0] for pt in mp) - 6
                my_lbl = max(pt[1] for pt in mp) - 9
                self.canvas.create_text(
                    mx_lbl, my_lbl, text="1220×2440", fill="#9CA3AF",
                    font=("Consolas", 7, "bold"), anchor="e", tags="sheet_main",
                )

        # 1b. Đường bao vùng chạy dao thực tế (Bounding Box)
        min_x, max_x = self.parsed_data["min_x"], self.parsed_data["max_x"]
        min_y, max_y = self.parsed_data["min_y"], self.parsed_data["max_y"]
        c1 = self._to_pixel(min_x, min_y)
        c2 = self._to_pixel(max_x, min_y)
        c3 = self._to_pixel(max_x, max_y)
        c4 = self._to_pixel(min_x, max_y)
        self.canvas.create_polygon(
            [c1[0], c1[1], c2[0], c2[1], c3[0], c3[1], c4[0], c4[1]],
            fill="", outline=T.BORDER, dash=(4, 4), width=1, tags="bbox",
        )

        # 2. Gốc tọa độ X0 Y0
        ox, oy = self._to_pixel(0.0, 0.0)
        ang = self.rotation_angle % 360
        if ang == 90:
            ax_x, ay_x, ax_y, ay_y = 0, -30, -30, 0
        elif ang == 180:
            ax_x, ay_x, ax_y, ay_y = -30, 0, 0, 30
        elif ang == 270:
            ax_x, ay_x, ax_y, ay_y = 0, 30, 30, 0
        else:
            ax_x, ay_x, ax_y, ay_y = 30, 0, 0, -30

        self.canvas.create_line(ox, oy, ox + ax_x, oy + ay_x, fill=T.ERROR_TEXT, width=2, arrow=tk.LAST, tags="axis")
        self.canvas.create_text(
            ox + ax_x + (8 if ax_x > 0 else (-8 if ax_x < 0 else 0)),
            oy + ay_x + (8 if ay_x > 0 else (-8 if ay_x < 0 else 0)),
            text="X", fill=T.ERROR_TEXT, font=("Consolas", 8, "bold"), tags="axis",
        )
        self.canvas.create_line(ox, oy, ox + ax_y, oy + ay_y, fill=T.GREEN_TEXT, width=2, arrow=tk.LAST, tags="axis")
        self.canvas.create_text(
            ox + ax_y + (8 if ax_y > 0 else (-8 if ax_y < 0 else 0)),
            oy + ay_y + (8 if ay_y > 0 else (-8 if ay_y < 0 else 0)),
            text="Y", fill=T.GREEN_TEXT, font=("Consolas", 8, "bold"), tags="axis",
        )
        self.canvas.create_oval(ox - 3, oy - 3, ox + 3, oy + 3, fill=T.TEXT, outline=T.BG, tags="axis")

        # 3. Vẽ nền mờ toàn bộ đường dao (tĩnh, chỉ vẽ 1 lần khi zoom/resize/load)
        dim_pts = []
        prev_end = None
        for seg in segments:
            if seg[6] == "G00" and not show_rapids:
                continue
            p1 = self._to_pixel(seg[0], seg[1])
            p2 = self._to_pixel(seg[3], seg[4])
            if prev_end is None or abs(p1[0] - prev_end[0]) > 0.2 or abs(p1[1] - prev_end[1]) > 0.2:
                if len(dim_pts) >= 4:
                    self.canvas.create_line(dim_pts, fill=COLOR_DIM_FUTURE, width=1.0, capstyle=tk.ROUND, joinstyle=tk.ROUND, tags="dim_bg")
                dim_pts = [p1[0], p1[1], p2[0], p2[1]]
            else:
                dim_pts.extend((p2[0], p2[1]))
            prev_end = p2
        if len(dim_pts) >= 4:
            self.canvas.create_line(dim_pts, fill=COLOR_DIM_FUTURE, width=1.0, capstyle=tk.ROUND, joinstyle=tk.ROUND, tags="dim_bg")

        # 4. Điểm khoan / chấm mồi (tĩnh)
        for dp in self.parsed_data.get("drill_points", []):
            dpx, dpy = self._to_pixel(dp[0], dp[1])
            self.canvas.create_oval(dpx - 2.5, dpy - 2.5, dpx + 2.5, dpy + 2.5, fill=T.DRILL_FILL, outline=T.RED, tags="drill")

        # 5. Đánh dấu Điểm bắt đầu (S) (tĩnh)
        first_cut = next((s for s in segments if s[6] != "G00"), None)
        if first_cut is not None:
            sx, sy = self._to_pixel(first_cut[0], first_cut[1])
            self.canvas.create_oval(sx - 5, sy - 5, sx + 5, sy + 5, fill=COLOR_START, outline="#FFFFFF", width=1.2, tags="marker_s")
            self.canvas.create_text(sx, sy - 11, text="S", fill=COLOR_START, font=("Consolas", 8, "bold"), tags="marker_s")

        self._sim_base_ready = True
        self._update_sim_frame(force_trail_rebuild=True)
        if self._inspected_point:
            self._draw_inspect_pin(self._inspected_point)

    def _draw_z_section(self):
        """Vẽ cột đứng Chiều cao dao / Mặt ván / Mặt bàn rộng rõ, tự giãn vùng cắt và chống chồng chữ."""
        c = self.z_canvas
        c.delete("all")
        if not self.parsed_data or not self.show_z_view.get():
            return

        w = max(c.winfo_width() or 136, 120)
        h = max(c.winfo_height() or 300, 180)
        a = self.parsed_data.get("analysis") or {}
        datum = a.get("datum", "top")
        thk = a.get("thickness") or 17.5
        cut_levels = sorted(set(round(v, 1) for v in self.parsed_data.get("cut_z_levels", [])))
        safe_z = a.get("safe_z", 0.0)
        above_set = a.get("above_board_indices", ())

        # Mốc mặt trên & đáy ván
        b_bot, b_top = (-thk, 0.0) if datum == "top" else (0.0, thk)

        # Vùng hoạt động mở rộng của dao (gồm cả các lớp cắt cao hơn ván hoặc sâu hơn đáy ván nếu có)
        above_cuts = [z for z in cut_levels if z > b_top + 0.05]
        deep_cuts = [z for z in cut_levels if z < b_bot - 0.05]
        work_top = max(above_cuts) + max(0.8, (max(above_cuts) - b_top) * 0.25) if above_cuts else b_top
        work_bot = min(deep_cuts) - max(0.8, (b_bot - min(deep_cuts)) * 0.25) if deep_cuts else b_bot
        air_max = max(safe_z, work_top + max(10.0, thk * 0.8))
        bed_min = min(work_bot - 1.5, b_bot - max(thk * 0.5, 6.0))

        # Bố cục 3 phần rõ ràng, ưu tiên phóng lớn vùng chiều sâu dao + mặt ván (chống dính sát nhau!)
        pad_t = 20
        pad_b = 10
        usable_h = max(h - pad_t - pad_b, 120)
        y_air_top = pad_t
        if above_cuts:
            y_work_top = y_air_top + usable_h * 0.22
            y_board_top = y_work_top + usable_h * 0.26
            y_board_bot = y_board_top + usable_h * 0.34
        else:
            y_work_top = y_air_top + usable_h * 0.24
            y_board_top = y_work_top
            y_board_bot = y_board_top + usable_h * 0.56
        y_bed_bot = pad_t + usable_h

        def zy(z_val):
            if z_val > work_top:
                span = max(air_max - work_top, 1.0)
                t = max(0.0, min(1.0, (z_val - work_top) / span))
                return y_work_top - t * (y_work_top - y_air_top)
            if above_cuts and z_val > b_top:
                span = max(work_top - b_top, 0.5)
                t = max(0.0, min(1.0, (z_val - b_top) / span))
                return y_board_top - t * (y_board_top - y_work_top)
            if z_val >= b_bot:
                span = max(b_top - b_bot, 0.5)
                t = (z_val - b_bot) / span
                return y_board_bot - t * (y_board_bot - y_board_top)
            span = max(b_bot - bed_min, 1.0)
            t = max(0.0, min(1.0, (b_bot - z_val) / span))
            return y_board_bot + t * (y_bed_bot - y_board_bot)

        x_l = 8
        x_r = w - 8
        x_shaft = x_l + 30

        # 1. Vùng trên: CHIỀU CAO DAO (G0 an toàn)
        c.create_rectangle(x_l, y_air_top, x_r, y_board_top, fill="#16161C", outline=T.BORDER, width=1)
        c.create_text((x_l + x_r) / 2.0, 10, text="Chiều cao dao", fill=T.TEXT_MUTED, font=("Segoe UI", 8, "bold"))

        if safe_z > b_top + 0.1:
            ys = zy(safe_z)
            c.create_line(x_l + 2, ys, x_r - 2, ys, fill=T.RAPID_COLOR, width=1.1, dash=(4, 2))
            c.create_text(x_r - 4, ys + 8, text=f"G0:{safe_z:g}", fill=T.RAPID_COLOR, font=("Consolas", 7, "bold"), anchor="e")

        # 2. Vùng giữa: MẶT VÁN (lớn, rõ ràng)
        c.create_rectangle(x_l, y_board_top, x_r, y_board_bot, fill="#2E241C", outline="#A8825A", width=1.5)
        c.create_text(x_l + 6, y_board_top + 10, text=f"Mặt ván ({thk:g}mm)", fill="#EAD8C0", font=("Segoe UI", 7, "bold"), anchor="w")
        c.create_text(x_l + 4, y_board_top - 7 if not above_cuts else y_board_top + 22, text=f"Z={b_top:g}", fill=T.TEXT_DIM, font=("Consolas", 6), anchor="w")

        # 3. Vùng dưới: MẶT BÀN
        c.create_rectangle(x_l, y_board_bot, x_r, y_bed_bot, fill="#1E1E24", outline=T.BORDER, width=1.2)
        for hx in range(int(x_l) + 6, int(x_r), 10):
            c.create_line(hx, y_board_bot + 2, hx - 5, y_bed_bot - 2, fill="#2A2A33", width=1)
        c.create_text(x_l + 6, y_bed_bot - 9, text=f"Mặt bàn (Z={b_bot:g})", fill=T.TEXT_MUTED, font=("Segoe UI", 7, "bold"), anchor="w")

        # 4. Vẽ các vạch chiều sâu cắt (giới hạn sạch sẽ, ưu tiên cảnh báo đỏ)
        level_items = []
        for zl in cut_levels:
            is_above = (zl > 0.05) if datum == "top" else (zl > thk + 0.05)
            is_deep = (zl < -(thk + 1.0)) if datum == "top" else (zl < -1.0)
            col = COLOR_CUT_ABOVE if is_above else (COLOR_CUT_DEEP if is_deep else COLOR_CUT_MID)
            yz = zy(zl)
            c.create_line(x_l + 2, yz, x_r - 46, yz, fill=col, width=1.8 if (is_above or is_deep) else 1.2, dash=(4, 2))
            prefix = "⚠" if is_above else ""
            level_items.append((yz, f"{prefix}{zl:+.1f}", col))

        level_items.sort(key=lambda it: it[0])
        min_gap = 12
        placed = []
        y_min_lbl = y_air_top + 16
        y_max_lbl = y_bed_bot - 18
        for ideal_y, txt, col in level_items:
            ly = max(y_min_lbl, min(y_max_lbl, ideal_y))
            if placed and ly - placed[-1][1] < min_gap:
                ly = placed[-1][1] + min_gap
            placed.append((ideal_y, ly, txt, col))
        if placed and placed[-1][1] > y_max_lbl:
            overflow = placed[-1][1] - y_max_lbl
            for i in range(len(placed) - 1, -1, -1):
                oy, ly, txt, col = placed[i]
                new_ly = max(y_min_lbl, ly - overflow)
                if i < len(placed) - 1 and placed[i + 1][1] - new_ly < min_gap:
                    new_ly = placed[i + 1][1] - min_gap
                placed[i] = (oy, new_ly, txt, col)

        step_lbl = 1 if len(placed) <= 14 else max(1, len(placed) // 12)
        for i, (ideal_y, ly, txt, col) in enumerate(placed):
            show_it = (i == 0 or i == len(placed) - 1 or i % step_lbl == 0 or "⚠" in txt)
            if not show_it:
                continue
            c.create_line(x_r - 46, ideal_y, x_r - 40, ly, fill=col, width=0.8)
            c.create_text(x_r - 3, ly, text=txt, fill=col, font=("Consolas", 7, "bold"), anchor="e")

        # 5. Lưu ngữ cảnh vẽ trục dao động để cập nhật cực mượt (chỉ xóa tag 'z_live', 0 nhấp nháy!)
        self._z_ctx = (zy, x_l, x_shaft, y_air_top, safe_z, above_set)
        self._draw_z_live()

    def _draw_z_live(self, cur_z=None, is_bad=None, is_rapid=None):
        """Chỉ vẽ lại thân dao & mũi dao (tag='z_live') mà không vẽ lại nền cột Z."""
        c = self.z_canvas
        c.delete("z_live")
        if not self.parsed_data or not self.show_z_view.get() or not self._z_ctx:
            return
        zy, x_l, x_shaft, y_air_top, safe_z, above_set = self._z_ctx
        segs = self.parsed_data.get("segments", [])
        if not segs:
            return

        if cur_z is None:
            if self.sim_progress < 1000:
                idx, _cx, _cy, cz, s = self._eval_sim_pose()
                cur_z = cz
                is_bad = idx in above_set
                is_rapid = (s is not None and s[6] == "G00")
            elif above_set:
                idx_bad = max(above_set, key=lambda i: segs[i][5])
                cur_z = segs[idx_bad][5]
                is_bad = True
                is_rapid = False
            else:
                cur_z = safe_z
                is_bad = False
                is_rapid = True

        tip_y = zy(cur_z)
        tip_col = COLOR_CUT_ABOVE if is_bad else (T.RAPID_COLOR if is_rapid else "#38BDF8")

        c.create_line(x_shaft, y_air_top + 2, x_shaft, max(y_air_top + 5, tip_y - 5), fill=tip_col, width=3.5, tags="z_live")
        c.create_polygon(
            x_shaft - 5, max(y_air_top + 5, tip_y - 6),
            x_shaft + 5, max(y_air_top + 5, tip_y - 6),
            x_shaft, tip_y,
            fill=tip_col, outline="#FFFFFF", width=0.7, tags="z_live",
        )
        c.create_line(x_l, tip_y, x_shaft + 36, tip_y, fill=tip_col, width=1.6, tags="z_live")
        lbl_y = tip_y - 11 if tip_y > y_air_top + 20 else tip_y + 12
        c.create_rectangle(x_l + 2, lbl_y - 7, x_l + 60, lbl_y + 7, fill="#111115", outline=tip_col, width=1.2, tags="z_live")
        c.create_text(x_l + 31, lbl_y, text=f"Z={cur_z:+.1f}", fill=tip_col, font=("Consolas", 7, "bold"), tags="z_live")

    # --------------------------------------------------------------------------
    # MÔ PHỎNG CHẠY DAO (PLAY / PAUSE / SCRUB — 60 FPS KHÔNG GIẬT)
    # --------------------------------------------------------------------------
    def _set_scale_value(self, val):
        self._setting_scale_internally = True
        try:
            self.sim_scale.set(val)
        finally:
            self._setting_scale_internally = False

    def _on_sim_scrub(self, val):
        if self._setting_scale_internally or not self.parsed_data:
            return
        self._sim_float = max(0.0, min(1000.0, float(val)))
        self.sim_progress = int(round(self._sim_float))
        self._update_sim_frame()

    def _show_full_toolpath(self):
        self.stop_play()
        self._sim_float = 1000.0
        self.sim_progress = 1000
        self._set_scale_value(1000)
        self._update_sim_frame()

    def toggle_play(self):
        if not self.parsed_data:
            return
        if self.is_playing:
            self.stop_play()
            return
        if self.sim_progress >= 1000:
            self._sim_float = 0.0
            self.sim_progress = 0
            self._set_scale_value(0)
            self._update_sim_frame(force_trail_rebuild=True)
        self.is_playing = True
        self._last_tick_t = time.perf_counter()
        self.btn_play.config(text="⏸")
        self._tick_play()

    def stop_play(self):
        self.is_playing = False
        self._last_tick_t = None
        if self._play_job is not None:
            try:
                self.after_cancel(self._play_job)
            except Exception:
                pass
            self._play_job = None
        if hasattr(self, "btn_play"):
            self.btn_play.config(text="▶")

    def _tick_play(self):
        if not self.is_playing or not self.parsed_data:
            self.stop_play()
            return
        now = time.perf_counter()
        dt = max(0.005, min(0.08, now - (self._last_tick_t or now)))
        self._last_tick_t = now
        # Tốc độ đều theo thời gian thực: 1x chạy trọn tấm trong ~12 giây (0.2x = 60s, 2x = 6s)
        self._sim_float = min(1000.0, self._sim_float + (1000.0 / 12.0) * float(self.sim_speed) * dt)
        self.sim_progress = int(round(self._sim_float))
        self._set_scale_value(self.sim_progress)
        self._update_sim_frame()
        if self._sim_float >= 1000.0:
            self.stop_play()
            return
        self._play_job = self.after(16, self._tick_play)

    # --------------------------------------------------------------------------
    # TƯƠNG TÁC CHUỘT: ZOOM & PAN
    # --------------------------------------------------------------------------
    def _zoom(self, factor):
        if not self.parsed_data:
            return
        self.scale *= factor
        self.redraw()

    def _on_mousewheel(self, event):
        if not self.parsed_data:
            return
        factor = 1.15 if event.delta > 0 else (1.0 / 1.15)
        rel_x = event.x - self._cw_half
        rel_y = event.y - self._ch_half
        self.offset_x = rel_x - factor * (rel_x - self.offset_x)
        self.offset_y = rel_y - factor * (rel_y - self.offset_y)
        self.scale *= factor
        self.redraw()

    def _on_drag_start(self, event):
        self.drag_start = (event.x, event.y)
        self._drag_origin = (event.x, event.y)

    def _on_drag(self, event):
        if self.drag_start and self.parsed_data:
            self.offset_x += event.x - self.drag_start[0]
            self.offset_y += event.y - self.drag_start[1]
            self.drag_start = (event.x, event.y)
            self.redraw()

    def _on_drag_end(self, event):
        origin = self._drag_origin
        self.drag_start = None
        self._drag_origin = None
        if origin and self.parsed_data:
            if math.hypot(event.x - origin[0], event.y - origin[1]) < 5.0:
                self._inspect_point_at(event.x, event.y)

    def _find_anchor_at(self, px, py):
        """Tìm điểm neo gần nhất và luôn lấy ĐỘ SÂU THẤP NHẤT (z_min) của lỗ/hốc tại vị trí đó."""
        if not self.parsed_data:
            return None
        drills = self.parsed_data.get("drill_points", [])
        segs = self.parsed_data.get("segments", [])

        best_drill = None
        best_drill_d = 14.0
        for dx, dy, dz in drills:
            sx, sy = self._to_pixel(dx, dy)
            dist = math.hypot(px - sx, py - sy)
            if dist <= best_drill_d:
                best_drill_d = dist
                best_drill = (dx, dy, dz)

        def _deepest_in_feature(cx_w, cy_w, z_seed, fallback_tool="T0", fallback_line=0, fallback_kind="KHOAN"):
            # Quét toàn bộ điểm khoan & đoạn cắt G01/G02/G03 trong cùng hốc/lỗ (~11px màn hình, tối đa 22mm)
            sx0, sy0 = self._to_pixel(cx_w, cy_w)
            world_rad = max(1.0, min(22.0, 11.0 / max(self.scale, 1e-4)))
            z_min = z_seed
            z_max = z_seed
            deep_tool = fallback_tool
            deep_line = fallback_line
            deep_kind = fallback_kind
            found_cut = False

            for ddx, ddy, ddz in drills:
                if math.hypot(ddx - cx_w, ddy - cy_w) <= 1.2:
                    if ddz <= z_min:
                        z_min = ddz
                    if ddz > z_max:
                        z_max = ddz
                    found_cut = True

            a = self.parsed_data.get("analysis") or {}
            b_top = 0.0 if a.get("datum", "top") == "top" else (a.get("thickness") or 17.5)
            for seg in segs:
                if seg[6] == "G00":
                    continue
                for vx, vy, vz in ((seg[0], seg[1], seg[2]), (seg[3], seg[4], seg[5])):
                    # Khớp chặt quanh tâm điểm neo bằng cả mm lẫn pixel để không nhảy sang lỗ kế bên
                    if math.hypot(vx - cx_w, vy - cy_w) <= world_rad:
                        psx, psy = self._to_pixel(vx, vy)
                        if math.hypot(psx - sx0, psy - sy0) <= 12.0:
                            if not found_cut or vz < z_min - 1e-4:
                                z_min = vz
                                deep_tool = seg[7]
                                deep_line = seg[9]
                                deep_kind = f"KHOAN/{seg[6]}" if fallback_kind.startswith("KHOAN") else seg[6]
                                found_cut = True
                            elif vz <= b_top + 0.05 and vz > z_max:
                                z_max = vz

            # Nếu vẫn chưa tìm thấy tool/line cho z_min (chỉ có trong drill_points)
            if deep_line == 0:
                for seg in segs:
                    if seg[6] != "G00" and math.hypot(seg[3] - cx_w, seg[4] - cy_w) <= 1.5 and abs(seg[5] - z_min) < 0.5:
                        deep_tool, deep_line, deep_kind = seg[7], seg[9], f"KHOAN/{seg[6]}"
                        break

            return {
                "x": cx_w, "y": cy_w, "z": z_min, "z_min": z_min, "z_max": z_max,
                "kind": deep_kind, "tool": deep_tool, "line_no": deep_line,
                "is_drill": fallback_kind.startswith("KHOAN"),
            }

        if best_drill is not None:
            tx, ty, tz = best_drill
            return _deepest_in_feature(tx, ty, tz, fallback_kind="KHOAN")

        best_seg_pt = None
        best_seg_d = 12.0
        for seg in segs:
            if seg[6] == "G00" and not self.show_rapids.get():
                continue
            penalty = 1.8 if seg[6] == "G00" else 0.0
            for vx, vy, vz in ((seg[0], seg[1], seg[2]), (seg[3], seg[4], seg[5])):
                sx, sy = self._to_pixel(vx, vy)
                dist = math.hypot(px - sx, py - sy)
                if dist <= 12.0 and (dist + penalty) < best_seg_d:
                    best_seg_d = dist + penalty
                    best_seg_pt = (vx, vy, vz, seg[6], seg[7], seg[9])

        if best_seg_pt is not None:
            vx, vy, vz, mtn, tl, ln = best_seg_pt
            if mtn == "G00":
                return {
                    "x": vx, "y": vy, "z": vz, "z_min": vz, "z_max": vz,
                    "kind": mtn, "tool": tl, "line_no": ln, "is_drill": False,
                }
            return _deepest_in_feature(vx, vy, vz, fallback_tool=tl, fallback_line=ln, fallback_kind=mtn)
        return None

    def _inspect_point_at(self, px, py):
        """Kích vào điểm neo -> hiện tooltip độ cao Z + đồng bộ kim dao bên cột trái."""
        hit = self._find_anchor_at(px, py)
        self.canvas.delete("inspect_pin")
        if not hit:
            self._inspected_point = None
            self._draw_z_live()
            self._update_dim_labels()
            return
        self._inspected_point = hit
        self._draw_inspect_pin(hit)

    def _draw_inspect_pin(self, hit):
        """Vẽ dấu tâm + hộp thông số Z ngay cạnh điểm neo được kích."""
        self.canvas.delete("inspect_pin")
        sx, sy = self._to_pixel(hit["x"], hit["y"])
        cw = self.canvas.winfo_width() or 400
        ch = self.canvas.winfo_height() or 300
        a = self.parsed_data.get("analysis") or {}
        datum = a.get("datum", "top")
        thk = a.get("thickness") or 17.5
        b_top = 0.0 if datum == "top" else thk
        z_val = hit["z"]
        depth = max(0.0, b_top - z_val)
        is_above = z_val > b_top + 0.05
        is_rapid = hit["kind"] == "G00"
        col = COLOR_CUT_ABOVE if is_above else (T.RAPID_COLOR if is_rapid else "#FACC15")

        # Vòng tâm ngắm tại điểm neo
        self.canvas.create_oval(sx - 9, sy - 9, sx + 9, sy + 9, outline=col, width=2, tags="inspect_pin")
        self.canvas.create_oval(sx - 3, sy - 3, sx + 3, sy + 3, fill=col, outline="#FFFFFF", tags="inspect_pin")
        self.canvas.create_line(sx - 13, sy, sx + 13, sy, fill=col, width=1, tags="inspect_pin")
        self.canvas.create_line(sx, sy - 13, sx, sy + 13, fill=col, width=1, tags="inspect_pin")

        # Nội dung tooltip rõ ràng (luôn ưu tiên hiển thị Z thấp nhất / sâu nhất)
        if abs(hit["z_max"] - hit["z_min"]) > 0.05:
            z_line = f"Z đáy: {z_val:+.2f} mm (từ {hit['z_max']:+.1f})"
        else:
            z_line = f"Z đáy: {z_val:+.2f} mm"
        state_txt = f"⚠ Cao +{z_val - b_top:.2f}mm" if is_above else f"Sâu nhất: {depth:.2f} mm"
        lines = [
            z_line,
            state_txt,
            f"X:{hit['x']:.1f}  Y:{hit['y']:.1f}",
            f"{hit['kind']} • {hit['tool']} • Dòng {hit['line_no']}",
        ]
        box_w, box_h = 168, 62
        tx = sx + 14 if sx + 14 + box_w < cw - 6 else sx - 14 - box_w
        ty = sy - box_h - 8 if sy - box_h - 8 > 6 else sy + 14
        tx = max(6, min(tx, cw - box_w - 6))
        ty = max(6, min(ty, ch - box_h - 6))

        self.canvas.create_rectangle(
            tx, ty, tx + box_w, ty + box_h,
            fill="#14141A", outline=col, width=1.4, tags="inspect_pin",
        )
        self.canvas.create_text(
            tx + 7, ty + 6, text="\n".join(lines),
            fill="#F4F4F5", font=("Consolas", 7, "bold"), anchor="nw", tags="inspect_pin",
        )

        # Đồng bộ luôn trục dao bên cột Chiều cao dao sang đúng cao độ Z của điểm neo!
        self._draw_z_live(cur_z=z_val, is_bad=is_above, is_rapid=is_rapid)
        self.lbl_dims.config(
            text=f"Điểm neo | {z_line} ({state_txt}) | X:{hit['x']:.1f} Y:{hit['y']:.1f} | {hit['tool']} Dòng {hit['line_no']}"
        )

    def _on_resize(self, event=None):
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
