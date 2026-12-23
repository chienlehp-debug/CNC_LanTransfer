# -*- coding: utf-8 -*-
"""
LNC Client: Module chuyên dụng kết nối và đồng bộ tệp máy CNC LNC Technology (IP: 192.168.1.145).
Giao tiếp TRỰC TIẾP qua 32-bit LncBridge và scif_dll.dll:
- Đồng bộ danh sách tệp thật 100% từ bộ nhớ máy CNC (Real-time synchronization).
- Xóa tệp trực tiếp trên máy CNC khi người dùng thao tác.
- Truyền tệp (.nc, .tap, .gcode) và thư mục từ PC sang máy CNC thật.
- Tải tệp từ máy CNC về máy tính nguyên vẹn 100% nội dung G-code.
- Tuyệt đối KHÔNG dùng dữ liệu giả lập (mock cache).
"""

import concurrent.futures
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

DEFAULT_CNC_STAGING = Path.home() / "Desktop" / "LanCNC"

def get_resource_dir():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent.parent

def get_app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent

PROJECT_ROOT = get_resource_dir()
ENGINE_DIR = PROJECT_ROOT / "lnc_engine"
CACHE_DIR = Path.home() / "AppData" / "Local" / ".mn_syn_cache"


def _get_subprocess_flags():
    """
    Trả về startupinfo và creationflags chuẩn để ẩn hoàn toàn 100% cửa sổ Console đen (CMD),
    ngăn không cho Windows nháy cửa sổ hoặc hiện lên màn hình khi gọi lệnh ngầm.
    """
    startupinfo = None
    creationflags = 0
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return startupinfo, creationflags


class LNCClient:
    MAX_NAME_BYTES = 31
    MAX_ROOT_FOLDER_BYTES = 21  # ncfiles_0/ (10) + 21 = 31

    def __init__(self, host="192.168.1.145", staging_dir=None, timeout=3.0, password="1111"):
        self.host = host.strip() or "192.168.1.145"
        self.staging_dir = Path(staging_dir) if staging_dir else DEFAULT_CNC_STAGING
        self.timeout = timeout
        self.password = password
        self.last_error = ""
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.bridge_exe, self.bridge_cwd = self._find_bridge()

    @staticmethod
    def to_ascii_safe(text):
        """Chuyển tiếng Việt có dấu / ký tự đặc biệt sang ASCII chuẩn máy CNC LNC."""
        if not text:
            return ""
        s = text.replace("đ", "d").replace("Đ", "D")
        s = unicodedata.normalize("NFD", s)
        out = []
        for ch in s:
            if unicodedata.category(ch) == "Mn":
                continue
            if ch in '/\\:*?"<>|':
                ch = "_"
            if 0x20 <= ord(ch) <= 0x7E:
                out.append(ch)
        res = "".join(out).strip()
        while "  " in res:
            res = res.replace("  ", " ")
        return res

    @classmethod
    def _normalize_base_parent(cls, parent_folder="ncfiles_0"):
        clean_parent = str(parent_folder or "ncfiles_0").replace("\\", "/").strip("/")
        if not clean_parent or clean_parent == "ncfiles_0":
            return "ncfiles_0"
        if clean_parent.startswith("ncfiles_0/"):
            return clean_parent
        return f"ncfiles_0/{clean_parent}"

    @classmethod
    def validate_lnc_name(cls, name, max_len=31, is_folder=False):
        """Kiểm tra tên đích ASCII chuẩn LNC: không rỗng, không dấu, không ký tự cấm, <= max_len byte."""
        val = (name or "").strip()
        if not val:
            return False, "Tên không được để trống."
        if max_len < 1:
            return False, "Đường dẫn thư mục cha đã chạm giới hạn 31 byte LNC."
        if not val.isascii() or any(ord(c) < 0x20 or ord(c) > 0x7E for c in val):
            return False, "Chỉ cho phép ký tự ASCII không dấu (không tiếng Việt có dấu)."
        forbidden = '<>:"|?*' if is_folder else '/\\:*?"<>|'
        if any(c in forbidden for c in val):
            return False, f"Chứa ký tự không hợp lệ ({forbidden})."
        if not is_folder and ("/" in val or "\\" in val):
            return False, "Tên tệp không được chứa '/' hoặc '\\'."
        byte_len = len(val.encode("utf-8"))
        if byte_len > max_len:
            return False, f"Độ dài {byte_len} byte vượt giới hạn {max_len} byte."
        return True, ""

    @classmethod
    def _make_unique_name(cls, candidate, max_len, used_set, is_file=False):
        """Đảm bảo tên rút gọn không trùng nhau trong cùng thư mục (vẫn giữ <= max_len byte)."""
        key = candidate.lower()
        if key not in used_set:
            used_set.add(key)
            return candidate
        dot_idx = candidate.rfind(".") if is_file else -1
        ext = candidate[dot_idx:] if (0 < dot_idx and len(candidate) - dot_idx <= 8) else ""
        stem = candidate[: -len(ext)] if ext else candidate
        idx = 2
        while True:
            suf = f"_{idx}"
            keep = max(1, max_len - len(ext) - len(suf))
            new_name = (stem[:keep].rstrip("_ ") or stem[:keep]) + suf + ext
            if new_name.lower() not in used_set:
                used_set.add(new_name.lower())
                return new_name
            idx += 1

    @classmethod
    def inspect_lnc_upload_names(cls, paths, parent_folder="ncfiles_0"):
        """Quét trước toàn bộ thư mục/tệp sẽ nạp lên LNC; trả về danh sách mục vượt 31 byte hoặc non-ASCII."""
        base_parent = cls._normalize_base_parent(parent_folder)
        avail_root = max(0, cls.MAX_NAME_BYTES - len(base_parent.encode("utf-8")) - 1)
        items = []
        used_roots = set()
        used_batch_files = set()

        for raw_p in paths:
            p = Path(raw_p)
            if not p.exists():
                continue

            if p.is_dir():
                root_key = str(p.resolve())
                root_name = p.name
                root_bytes = len(root_name.encode("utf-8"))
                root_ascii = root_name.isascii()
                root_exceeds = (not root_ascii) or (root_bytes > avail_root)

                if root_exceeds:
                    sug_root = cls.normalize_folder_name(root_name, max_len=max(1, avail_root)) if avail_root >= 1 else ""
                    if sug_root:
                        sug_root = cls._make_unique_name(sug_root, max(1, avail_root), used_roots, is_file=False)
                    reason = "Chứa dấu tiếng Việt" if not root_ascii else f"{len((base_parent + '/' + root_name).encode('utf-8'))}/31 byte"
                    items.append({
                        "kind": "root_folder",
                        "folder_root": root_key,
                        "map_key": "ROOT",
                        "source_path": root_key,
                        "display_name": root_name,
                        "parent_prefix": f"{base_parent}/",
                        "max_len": avail_root,
                        "current_len": root_bytes,
                        "suggested": sug_root,
                        "reason": reason,
                        "flatten_hint": avail_root < 1,
                    })
                    eff_root_name = sug_root
                else:
                    used_roots.add(root_name.lower())
                    eff_root_name = root_name

                eff_root_remote = f"{base_parent}/{eff_root_name}" if eff_root_name else base_parent
                avail_sub = max(0, cls.MAX_NAME_BYTES - len(eff_root_remote.encode("utf-8")) - 1)

                # Quét thư mục con có chứa tệp
                seen_dirs = set()
                used_sub_by_parent = {}
                used_files_by_dir = {}
                for f in sorted(p.rglob("*")):
                    if not f.is_file():
                        continue
                    rel_path = str(f.relative_to(p)).replace("\\", "/")
                    rel_dir = str(f.parent.relative_to(p)).replace("\\", "/") if f.parent != p else ""

                    if rel_dir and rel_dir not in seen_dirs:
                        seen_dirs.add(rel_dir)
                        full_sub_remote = f"{eff_root_remote}/{rel_dir}"
                        sub_bytes = len(rel_dir.encode("utf-8"))
                        sub_ascii = rel_dir.isascii()
                        if (not sub_ascii) or (len(full_sub_remote.encode("utf-8")) > cls.MAX_NAME_BYTES):
                            if avail_sub >= 5:
                                segs = [s for s in rel_dir.split("/") if s]
                                sug_segs = []
                                cur_rem = avail_sub
                                cur_parent = eff_root_remote
                                for si, seg in enumerate(segs):
                                    reserve = (len(segs) - si - 1) * 4
                                    seg_limit = max(3, cur_rem - reserve)
                                    used_s = used_sub_by_parent.setdefault(cur_parent.lower(), set())
                                    short_s = cls.normalize_folder_name(seg, max_len=seg_limit)
                                    short_s = cls._make_unique_name(short_s, seg_limit, used_s, is_file=False)
                                    sug_segs.append(short_s)
                                    cur_parent = f"{cur_parent}/{short_s}"
                                    cur_rem = max(0, cls.MAX_NAME_BYTES - len(cur_parent.encode("utf-8")) - 1)
                                    if cur_rem < 3:
                                        break
                                sug_sub = "/".join(sug_segs)
                                flatten_hint = False
                            else:
                                sug_sub = ""
                                flatten_hint = True
                            reason = "Chứa dấu tiếng Việt" if not sub_ascii else f"{len(full_sub_remote.encode('utf-8'))}/31 byte"
                            items.append({
                                "kind": "subfolder",
                                "folder_root": root_key,
                                "map_key": f"DIR:{rel_dir}",
                                "source_path": str(f.parent.resolve()),
                                "display_name": f"{root_name}/{rel_dir}",
                                "parent_prefix": f"{eff_root_remote}/",
                                "max_len": avail_sub,
                                "current_len": sub_bytes,
                                "suggested": sug_sub,
                                "reason": reason,
                                "flatten_hint": flatten_hint,
                            })

                    used_set = used_files_by_dir.setdefault(rel_dir.lower(), set())
                    fn = f.name
                    fn_bytes = len(fn.encode("utf-8"))
                    fn_ascii = fn.isascii()
                    if (not fn_ascii) or (fn_bytes > cls.MAX_NAME_BYTES):
                        sug_fn = cls.normalize_file_name(fn, max_len=cls.MAX_NAME_BYTES)
                        sug_fn = cls._make_unique_name(sug_fn, cls.MAX_NAME_BYTES, used_set, is_file=True)
                        reason = "Chứa dấu tiếng Việt" if not fn_ascii else f"{fn_bytes}/31 byte"
                        items.append({
                            "kind": "file",
                            "folder_root": root_key,
                            "map_key": f"FILE:{rel_path}",
                            "source_path": str(f.resolve()),
                            "display_name": f"{root_name}/{rel_path}" if rel_dir else f"{root_name}/{fn}",
                            "parent_prefix": "",
                            "max_len": cls.MAX_NAME_BYTES,
                            "current_len": fn_bytes,
                            "suggested": sug_fn,
                            "reason": reason,
                            "flatten_hint": False,
                        })
                    else:
                        used_set.add(fn.lower())
            else:
                fn = p.name
                fn_bytes = len(fn.encode("utf-8"))
                fn_ascii = fn.isascii()
                if (not fn_ascii) or (fn_bytes > cls.MAX_NAME_BYTES):
                    sug_fn = cls.normalize_file_name(fn, max_len=cls.MAX_NAME_BYTES)
                    sug_fn = cls._make_unique_name(sug_fn, cls.MAX_NAME_BYTES, used_batch_files, is_file=True)
                    reason = "Chứa dấu tiếng Việt" if not fn_ascii else f"{fn_bytes}/31 byte"
                    items.append({
                        "kind": "file",
                        "folder_root": "",
                        "map_key": f"FILE:{str(p.resolve())}",
                        "source_path": str(p.resolve()),
                        "display_name": fn,
                        "parent_prefix": "",
                        "max_len": cls.MAX_NAME_BYTES,
                        "current_len": fn_bytes,
                        "suggested": sug_fn,
                        "reason": reason,
                        "flatten_hint": False,
                    })
                else:
                    used_batch_files.add(fn.lower())

        return items

    @staticmethod
    def _write_name_map(name_map):
        """Ghi bảng ánh xạ đổi tên (key\\tvalue) ra file tạm UTF-8 cho LncBridge.exe."""
        if not name_map:
            return None
        import tempfile
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, suffix=".tsv") as tf:
            for k, v in name_map.items():
                clean_k = str(k).replace("\t", " ").replace("\r", "").replace("\n", "")
                clean_v = str(v).replace("\t", " ").replace("\r", "").replace("\n", "")
                if clean_k and clean_v:
                    tf.write(f"{clean_k}\t{clean_v}\n")
            return tf.name

    @classmethod
    def folder_exceeds_lnc_limit(cls, local_folder_path, parent_folder="ncfiles_0"):
        """Kiểm tra thư mục hoặc thư mục con có vượt giới hạn 31 byte ASCII của scif_dll.dll hay không."""
        src = Path(local_folder_path)
        clean_parent = str(parent_folder or "ncfiles_0").replace("\\", "/").strip("/")
        if not clean_parent or clean_parent == "ncfiles_0":
            base_parent = "ncfiles_0"
        elif clean_parent.startswith("ncfiles_0/"):
            base_parent = clean_parent
        else:
            base_parent = f"ncfiles_0/{clean_parent}"

        root_remote = f"{base_parent}/{src.name}"
        if not src.name.isascii():
            return True, f"Tên thư mục '{src.name}' chứa ký tự có dấu/non-ASCII"
        if len(root_remote.encode("utf-8")) > cls.MAX_NAME_BYTES:
            return True, f"Đường dẫn '{root_remote}' ({len(root_remote.encode('utf-8'))} byte) vượt giới hạn 31 byte của LNC scif_dll.dll"

        if src.exists() and src.is_dir():
            for sub in src.rglob("*"):
                if not sub.is_dir():
                    continue
                rel_dir = str(sub.relative_to(src)).replace("\\", "/")
                full_remote = f"{root_remote}/{rel_dir}"
                if not rel_dir.isascii():
                    return True, f"Thư mục con '{rel_dir}' chứa ký tự có dấu/non-ASCII"
                if len(full_remote.encode("utf-8")) > cls.MAX_NAME_BYTES:
                    return True, f"Thư mục con '{full_remote}' ({len(full_remote.encode('utf-8'))} byte) vượt giới hạn 31 byte của LNC scif_dll.dll"
        return False, ""

    @classmethod
    def normalize_folder_name(cls, folder_name, max_len=21):
        """[Tương thích ngược] Tính tên rút gọn <= 21 ký tự; luồng nạp chính KHÔNG tự động rút gọn thư mục."""
        clean = cls.to_ascii_safe(folder_name).strip(".")
        if not clean:
            return "DIR"
        if len(clean) <= max_len:
            return clean
        if max_len <= 5:
            return clean[:max_len].rstrip()
        tail_len = min(8, max(3, max_len // 3))
        tail = clean[-tail_len:].lstrip("_ ") or clean[-tail_len:]
        head_len = max_len - len(tail) - 1
        if head_len < 2:
            return clean[:max_len].rstrip()
        head = clean[:head_len].rstrip("_ ") or clean[:head_len]
        combined = f"{head}~{tail}"
        return combined[:max_len]

    @classmethod
    def normalize_file_name(cls, file_name, max_len=31):
        """Rút gọn tên tệp khớp chuẩn tối đa <= 31 ký tự của LncBridge, giữ nguyên đuôi .nc."""
        ascii_name = cls.to_ascii_safe(file_name) or "file.nc"
        dot_idx = ascii_name.rfind(".")
        ext = ascii_name[dot_idx:] if (0 < dot_idx and len(ascii_name) - dot_idx <= 8) else ""
        stem = ascii_name[: -len(ext)] if ext else ascii_name
        if not stem:
            stem = "file"
        max_stem = max(2, max_len - len(ext))
        if len(stem) <= max_stem:
            return stem + ext
        if max_stem <= 5:
            return stem[:max_stem].rstrip() + ext
        tail_len = min(10, max(4, max_stem // 3))
        tail = stem[-tail_len:].lstrip("_ ") or stem[-tail_len:]
        head_len = max_stem - len(tail) - 1
        if head_len < 2:
            return stem[:max_stem].rstrip() + ext
        head = stem[:head_len].rstrip("_ ") or stem[:head_len]
        combined = f"{head}~{tail}"
        return combined[:max_stem] + ext

    def _find_bridge(self):
        """Tìm tệp LncBridge.exe và thư mục chứa scif_dll.dll."""
        res_dir = get_resource_dir()
        app_dir = get_app_dir()
        candidates = [
            (res_dir / "lnc_engine" / "LncBridge.exe", res_dir / "lnc_engine"),
            (app_dir / "lnc_engine" / "LncBridge.exe", app_dir / "lnc_engine"),
            (res_dir / "LncBridge.exe", res_dir),
            (app_dir / "LncBridge.exe", app_dir),
            (CACHE_DIR / "LncBridge.exe", CACHE_DIR),
        ]
        for exe, cwd in candidates:
            if exe.exists() and (cwd / "scif_dll.dll").exists():
                return exe, cwd
        # Fallback to ENGINE_DIR
        return res_dir / "lnc_engine" / "LncBridge.exe", res_dir / "lnc_engine"

    def _run_bridge(self, cmd_args, timeout=35):
        """Thực thi LncBridge.exe và phân tích kết quả JSON trả về."""
        if not self.bridge_exe.exists():
            return False, {"success": False, "error": f"Không tìm thấy LncBridge.exe tại {self.bridge_exe}"}

        full_cmd = [str(self.bridge_exe)] + cmd_args
        startupinfo, creationflags = _get_subprocess_flags()
        try:
            res = subprocess.run(
                full_cmd,
                cwd=str(self.bridge_cwd),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                startupinfo=startupinfo,
                creationflags=creationflags
            )
            stdout = res.stdout.strip()
            # Trích xuất dòng JSON cuối cùng
            json_line = None
            for line in reversed(stdout.splitlines()):
                line_str = line.strip()
                if line_str.startswith("{") and line_str.endswith("}"):
                    json_line = line_str
                    break

            if json_line:
                data = json.loads(json_line)
                return data.get("success", False), data
            else:
                return False, {"success": False, "error": stdout or "LncBridge không trả về dữ liệu."}
        except subprocess.TimeoutExpired:
            return False, {"success": False, "error": f"Hết thời gian chờ phản hồi từ máy CNC ({timeout}s)."}
        except Exception as e:
            return False, {"success": False, "error": f"Lỗi thực thi LncBridge: {str(e)}"}

    def _run_bridge_stream(self, cmd_args, line_callback=None, cancel_event=None, timeout=300):
        """Thực thi LncBridge.exe và stream từng dòng JSON tiến trình trong một phiên."""
        if not self.bridge_exe.exists():
            return False, {"success": False, "error": f"Không tìm thấy LncBridge.exe tại {self.bridge_exe}"}

        full_cmd = [str(self.bridge_exe)] + cmd_args
        startupinfo, creationflags = _get_subprocess_flags()
        try:
            proc = subprocess.Popen(
                full_cmd,
                cwd=str(self.bridge_cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                startupinfo=startupinfo,
                creationflags=creationflags
            )

            last_json = None
            start_time = time.time()
            while True:
                if cancel_event and cancel_event.is_set():
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    return False, {"success": False, "error": "Đã hủy bởi người dùng."}

                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.01)
                    continue

                line_str = line.strip()
                if line_str.startswith("{") and line_str.endswith("}"):
                    try:
                        data = json.loads(line_str)
                        if data.get("progress"):
                            if line_callback:
                                line_callback(data)
                        else:
                            last_json = data
                    except Exception:
                        pass

                if time.time() - start_time > timeout:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    return False, {"success": False, "error": f"Hết thời gian chờ phản hồi từ CNC ({timeout}s)."}

            proc.wait()
            if last_json:
                return last_json.get("success", False), last_json
            return False, {"success": False, "error": "LncBridge không trả về dữ liệu kết quả."}
        except Exception as e:
            return False, {"success": False, "error": f"Lỗi thực thi LncBridge: {str(e)}"}

    # --------------------------------------------------------------------------
    # KIỂM TRA KẾT NỐI & CHẨN ĐOÁN MẠNG LAN
    # --------------------------------------------------------------------------
    @staticmethod
    def ping_host(host, timeout_ms=1200):
        """Kiểm tra ping ICMP vật lý đến host."""
        startupinfo, creationflags = _get_subprocess_flags()
        try:
            res = subprocess.run(
                ["ping", "-n", "1", "-w", str(timeout_ms), str(host).strip()],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=2.5,
                startupinfo=startupinfo,
                creationflags=creationflags
            )
            return res.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_local_ips():
        """Lấy danh sách địa chỉ IP cục bộ trên tất cả card mạng của máy tính này."""
        ips = []
        try:
            hostname = socket.gethostname()
            for ip in socket.gethostbyname_ex(hostname)[2]:
                if not ip.startswith("127."):
                    ips.append(ip)
        except Exception:
            pass
        return ips

    @classmethod
    def check_subnet(cls, target_ip):
        """Kiểm tra xem target_ip có cùng dải subnet mạng (/24) với máy tính không."""
        clean_ip = str(target_ip).strip()
        local_ips = cls.get_local_ips()
        if not local_ips or not clean_ip:
            return True, "Không xác định", local_ips

        target_parts = clean_ip.split(".")
        if len(target_parts) != 4:
            return False, "Địa chỉ IP không đúng định dạng", local_ips

        target_prefix = ".".join(target_parts[:3])
        matches = [lip for lip in local_ips if ".".join(lip.split(".")[:3]) == target_prefix]
        if matches:
            return True, f"Cùng dải mạng với {matches[0]}", local_ips
        else:
            return False, f"Lệch dải mạng (PC: {', '.join(local_ips)} != CNC: {clean_ip})", local_ips

    @classmethod
    def scan_network_cnc(cls, timeout_sec=2.5):
        """Dò tìm các máy CNC đang kết nối trong mạng LAN qua bảng ARP và cổng dịch vụ."""
        candidates = []
        startupinfo, creationflags = _get_subprocess_flags()
        try:
            res = subprocess.run(
                ["arp", "-a"],
                stdout=subprocess.PIPE,
                text=True,
                timeout=timeout_sec,
                startupinfo=startupinfo,
                creationflags=creationflags
            )
            for line in res.stdout.splitlines():
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F\-]{17})", line)
                if m:
                    ip, mac = m.group(1), m.group(2)
                    if not (ip.endswith(".255") or ip.startswith(("224.", "239.", "127.", "255."))):
                        candidates.append((ip, mac))
        except Exception:
            pass

        # Thêm các IP CNC phổ biến nếu chưa có trong ARP
        local_ips = cls.get_local_ips()
        for lip in local_ips:
            prefix = ".".join(lip.split(".")[:3])
            for last in ("145", "146", "147", "100", "105", "200"):
                cand_ip = f"{prefix}.{last}"
                if not any(c[0] == cand_ip for c in candidates):
                    candidates.append((cand_ip, "Unknown"))

        detected = []

        def _probe(item):
            ip, mac = item
            for port, ptype, proto_key in [
                (5555, "LNC Controller (Bảo Nguyên)", "lnc"),
                (445, "Syntec / Shanlong (Tân Đài)", "smb"),
                (2100, "LNC FTP Service", "lnc"),
                (21, "Máy Phay / Tiện CNC (FTP)", "ftp")
            ]:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(0.35)
                    r = s.connect_ex((ip, port))
                    s.close()
                    if r == 0:
                        return {"ip": ip, "mac": mac, "port": port, "type": ptype, "protocol": proto_key}
                except Exception:
                    pass
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=30) as executor:
            for res_item in executor.map(_probe, candidates):
                if res_item and not any(d["ip"] == res_item["ip"] for d in detected):
                    detected.append(res_item)

        return detected

    def test_connection(self):
        """Kiểm tra máy CNC tại địa chỉ IP chỉ định với chẩn đoán chi tiết mạng."""
        ip = self.host.strip()
        if not ip:
            return False, "Chưa nhập địa chỉ IP của máy CNC!"

        # 1. Kiểm tra dải mạng giữa PC và Máy CNC
        is_same_subnet, subnet_msg, local_ips = self.check_subnet(ip)
        if not is_same_subnet and local_ips:
            return False, (
                f"LỆCH DẢI MẠNG (Subnet Mismatch):\n"
                f"• IP Máy tính hiện tại: {', '.join(local_ips)}\n"
                f"• IP Máy CNC nhập vào: {ip}\n\n"
                f"⚠️ Máy tính và máy CNC không cùng dải mạng nên không thể nhìn thấy nhau!\n"
                f"👉 Khắc phục: Vào Network Connections trên máy tính -> Đặt IP card mạng LAN về cùng dải mạng với máy CNC (ví dụ: {'.'.join(ip.split('.')[:3])}.100)."
            )

        # 2. Kiểm tra Ping ICMP vật lý
        ping_ok = self.ping_host(ip, timeout_ms=1200)

        # 3. Kiểm tra các cổng dịch vụ CNC song song (LNC 5555/2100, Syntec 445, FTP 21)
        active_ports = []
        checks = [
            (5555, "LNC Comm Protocol"),
            (2100, "LNC FTP Service"),
            (502, "Modbus Controller"),
            (445, "Windows Share SMB (Syntec)"),
            (21, "FTP CNC"),
        ]

        def _check_port(p_info):
            port, label = p_info
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.7)
                res = s.connect_ex((ip, port))
                s.close()
                if res == 0:
                    return (port, label)
            except Exception:
                pass
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            for p_res in executor.map(_check_port, checks):
                if p_res:
                    active_ports.append(p_res)

        # 4. Kiểm tra handshake LNC thật qua LncBridge
        if any(p[0] in (5555, 2100) for p in active_ports) or ping_ok:
            ok, data = self._run_bridge(["test", ip], timeout=5)
            if ok:
                port_desc = ", ".join([f"Cổng {p[0]} ({p[1]})" for p in active_ports])
                return True, f"Máy CNC LNC ({ip}) kết nối THÀNH CÔNG! ({port_desc or 'Giao thức LNC'})"

        # Nếu có mở cổng 445 (Syntec / SMB) mà không phải LNC:
        if any(p[0] == 445 for p in active_ports) and not any(p[0] == 5555 for p in active_ports):
            return False, (
                f"Máy CNC tại ({ip}) đang mở cổng 445 (Chuẩn Syntec / Shanlong), không phải chuẩn LNC.\n"
                f"👉 Vui lòng đổi ô 'Hệ điều khiển' sang 'Windows Share SMB (Port 445)' để kết nối!"
            )

        # Nếu có mở cổng 21 (FTP):
        if any(p[0] == 21 for p in active_ports) and not any(p[0] == 5555 for p in active_ports):
            return False, (
                f"Máy CNC tại ({ip}) đang mở cổng 21 (Chuẩn FTP), không phải chuẩn LNC.\n"
                f"👉 Vui lòng đổi ô 'Hệ điều khiển' sang 'FTP Service (Port 21)' để kết nối!"
            )

        # Nếu ping thành công nhưng cổng LNC chưa mở:
        if ping_ok:
            return False, (
                f"Máy CNC ({ip}) CÓ phản hồi Ping mạng LAN, nhưng cổng điều khiển (5555) chưa mở.\n"
                f"Vui lòng kiểm tra màn hình máy CNC xem phần mềm điều khiển LNC đã khởi động xong chưa."
            )

        # Không ping được và không mở cổng nào:
        return False, (
            f"Không thể kết nối tới máy CNC ({ip}).\n"
            f"• Máy CNC đang tắt nguồn hoặc chưa cắm cáp mạng LAN.\n"
            f"• Hoặc IP máy tính ({', '.join(local_ips)}) và máy CNC ({ip}) chưa thông mạng."
        )

    # --------------------------------------------------------------------------
    # QUẢN LÝ TỆP TRÊN MÁY CNC (CNC SIDE) - ĐỒNG BỘ THẬT 100%
    # --------------------------------------------------------------------------
    def list_cnc_files(self, remote_folder="ncfiles_0"):
        """Lấy danh sách các tệp và thư mục ĐANG CÓ THỰC TẾ trong bộ nhớ máy CNC."""
        self.last_error = ""
        folder = remote_folder if remote_folder and remote_folder != "/" else "ncfiles_0"
        ok, data = self._run_bridge(["list", self.host, folder], timeout=12)
        if ok and "files" in data:
            return data["files"]

        self.last_error = data.get("error", "")
        # Nếu không kết nối được hoặc máy tắt, trả về danh sách rỗng (tuyệt đối không hiển thị tệp giả!)
        return []

    def mkdir_cnc(self, remote_folder):
        """Tạo thư mục mới trên máy CNC."""
        clean = remote_folder.strip().lstrip("/")
        ok, data = self._run_bridge(["mkdir", self.host, clean], timeout=10)
        return ok, data.get("message", data.get("error", ""))

    def delete_cnc_file(self, name, remote_folder="ncfiles_0", is_folder=False, progress_callback=None):
        """Xóa tệp hoặc toàn bộ thư mục trực tiếp trong bộ nhớ máy CNC qua giao thức LNC."""
        clean_name = name.strip().lstrip("/")
        folder = remote_folder if remote_folder and remote_folder != "/" else "ncfiles_0"

        if is_folder or name.startswith("/"):
            # Gọi lệnh delete_folder của LncBridge - xóa đệ quy siêu tốc, sạch 100% cả thư mục cha và file con trong 1 kết nối duy nhất!
            target_sub = f"{folder}/{clean_name}" if folder != "ncfiles_0" else clean_name
            ok, data = self._run_bridge_stream(
                ["delete_folder", self.host, target_sub],
                line_callback=progress_callback,
                timeout=60
            )
            # Nếu máy CNC vừa bận đóng kết nối cũ, tự động thử lại 1 lần sau 1s
            if not ok and "Khong the ket noi" in data.get("error", ""):
                time.sleep(1.0)
                ok, data = self._run_bridge_stream(
                    ["delete_folder", self.host, target_sub],
                    line_callback=progress_callback,
                    timeout=60
                )

            if ok:
                del_files = data.get("deleted_files", 0)
                msg = data.get("message", f"Đã xóa sạch thư mục '{clean_name}' và {del_files} tệp bên trong thành công!")
                return True, msg
            else:
                err = data.get("error", "Lỗi không xác định khi xóa thư mục trên CNC")
                return False, f"Không thể xóa thư mục '{clean_name}': {err}"

        ok, data = self._run_bridge(["delete", self.host, folder, clean_name], timeout=15)
        if not ok and "Khong the ket noi" in data.get("error", ""):
            time.sleep(1.0)
            ok, data = self._run_bridge(["delete", self.host, folder, clean_name], timeout=15)

        if ok:
            return True, data.get("message", f"Đã xóa '{clean_name}' trên máy CNC thành công.")
        else:
            err = data.get("error", "Lỗi không xác định khi xóa trên CNC")
            return False, f"Không thể xóa '{clean_name}' trên CNC: {err}"

    def delete_cnc_batch(self, names, remote_folder="ncfiles_0", progress_callback=None):
        """Xóa nhiều tệp cùng lúc trên máy CNC trong một kết nối duy nhất (cực nhanh)."""
        if not names:
            return True, "Không có tệp nào để xóa."
        clean_names = [n.strip().lstrip("/") for n in names if n.strip()]
        folder = remote_folder if remote_folder and remote_folder != "/" else "ncfiles_0"
        files_arg = ";".join(clean_names)
        ok, data = self._run_bridge_stream(
            ["delete_batch", self.host, folder, files_arg],
            line_callback=progress_callback,
            timeout=60
        )
        if not ok and "Khong the ket noi" in data.get("error", ""):
            time.sleep(1.0)
            ok, data = self._run_bridge_stream(
                ["delete_batch", self.host, folder, files_arg],
                line_callback=progress_callback,
                timeout=60
            )

        if ok:
            del_count = data.get("deleted", len(clean_names))
            return True, data.get("message", f"Đã xóa {del_count} tệp trên máy CNC thành công!")
        else:
            err = data.get("error", "Lỗi khi xóa tệp hàng loạt")
            return False, f"Lỗi xóa hàng loạt: {err}"

    def download_file_to_pc(self, name, dest_dir=None, remote_folder="ncfiles_0"):
        """Tải tệp từ máy CNC về máy tính nguyên vẹn 100% nội dung G-Code."""
        target_dir = Path(dest_dir) if dest_dir else self.staging_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        clean_name = name.strip().lstrip("/")
        local_dest = target_dir / Path(clean_name).name
        folder = remote_folder if remote_folder and remote_folder != "/" else "ncfiles_0"

        ok, data = self._run_bridge(["download", self.host, folder, clean_name, str(local_dest)], timeout=30)
        if ok:
            sz = data.get("size", local_dest.stat().st_size if local_dest.exists() else 0)
            return True, f"Đã tải tệp '{local_dest.name}' ({sz:,} bytes) về PC thành công."
        else:
            err = data.get("error", "Lỗi khi tải tệp từ CNC")
            return False, f"Không thể tải '{clean_name}': {err}"

    def download_folder_to_pc(self, folder_name, dest_dir=None, progress_callback=None):
        """Tải toàn bộ thư mục từ máy CNC về máy tính."""
        clean_folder = folder_name.strip().lstrip("/")
        files = self.list_cnc_files(clean_folder)
        if not files:
            return False, f"Thư mục '{clean_folder}' rỗng hoặc không có tệp nào trên CNC."

        local_target = (Path(dest_dir) if dest_dir else self.staging_dir) / clean_folder
        local_target.mkdir(parents=True, exist_ok=True)

        downloaded = 0
        total = len(files)
        for idx, f in enumerate(files, 1):
            fn = f["name"].strip().lstrip("/")
            if f.get("is_folder"):
                continue
            if progress_callback:
                progress_callback(idx, total, f"{clean_folder}/{fn}")
            ok, msg = self.download_file_to_pc(fn, dest_dir=local_target, remote_folder=clean_folder)
            if ok:
                downloaded += 1

        return True, f"Đã tải thành công {downloaded}/{total} tệp trong thư mục '{clean_folder}' về máy tính:\n{local_target}"

    # --------------------------------------------------------------------------
    # QUẢN LÝ TỆP TRÊN MÁY TÍNH (PC SIDE)
    # --------------------------------------------------------------------------
    def list_local_files(self, folder_path=None):
        """Lấy danh sách các tệp và thư mục trong thư mục làm việc của máy tính (tối ưu tốc độ cao bằng os.scandir)."""
        folder = Path(folder_path) if folder_path else self.staging_dir
        folder.mkdir(parents=True, exist_ok=True)

        items = []
        try:
            with os.scandir(str(folder)) as it:
                raw_entries = list(it)

            # Sắp xếp: Thư mục lên đầu, theo thứ tự bảng chữ cái không phân biệt hoa thường
            raw_entries.sort(key=lambda x: (not x.is_dir(), x.name.lower()))

            for entry in raw_entries:
                try:
                    stat = entry.stat()
                    mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y/%m/%d %H:%M")
                    if entry.is_dir():
                        items.append({
                            "name": entry.name,
                            "path": entry.path,
                            "date": mtime,
                            "size": 0,
                            "is_folder": True,
                            "file_count": 0
                        })
                    else:
                        items.append({
                            "name": entry.name,
                            "path": entry.path,
                            "date": mtime,
                            "size": stat.st_size,
                            "is_folder": False,
                            "file_count": 1
                        })
                except OSError:
                    continue
        except Exception as e:
            print(f"Error listing local files: {e}")

        return items

    def delete_local_file(self, file_path):
        """Xóa tệp hoặc thư mục trên máy tính."""
        p = Path(file_path)
        if not p.exists():
            return False, f"Tệp không tồn tại: {p.name}"

        try:
            if p.is_dir():
                shutil.rmtree(str(p))
            else:
                p.unlink()
            return True, f"Đã xóa '{p.name}' trên máy tính thành công."
        except Exception as e:
            return False, f"Không thể xóa '{p.name}': {str(e)}"

    # --------------------------------------------------------------------------
    # TRUYỀN TẢI TỆP SANG MÁY CNC (NẠP CNC THẬT 100%)
    # --------------------------------------------------------------------------
    def upload_file(self, local_file_path, sub_folder="ncfiles_0", progress_callback=None, cancel_event=None, auto_shorten=False, name_map=None):
        """Nạp tệp G-Code trực tiếp sang máy CNC qua LNC Communication Bridge."""
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Đã hủy bởi người dùng.")

        src = Path(local_file_path)
        if not src.exists():
            return False, f"Tệp không tồn tại: {src}"

        total_size = src.stat().st_size
        if progress_callback:
            progress_callback(10, total_size, src.name)

        remote_folder = sub_folder if sub_folder and sub_folder != "/" else "ncfiles_0"
        timeout = max(60, int(total_size / 50000) + 30)
        cmd = ["upload", self.host, remote_folder, str(src.resolve())]
        if auto_shorten:
            cmd.append("--auto-shorten")
        tmp_map = None
        if name_map:
            eff_map = dict(name_map)
            file_key = f"FILE:{str(src.resolve())}"
            if file_key in eff_map and "FILE" not in eff_map:
                eff_map["FILE"] = eff_map[file_key]
            tmp_map = self._write_name_map(eff_map)
            if tmp_map:
                cmd.append(f"--name-map={tmp_map}")
        try:
            ok, data = self._run_bridge(cmd, timeout=timeout)
        finally:
            if tmp_map:
                try:
                    os.remove(tmp_map)
                except Exception:
                    pass

        if ok:
            if progress_callback:
                progress_callback(total_size, total_size, src.name)
            remote_name = data.get("remote_name", src.name)
            if data.get("renamed") and remote_name != src.name:
                return True, f"Đã nạp '{src.name}' (đổi tên chuẩn LNC -> '{remote_name}', {total_size:,} B) sang máy CNC!"
            return True, f"Đã nạp tệp '{src.name}' ({total_size:,} B) sang máy CNC thành công!"
        else:
            err = data.get("error", "Lỗi truyền tệp sang CNC")
            return False, f"Không thể nạp '{src.name}' sang CNC: {err}"

    def upload_folder(self, local_folder_path, parent_folder="ncfiles_0", progress_callback=None, cancel_event=None, auto_shorten=False, name_map=None):
        """Truyền toàn bộ thư mục sang máy CNC trong MỘT phiên kết nối liên tục (tránh quá tải socket CNC)."""
        src_folder = Path(local_folder_path)
        if not src_folder.exists() or not src_folder.is_dir():
            return False, f"Thư mục không tồn tại: {src_folder}"

        all_files = [f for f in src_folder.rglob("*") if f.is_file()]
        if not all_files:
            return False, f"Thư mục rỗng: {src_folder.name}"

        base_parent = parent_folder if parent_folder and parent_folder != "/" else "ncfiles_0"
        if base_parent == "ncfiles_0":
            remote_dest_dir = f"ncfiles_0/{src_folder.name}"
        else:
            remote_dest_dir = f"{base_parent}/{src_folder.name}"

        total_files = len(all_files)

        def _on_prog(pdata):
            if progress_callback:
                idx = pdata.get("index", 0)
                tot = pdata.get("total", total_files)
                fn = pdata.get("file", "")
                progress_callback(idx, tot, f"{src_folder.name}/{fn}")

        total_bytes_est = sum(f.stat().st_size for f in all_files)
        timeout = max(90, total_files * 8 + int(total_bytes_est / 50000))
        cmd = ["upload_folder", self.host, remote_dest_dir, str(src_folder.resolve())]
        if auto_shorten:
            cmd.append("--auto-shorten")
        tmp_map = self._write_name_map(name_map) if name_map else None
        if tmp_map:
            cmd.append(f"--name-map={tmp_map}")
        try:
            ok, res = self._run_bridge_stream(
                cmd,
                line_callback=_on_prog,
                cancel_event=cancel_event,
                timeout=timeout
            )
        finally:
            if tmp_map:
                try:
                    os.remove(tmp_map)
                except Exception:
                    pass

        uploaded = res.get("uploaded", 0)
        tot = res.get("total", total_files)
        failed = res.get("failed", 0)
        bytes_sent = res.get("bytes", 0)

        if ok and failed == 0 and uploaded == tot:
            remote_used = res.get("remote_folder", remote_dest_dir).replace("ncfiles_0/", "")
            renamed_cnt = res.get("renamed_count", 0)
            note = f" [Đích CNC: '/{remote_used}', rút gọn/đổi tên {renamed_cnt} mục]" if (renamed_cnt > 0 or remote_used != src_folder.name) else ""
            return True, f"Đã nạp thành công toàn bộ thư mục '{src_folder.name}' ({uploaded}/{tot} tệp, {bytes_sent:,} B) sang máy CNC!{note}"
        else:
            err = res.get("error", "Lỗi không xác định khi truyền thư mục")
            if res.get("code") == "PATH_TOO_LONG":
                return False, f"PATH_TOO_LONG: {err}"
            if uploaded > 0 and failed > 0:
                return False, f"Thư mục '{src_folder.name}' chưa gửi hết ({uploaded}/{tot} tệp, {failed} tệp lỗi): {err}"
            return False, f"Không thể nạp thư mục '{src_folder.name}': {err}"

    def upload_files_batch(self, file_paths, remote_folder="ncfiles_0", progress_callback=None, cancel_event=None, auto_shorten=False, name_map=None):
        """Nạp danh sách nhiều tệp trong MỘT phiên kết nối liên tục duy nhất."""
        valid_paths = [Path(p).resolve() for p in file_paths if Path(p).exists() and Path(p).is_file()]
        if not valid_paths:
            return False, "Không có tệp hợp lệ để nạp."

        import tempfile
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, suffix=".txt") as tf:
            for p in valid_paths:
                tf.write(f"{str(p)}\n")
            tmp_list = tf.name

        target_folder = remote_folder if remote_folder and remote_folder != "/" else "ncfiles_0"
        total_files = len(valid_paths)

        def _on_prog(pdata):
            if progress_callback:
                idx = pdata.get("index", 0)
                tot = pdata.get("total", total_files)
                fn = pdata.get("file", "")
                progress_callback(idx, tot, fn)

        total_bytes_est = sum(p.stat().st_size for p in valid_paths)
        timeout = max(90, total_files * 8 + int(total_bytes_est / 50000))
        cmd = ["upload_batch", self.host, target_folder, tmp_list]
        if auto_shorten:
            cmd.append("--auto-shorten")
        tmp_map = self._write_name_map(name_map) if name_map else None
        if tmp_map:
            cmd.append(f"--name-map={tmp_map}")
        try:
            ok, res = self._run_bridge_stream(
                cmd,
                line_callback=_on_prog,
                cancel_event=cancel_event,
                timeout=timeout
            )
            uploaded = res.get("uploaded", 0)
            tot = res.get("total", total_files)
            failed = res.get("failed", 0)
            bytes_sent = res.get("bytes", 0)

            if ok and failed == 0 and uploaded == tot:
                renamed_cnt = res.get("renamed_count", 0)
                note = f" (đổi tên/rút gọn {renamed_cnt} tệp >31 ký tự)" if renamed_cnt > 0 else ""
                return True, f"Đã nạp thành công {uploaded}/{tot} tệp ({bytes_sent:,} B) sang máy CNC!{note}"
            else:
                err = res.get("error", "Lỗi truyền danh sách tệp")
                if uploaded > 0 and failed > 0:
                    return False, f"Chỉ nạp được {uploaded}/{tot} tệp ({failed} tệp lỗi): {err}"
                return False, f"Lỗi nạp tệp: {err}"
        finally:
            try:
                os.remove(tmp_list)
            except Exception:
                pass
            if tmp_map:
                try:
                    os.remove(tmp_map)
                except Exception:
                    pass
