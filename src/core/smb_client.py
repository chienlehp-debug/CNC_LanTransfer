# -*- coding: utf-8 -*-
"""
SMB / Windows Share Client: Xử lý kết nối, duyệt tệp, truyền tải hai chiều (Nạp/Tải) và xóa tệp/thư mục
qua thư mục chia sẻ mạng (Windows Network Share / UNC Path - Cổng 445).
Tương thích với các hệ điều khiển: Syntec, Shanlong, Windows PC CNC (NCStudio / Mach3).
"""

import os
import shutil
import time
from pathlib import Path


class SMBClient:
    def __init__(self, host, share_name="", remote_folder="", username="", password="", timeout=5):
        self.host = str(host).strip()
        self.share_name = (share_name or "").strip("/\\")
        self.remote_folder = (remote_folder or "").strip("/\\")
        self.username = username or ""
        self.password = password or ""
        self.timeout = int(timeout)

    def get_target_unc_path(self, sub_folder=""):
        r"""Tạo đường dẫn UNC chuẩn Windows: \\HOST\SHARE\REMOTE_FOLDER"""
        parts = ["\\\\", self.host]
        if self.share_name:
            parts.append("\\" + self.share_name)
        if self.remote_folder:
            parts.append("\\" + self.remote_folder.replace("/", "\\"))
        if sub_folder and sub_folder not in ("/", "\\", ".", "ncfiles_0"):
            clean_sub = sub_folder.replace("/", "\\").strip("\\")
            parts.append("\\" + clean_sub)
        return "".join(parts)

    def test_connection(self, remote_folder="/"):
        """Kiểm tra xem thư mục chia sẻ có truy cập và ghi được không."""
        target_path = Path(self.get_target_unc_path(remote_folder))
        try:
            target_path.mkdir(parents=True, exist_ok=True)
            test_file = target_path / ".cnc_test_write.tmp"
            with open(test_file, "w") as f:
                f.write("test")
            if test_file.exists():
                test_file.unlink()
            return True, f"Kết nối thư mục mạng SMB thành công!\nĐường dẫn: {target_path}"
        except Exception as e:
            return False, f"Không thể truy cập thư mục mạng {target_path} - Lỗi: {str(e)}"

    # --------------------------------------------------------------------------
    # DUYỆT TỆP TRÊN CNC
    # --------------------------------------------------------------------------
    def list_cnc_files(self, remote_folder="/"):
        """Lấy danh sách các tệp và thư mục trong thư mục mạng chia sẻ."""
        target_dir = Path(self.get_target_unc_path(remote_folder))
        items = []
        if not target_dir.exists():
            return items

        try:
            for entry in target_dir.iterdir():
                if entry.name.startswith("."):
                    continue
                is_dir = entry.is_dir()
                size = 0 if is_dir else entry.stat().st_size
                mtime = time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(entry.stat().st_mtime))
                items.append({
                    "name": entry.name,
                    "is_folder": is_dir,
                    "size": size,
                    "date": mtime
                })
        except Exception as e:
            print(f"[SMB List Error] {e}")

        items.sort(key=lambda x: (not x.get("is_folder", False), x["name"].lower()))
        return items

    # --------------------------------------------------------------------------
    # NẠP TỆP & THƯ MỤC SANG CNC (UPLOAD)
    # --------------------------------------------------------------------------
    def upload_file(self, local_file_path, remote_folder="/", progress_callback=None, cancel_event=None):
        """Truyền 1 tệp tin sang thư mục mạng chia sẻ của máy CNC."""
        src = Path(local_file_path)
        if not src.is_file():
            raise FileNotFoundError(f"Tệp không tồn tại: {local_file_path}")

        target_dir = Path(self.get_target_unc_path(remote_folder))
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / src.name

        # Xóa file cũ nếu tồn tại để ghi đè sạch sẽ 100%
        if dst.exists():
            try:
                dst.unlink()
            except Exception:
                pass

        total_bytes = src.stat().st_size
        bytes_sent = 0
        block_size = 64 * 1024  # 64 KB

        with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
            while True:
                if cancel_event and cancel_event.is_set():
                    if dst.exists():
                        dst.unlink()
                    raise InterruptedError("Đã hủy truyền tệp.")
                buf = fsrc.read(block_size)
                if not buf:
                    break
                fdst.write(buf)
                bytes_sent += len(buf)
                if progress_callback:
                    progress_callback(bytes_sent, total_bytes, src.name)

        return True, f"Đã gửi thành công {src.name}"

    def upload_folder(self, local_folder_path, remote_base_folder="/", progress_callback=None, cancel_event=None):
        """Truyền toàn bộ THƯ MỤC sang thư mục mạng chia sẻ của máy CNC."""
        src_dir = Path(local_folder_path)
        if not src_dir.is_dir():
            raise NotADirectoryError(f"Thư mục không tồn tại: {local_folder_path}")

        target_base = Path(self.get_target_unc_path(remote_base_folder)) / src_dir.name
        target_base.mkdir(parents=True, exist_ok=True)

        all_files = [p for p in src_dir.rglob("*") if p.is_file()]
        total_files = len(all_files)

        if total_files == 0:
            return True, f"Thư mục '{src_dir.name}' rỗng."

        for idx, file_path in enumerate(all_files, 1):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Đã hủy truyền thư mục.")

            rel = file_path.relative_to(src_dir)
            dest_file = target_base / rel
            dest_file.parent.mkdir(parents=True, exist_ok=True)

            file_size = file_path.stat().st_size
            file_sent = 0
            block_size = 64 * 1024

            with open(file_path, "rb") as fsrc, open(dest_file, "wb") as fdst:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Đã hủy truyền thư mục.")
                    buf = fsrc.read(block_size)
                    if not buf:
                        break
                    fdst.write(buf)
                    file_sent += len(buf)
                    if progress_callback:
                        progress_callback(idx, total_files, file_path.name, file_sent, file_size)

        return True, f"Đã truyền thành công thư mục '{src_dir.name}' ({total_files} tệp) sang máy CNC!"

    # --------------------------------------------------------------------------
    # TẢI TỆP & THƯ MỤC TỪ CNC VỀ MÁY TÍNH (DOWNLOAD)
    # --------------------------------------------------------------------------
    def download_file_to_pc(self, remote_file, dest_dir, remote_folder="/"):
        """Tải 1 tệp tin từ thư mục chia sẻ về máy tính."""
        src_file = Path(self.get_target_unc_path(remote_folder)) / remote_file
        dest_path = Path(dest_dir) / remote_file
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            shutil.copy2(src_file, dest_path)
            return True, f"Đã tải thành công '{remote_file}' về máy tính"
        except Exception as e:
            return False, f"Lỗi tải '{remote_file}': {e}"

    def download_folder_to_pc(self, remote_folder, dest_dir, progress_callback=None):
        """Tải toàn bộ thư mục từ thư mục chia sẻ về máy tính."""
        src_folder = Path(self.get_target_unc_path(remote_folder))
        folder_name = src_folder.name or "CNC_Share"
        dest_folder = Path(dest_dir) / folder_name
        dest_folder.mkdir(parents=True, exist_ok=True)

        try:
            all_files = [p for p in src_folder.rglob("*") if p.is_file()]
            total_files = len(all_files)
            for idx, f in enumerate(all_files, 1):
                rel = f.relative_to(src_folder)
                dst = dest_folder / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
                if progress_callback:
                    progress_callback(idx, total_files, f.name)
            return True, f"Đã tải thành công thư mục '{folder_name}' ({total_files} tệp) về máy tính"
        except Exception as e:
            return False, f"Lỗi tải thư mục '{folder_name}': {e}"

    # --------------------------------------------------------------------------
    # XÓA TỆP & THƯ MỤC TRÊN CNC (DELETE)
    # --------------------------------------------------------------------------
    def delete_cnc_file(self, remote_name, remote_folder="/", is_folder=False, progress_callback=None):
        """Xóa 1 tệp hoặc thư mục trên thư mục chia sẻ."""
        target = Path(self.get_target_unc_path(remote_folder)) / remote_name
        try:
            if is_folder and target.is_dir():
                shutil.rmtree(target)
                if progress_callback:
                    progress_callback({"deleted_folder": remote_name})
                return True, f"Đã xóa thư mục '{remote_name}' trên máy CNC"
            elif target.is_file():
                target.unlink()
                if progress_callback:
                    progress_callback({"file": remote_name, "success": True})
                return True, f"Đã xóa tệp '{remote_name}' trên máy CNC"
            return False, f"Không tìm thấy mục '{remote_name}' để xóa"
        except Exception as e:
            return False, f"Lỗi xóa '{remote_name}': {e}"

    def delete_cnc_batch(self, file_list, remote_folder="/", progress_callback=None):
        """Xóa danh sách nhiều tệp trên thư mục chia sẻ."""
        target_dir = Path(self.get_target_unc_path(remote_folder))
        deleted = 0
        try:
            for fn in file_list:
                fpath = target_dir / fn
                try:
                    if fpath.exists():
                        fpath.unlink()
                        deleted += 1
                        if progress_callback:
                            progress_callback({"file": fn, "success": True})
                except Exception:
                    if progress_callback:
                        progress_callback({"file": fn, "success": False})
            return True, f"Đã xóa {deleted}/{len(file_list)} tệp trên máy CNC"
        except Exception as e:
            return False, f"Lỗi xóa tệp: {e}"
