# -*- coding: utf-8 -*-
"""
FTP Client: Xử lý kết nối, duyệt tệp, truyền tải hai chiều (Nạp/Tải) và xóa tệp/thư mục
với máy CNC qua giao thức FTP (Cổng 21 hoặc 2100).
Tương thích với các hệ điều khiển: LNC, Syntec, Shanlong, Weihong, DSP, Fanuc, Siemens,...
"""

import os
import re
import time
from ftplib import FTP, error_perm, error_temp
from pathlib import Path


class FTPClient:
    def __init__(self, host, port=21, username="1111", password="1111", timeout=5):
        self.host = str(host).strip()
        try:
            self.port = int(port)
        except Exception:
            self.port = 21
        self.username = username if username is not None else "1111"
        self.password = password if password is not None else "1111"
        self.timeout = int(timeout)
        self.ftp = None

    def connect(self):
        """Khởi tạo kết nối tới FTP server với cơ chế tự động thử thông tin đăng nhập phổ biến."""
        self.ftp = FTP(timeout=self.timeout)
        self.ftp.connect(self.host, self.port)

        # Danh sách cặp tài khoản phổ biến trên các hệ điều khiển CNC:
        creds_to_try = [
            (self.username, self.password),
            ("1111", "1111"),      # Chuẩn LNC CNC & máy phay gỗ
            ("anonymous", ""),     # Chuẩn Shanlong, Weihong, Syntec không pass
            ("admin", "admin"),    # Chuẩn thiết bị nhúng
            ("user", "user"),
            ("", ""),
        ]

        seen = set()
        unique_creds = []
        for u, p in creds_to_try:
            key = (u or "", p or "")
            if key not in seen:
                seen.add(key)
                unique_creds.append(key)

        logged_in = False
        last_err = None
        for u, p in unique_creds:
            try:
                if not u:
                    self.ftp.login()
                else:
                    self.ftp.login(u, p)
                logged_in = True
                self.username = u
                self.password = p
                break
            except Exception as e:
                last_err = e

        if not logged_in:
            raise last_err or Exception(f"Không thể đăng nhập FTP vào máy CNC ({self.host}:{self.port})")

        self.ftp.set_pasv(True)
        # Sửa lỗi máy CNC / router trả về IP nội bộ trong phản hồi lệnh PASV
        if hasattr(self.ftp, "trust_server_pasv_ipv4_address"):
            self.ftp.trust_server_pasv_ipv4_address = False

        try:
            self.ftp.encoding = "utf-8"
        except Exception:
            pass
        return self.ftp

    def close(self):
        """Đóng kết nối an toàn."""
        if self.ftp:
            try:
                self.ftp.quit()
            except Exception:
                try:
                    self.ftp.close()
                except Exception:
                    pass
            finally:
                self.ftp = None

    def test_connection(self, remote_folder="/"):
        """Kiểm tra kết nối và tính khả dụng của thư mục đích."""
        try:
            ftp = self.connect()
            welcome = ftp.getwelcome()
            self._ensure_remote_dir(ftp, remote_folder)
            curr = ftp.pwd()
            self.close()
            return True, f"Kết nối FTP thành công ({self.host}:{self.port})!\nThư mục CNC: '{curr}'\nPhản hồi: {welcome}"
        except Exception as e:
            self.close()
            return False, f"Lỗi kết nối tới {self.host}:{self.port} - {str(e)}"

    def _cd_folder(self, ftp, folder):
        """Chuyển đến thư mục chỉ định một cách an toàn."""
        if not folder or folder in ("/", ".", "ncfiles_0", "\\"):
            try:
                ftp.cwd("/")
            except Exception:
                try:
                    ftp.cwd("\\")
                except Exception:
                    pass
            return "/"

        clean = folder.replace("\\", "/").strip("/")
        if not clean or clean == "ncfiles_0":
            try:
                ftp.cwd("/")
            except Exception:
                try:
                    ftp.cwd("\\")
                except Exception:
                    pass
            return "/"

        # Thử các định dạng chuyển thư mục phổ biến trên máy CNC
        for cand in [f"/{clean}", clean, f"\\{clean.replace('/', chr(92))}"]:
            try:
                ftp.cwd(cand)
                return f"/{clean}"
            except Exception:
                continue

        return "/"

    def _ensure_remote_dir(self, ftp, remote_path):
        """Đảm bảo thư mục từ xa tồn tại, nếu chưa có thì tạo mới theo từng cấp."""
        if not remote_path or remote_path in ("/", ".", "ncfiles_0", "\\"):
            try:
                ftp.cwd("/")
            except Exception:
                try:
                    ftp.cwd("\\")
                except Exception:
                    pass
            return

        parts = [p for p in remote_path.replace("\\", "/").split("/") if p and p != "ncfiles_0"]
        try:
            ftp.cwd("/")
        except Exception:
            pass

        current = ""
        for part in parts:
            current += "/" + part
            try:
                ftp.cwd(current)
            except Exception:
                try:
                    ftp.mkd(current)
                    ftp.cwd(current)
                except Exception:
                    try:
                        ftp.mkd(part)
                        ftp.cwd(part)
                    except Exception as e:
                        raise RuntimeError(f"Không thể tạo thư mục '{current}' trên máy CNC qua FTP: {e}")

    # --------------------------------------------------------------------------
    # DUYỆT TỆP TRÊN CNC (CỰC KỲ MẠNH MẼ, TƯƠNG THÍCH MỌI DÒNG MÁY CNC)
    # --------------------------------------------------------------------------
    def list_cnc_files(self, remote_folder="/"):
        """Lấy danh sách các tệp và thư mục ĐANG CÓ THỰC TẾ trong bộ nhớ máy CNC."""
        items = []
        self.last_error = ""
        try:
            ftp = self.connect()
            self._cd_folder(ftp, remote_folder)

            # 1. Thử dùng MLSD chuẩn
            try:
                for name, facts in ftp.mlsd():
                    if name in (".", ".."):
                        continue
                    ftype = facts.get("type", "").lower()
                    is_dir = ftype in ("dir", "cdir", "pdir")
                    try:
                        size = int(facts.get("size", 0))
                    except Exception:
                        size = 0
                    date_str = facts.get("modify", "")
                    if len(date_str) >= 12:
                        try:
                            date_str = f"{date_str[0:4]}/{date_str[4:6]}/{date_str[6:8]} {date_str[8:10]}:{date_str[10:12]}"
                        except Exception:
                            pass
                    items.append({
                        "name": name,
                        "is_folder": is_dir,
                        "size": size,
                        "date": date_str
                    })
            except Exception:
                pass

            # 2. Nếu MLSD không có dữ liệu (CNC đời cũ / WinCE), chuyển sang lệnh LIST (Passive rồi Active)
            if not items:
                raw_lines = []
                try:
                    ftp.retrlines("LIST", raw_lines.append)
                except Exception:
                    # Thử lại bằng Active mode nếu Passive bị chặn tường lửa
                    try:
                        ftp.set_pasv(False)
                        ftp.retrlines("LIST", raw_lines.append)
                    except Exception:
                        pass

                for line in raw_lines:
                    parsed = self._parse_list_line(line)
                    if parsed and parsed["name"] not in (".", "..", "/", "ncfiles_0", ""):
                        if not any(it["name"] == parsed["name"] for it in items):
                            items.append(parsed)

            # 3. Nếu vẫn rỗng, fallback sang NLST (lấy danh sách tên tệp thô)
            if not items:
                raw_names = []
                try:
                    ftp.set_pasv(True)
                    raw_names = ftp.nlst()
                except Exception:
                    try:
                        ftp.set_pasv(False)
                        raw_names = ftp.nlst()
                    except Exception:
                        pass

                for nm in raw_names:
                    clean_nm = nm.replace("\\", "/").split("/")[-1].strip()
                    if not clean_nm or clean_nm in (".", ".."):
                        continue
                    if any(it["name"] == clean_nm for it in items):
                        continue

                    # Nhận diện tệp hay thư mục
                    is_nc = clean_nm.lower().endswith(
                        (".nc", ".cnc", ".tap", ".gcode", ".txt", ".ngc", ".dat", ".din", ".prg")
                    )
                    size = 0
                    is_folder = not is_nc
                    if is_nc:
                        try:
                            size = int(ftp.size(clean_nm) or 0)
                        except Exception:
                            size = 0
                    else:
                        # Thử CWD để xác nhận thư mục
                        try:
                            curr_pwd = ftp.pwd()
                            ftp.cwd(clean_nm)
                            is_folder = True
                            ftp.cwd(curr_pwd)
                        except Exception:
                            is_folder = False

                    items.append({
                        "name": clean_nm,
                        "is_folder": is_folder,
                        "size": size,
                        "date": ""
                    })

            self.close()
        except Exception as e:
            self.close()
            self.last_error = str(e)
            print(f"[FTP List Error] {e}")

        # Sắp xếp: Thư mục lên trước, tệp theo sau, sắp theo tên
        items.sort(key=lambda x: (not x.get("is_folder", False), x["name"].lower()))
        return items

    def _parse_list_line(self, line):
        """Phân tích 1 dòng kết quả từ lệnh LIST (hỗ trợ toàn bộ chuẩn Windows CE, DOS, Linux/Unix, Busybox)."""
        line = line.strip()
        if not line:
            return None

        # Bỏ qua các dòng tiêu đề tổng quát như 'total 12', 'Directory of /', mã phản hồi FTP
        if line.lower().startswith(("total ", "directory of", "220 ", "226 ", "230 ", "200 ")):
            return None

        # 1. Format Windows / DOS / Windows CE (Rất phổ biến trên CNC Syntec, Shanlong, LNC, Weihong):
        # Hỗ trợ mọi loại ngày: YYYY-MM-DD, DD-MM-YYYY, MM/DD/YYYY, DD.MM.YYYY, 24h hoặc 12h (AM/PM)
        m_dos = re.match(
            r'^(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM))?)\s+(<DIR>|\d+)\s+(.+)$',
            line,
            re.IGNORECASE
        )
        if m_dos:
            dt, size_or_dir, name = m_dos.groups()
            name = name.strip()
            is_dir = (size_or_dir.upper() == "<DIR>")
            try:
                size = 0 if is_dir else int(size_or_dir)
            except Exception:
                size = 0
            return {"name": name, "is_folder": is_dir, "size": size, "date": dt.strip()}

        # 2. Format Linux / Unix chuẩn (drwxr-xr-x ...)
        # Hỗ trợ cả ngày dạng chữ (Nov 14 10:53) lẫn dạng số (2026-11-14 10:53)
        m_unix = re.match(
            r'^([d\-l])[rwxstST\-]{9}\s+\d*\s*\S*\s*\S*\s*(\d+)\s+([A-Za-z]{3}\s+\d+|\d{4}[-/.]\d{2}[-/.]\d{2})\s+([\d:]{4,5}|\d{4})\s+(.+)$',
            line
        )
        if m_unix:
            ftype, size, d1, d2, name = m_unix.groups()
            name = name.strip()
            is_dir = (ftype == "d")
            try:
                size = 0 if is_dir else int(size)
            except Exception:
                size = 0
            return {"name": name, "is_folder": is_dir, "size": size, "date": f"{d1} {d2}"}

        # 3. Unix biến thể phân tách theo khoảng trắng
        parts = line.split()
        if len(parts) >= 8 and (parts[0].startswith("d") or parts[0].startswith("-") or parts[0].startswith("l")):
            is_dir = parts[0].startswith("d")
            name = " ".join(parts[8:]) if len(parts) >= 9 else parts[-1]
            try:
                size = int(parts[4])
            except Exception:
                size = 0
            date = " ".join(parts[5:8]) if len(parts) >= 8 else ""
            return {"name": name.strip(), "is_folder": is_dir, "size": size, "date": date}

        # 4. Fallback nhận diện bất kỳ dòng nào chứa <DIR>
        if "<DIR>" in line.upper():
            sub_parts = re.split(r"<DIR>", line, flags=re.IGNORECASE)
            name = sub_parts[-1].strip()
            if name:
                return {"name": name, "is_folder": True, "size": 0, "date": sub_parts[0].strip()}

        # 5. Dạng tên tệp thô (NLST output)
        is_nc = line.lower().endswith((".nc", ".cnc", ".tap", ".gcode", ".txt", ".ngc", ".dat", ".din", ".prg"))
        return {"name": line, "is_folder": not is_nc, "size": 0, "date": ""}

    # --------------------------------------------------------------------------
    # NẠP TỆP & THƯ MỤC SANG CNC (UPLOAD)
    # --------------------------------------------------------------------------
    def upload_file(self, local_file_path, remote_folder="/", progress_callback=None, cancel_event=None):
        """Truyền 1 tệp tin đơn lẻ sang máy CNC."""
        local_path = Path(local_file_path)
        if not local_path.is_file():
            raise FileNotFoundError(f"Tệp không tồn tại: {local_file_path}")

        total_bytes = local_path.stat().st_size
        filename = local_path.name
        bytes_sent = 0

        ftp = self.connect()
        try:
            self._ensure_remote_dir(ftp, remote_folder)

            # Xóa tệp cũ nếu đã có trên FTP để ghi đè sạch 100%
            try:
                ftp.delete(filename)
            except Exception:
                pass

            def handle_chunk(chunk):
                nonlocal bytes_sent
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Quá trình truyền tệp đã bị hủy bởi người dùng.")
                bytes_sent += len(chunk)
                if progress_callback:
                    progress_callback(bytes_sent, total_bytes, filename)

            with open(local_path, "rb") as f:
                ftp.storbinary(f"STOR {filename}", f, blocksize=16384, callback=handle_chunk)

            return True, f"Đã gửi thành công {filename} ({self._format_bytes(total_bytes)})"
        finally:
            self.close()

    def upload_folder(self, local_folder_path, remote_base_folder="/", progress_callback=None, cancel_event=None):
        """Truyền TOÀN BỘ THƯ MỤC sang máy CNC."""
        root_path = Path(local_folder_path)
        if not root_path.is_dir():
            raise NotADirectoryError(f"Thư mục không tồn tại: {local_folder_path}")

        all_files = [p for p in root_path.rglob("*") if p.is_file()]
        total_files = len(all_files)

        if total_files == 0:
            return True, f"Thư mục {root_path.name} rỗng, không có tệp để truyền."

        folder_name = root_path.name
        ftp = self.connect()
        try:
            target_base_dir = f"{remote_base_folder.rstrip('/')}/{folder_name}"
            self._ensure_remote_dir(ftp, target_base_dir)

            uploaded_count = 0
            for idx, file_path in enumerate(all_files, 1):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Quá trình truyền thư mục đã bị hủy bởi người dùng.")

                rel_dir = file_path.parent.relative_to(root_path)
                if str(rel_dir) == ".":
                    remote_target_dir = target_base_dir
                else:
                    sub_path = str(rel_dir).replace("\\", "/")
                    remote_target_dir = f"{target_base_dir}/{sub_path}"

                self._ensure_remote_dir(ftp, remote_target_dir)

                file_size = file_path.stat().st_size
                filename = file_path.name
                file_sent = 0

                def chunk_callback(chunk):
                    nonlocal file_sent
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Đã hủy truyền tệp.")
                    file_sent += len(chunk)
                    if progress_callback:
                        progress_callback(idx, total_files, filename, file_sent, file_size)

                with open(file_path, "rb") as f:
                    ftp.storbinary(f"STOR {filename}", f, blocksize=16384, callback=chunk_callback)

                uploaded_count += 1

            return True, f"Đã truyền thành công thư mục '{folder_name}' gồm {uploaded_count}/{total_files} tệp!"
        finally:
            self.close()

    # --------------------------------------------------------------------------
    # TẢI TỆP & THƯ MỤC TỪ CNC VỀ MÁY TÍNH (DOWNLOAD)
    # --------------------------------------------------------------------------
    def download_file_to_pc(self, remote_file, dest_dir, remote_folder="/"):
        """Tải 1 tệp tin từ máy CNC về máy tính."""
        dest_path = Path(dest_dir) / remote_file
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            ftp = self.connect()
            self._cd_folder(ftp, remote_folder)

            with open(dest_path, "wb") as f:
                ftp.retrbinary(f"RETR {remote_file}", f.write, blocksize=32768)

            self.close()
            return True, f"Đã tải thành công '{remote_file}' về máy tính ({dest_path.name})"
        except Exception as e:
            self.close()
            return False, f"Lỗi tải '{remote_file}': {e}"

    def download_folder_to_pc(self, remote_folder, dest_dir, progress_callback=None):
        """Tải toàn bộ thư mục từ máy CNC về máy tính."""
        folder_name = Path(remote_folder.replace("\\", "/")).name if remote_folder != "/" else "CNC_Root"
        local_target = Path(dest_dir) / folder_name
        local_target.mkdir(parents=True, exist_ok=True)

        try:
            ftp = self.connect()

            all_downloads = []

            def _scan_remote(curr_path, curr_rel):
                self._cd_folder(ftp, curr_path)
                # Lấy danh sách tệp trong thư mục hiện tại
                sub_items = []
                try:
                    for name, facts in ftp.mlsd():
                        if name in (".", ".."):
                            continue
                        sub_items.append((name, facts.get("type", "").lower() in ("dir", "cdir", "pdir")))
                except Exception:
                    raw_lines = []
                    ftp.retrlines("LIST", raw_lines.append)
                    for l in raw_lines:
                        parsed = self._parse_list_line(l)
                        if parsed and parsed["name"] not in (".", ".."):
                            sub_items.append((parsed["name"], parsed["is_folder"]))

                for it_name, it_is_dir in sub_items:
                    it_rel = f"{curr_rel}/{it_name}".strip("/") if curr_rel else it_name
                    it_full = f"{curr_path.rstrip('/')}/{it_name}".strip("/")
                    if it_is_dir:
                        _scan_remote(it_full, it_rel)
                    else:
                        all_downloads.append((it_full, it_rel, it_name))

            _scan_remote(remote_folder, "")

            total_files = len(all_downloads)
            for idx, (full_rem, rel_path, fn) in enumerate(all_downloads, 1):
                loc_file = local_target / rel_path.replace("/", "\\")
                loc_file.parent.mkdir(parents=True, exist_ok=True)

                parent_rem = str(Path(full_rem).parent).replace("\\", "/")
                self._cd_folder(ftp, parent_rem)

                with open(loc_file, "wb") as f:
                    ftp.retrbinary(f"RETR {fn}", f.write, blocksize=32768)

                if progress_callback:
                    progress_callback(idx, total_files, fn)

            self.close()
            return True, f"Đã tải thành công thư mục '{folder_name}' ({total_files} tệp) về máy tính!"
        except Exception as e:
            self.close()
            return False, f"Lỗi tải thư mục '{folder_name}': {e}"

    # --------------------------------------------------------------------------
    # XÓA TỆP & THƯ MỤC TRÊN CNC (DELETE)
    # --------------------------------------------------------------------------
    def delete_cnc_file(self, remote_name, remote_folder="/", is_folder=False, progress_callback=None):
        """Xóa 1 tệp hoặc thư mục trên máy CNC."""
        try:
            ftp = self.connect()
            self._cd_folder(ftp, remote_folder)

            if is_folder:
                self._rmd_recursive(ftp, remote_name, progress_callback)
                self.close()
                return True, f"Đã xóa thư mục '{remote_name}' trên máy CNC"
            else:
                ftp.delete(remote_name)
                if progress_callback:
                    progress_callback({"file": remote_name, "success": True})
                self.close()
                return True, f"Đã xóa tệp '{remote_name}' trên máy CNC"
        except Exception as e:
            self.close()
            return False, f"Lỗi xóa '{remote_name}': {e}"

    def delete_cnc_batch(self, file_list, remote_folder="/", progress_callback=None):
        """Xóa danh sách nhiều tệp trên máy CNC trong một phiên làm việc duy nhất."""
        try:
            ftp = self.connect()
            self._cd_folder(ftp, remote_folder)
            deleted = 0
            for fn in file_list:
                try:
                    ftp.delete(fn)
                    deleted += 1
                    if progress_callback:
                        progress_callback({"file": fn, "success": True})
                except Exception:
                    if progress_callback:
                        progress_callback({"file": fn, "success": False})

            self.close()
            return True, f"Đã xóa {deleted}/{len(file_list)} tệp trên máy CNC"
        except Exception as e:
            self.close()
            return False, f"Lỗi xóa tệp: {e}"

    def _rmd_recursive(self, ftp, folder_name, progress_callback=None):
        """Xóa đệ quy toàn bộ thư mục và các tệp bên trong qua FTP."""
        curr = ftp.pwd()
        try:
            ftp.cwd(folder_name)
            sub_items = []
            try:
                for name, facts in ftp.mlsd():
                    if name in (".", ".."):
                        continue
                    sub_items.append((name, facts.get("type", "").lower() in ("dir", "cdir", "pdir")))
            except Exception:
                raw_lines = []
                ftp.retrlines("LIST", raw_lines.append)
                for l in raw_lines:
                    parsed = self._parse_list_line(l)
                    if parsed and parsed["name"] not in (".", ".."):
                        sub_items.append((parsed["name"], parsed["is_folder"]))

            for it_name, it_is_dir in sub_items:
                if it_is_dir:
                    self._rmd_recursive(ftp, it_name, progress_callback)
                else:
                    ftp.delete(it_name)
                    if progress_callback:
                        progress_callback({"deleted_file": it_name})

            ftp.cwd(curr)
            ftp.rmd(folder_name)
            if progress_callback:
                progress_callback({"deleted_folder": folder_name})
        except Exception as e:
            ftp.cwd(curr)
            raise e

    @staticmethod
    def _format_bytes(size):
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024.0:
                return f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} TB"
