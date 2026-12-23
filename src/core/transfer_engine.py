# -*- coding: utf-8 -*-
"""
Transfer Engine: Trung tâm điều phối quá trình truyền tệp và thư mục sang máy CNC.
Chạy đa luồng (threading) ngầm để tránh đơ giao diện, ghi nhật ký và thông báo tiến độ.
"""

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue

from .ftp_client import FTPClient
from .smb_client import SMBClient
from .lnc_client import LNCClient
from .config_manager import get_app_dir


def _resolve_logs_dir():
    preferred = get_app_dir() / "logs"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except Exception:
        fallback = Path.home() / ".cnc_lan_transfer" / "logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


LOGS_DIR = _resolve_logs_dir()


class TransferEngine:
    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.queue = Queue()
        self._item_options = {}
        self._batch_file_options = {}
        self.is_running = False
        self.cancel_event = threading.Event()
        self.current_thread = None

        # Callbacks cho GUI
        self.on_start = None
        self.on_progress = None
        self.on_complete = None

        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self.log_file = LOGS_DIR / "transfer_history.log"

    def log(self, status, item_name, is_folder, machine_name, message):
        """Ghi nhật ký lịch sử truyền tải."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        kind = "THƯ MỤC" if is_folder else "TỆP TIN"
        line = f"[{timestamp}] [{status}] [{kind}] {item_name} -> {machine_name} | {message}\n"
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            print(f"[Log Error] {e}")

    def enqueue_item(self, path):
        """Đưa file hoặc thư mục vào hàng đợi truyền."""
        p = Path(path)
        if not p.exists():
            return False, f"Đường dẫn không tồn tại: {path}"
        self.queue.put(p)
        self._trigger_worker()
        return True, f"Đã thêm vào hàng đợi: {p.name}"

    def enqueue_items(self, path_list, auto_shorten=False, folder_name_maps=None, file_name_map=None):
        """Đưa danh sách nhiều file/thư mục vào hàng đợi kèm tùy chọn rút gọn/đổi tên đã duyệt."""
        added = 0
        folder_name_maps = folder_name_maps or {}
        if file_name_map:
            self._batch_file_options.update(file_name_map)
        for path in path_list:
            p = Path(path)
            if p.exists():
                key = str(p.resolve())
                self._item_options[key] = {
                    "auto_shorten": bool(auto_shorten),
                    "name_map": dict(folder_name_maps.get(key, {})) if p.is_dir() else None,
                }
                self.queue.put(p)
                added += 1
        if added > 0:
            self._trigger_worker()
        return added

    def cancel(self):
        """Hủy quá trình truyền hiện tại."""
        self.cancel_event.set()

    def _trigger_worker(self):
        if not self.is_running or not self.current_thread or not self.current_thread.is_alive():
            self.cancel_event.clear()
            self.is_running = True
            self.current_thread = threading.Thread(target=self._worker_loop, daemon=True)
            self.current_thread.start()

    @staticmethod
    def _should_retry_conn(msg):
        m = (msg or "").lower()
        return any(k in m for k in ("ket noi", "kết nối", "socket", "timeout", "hết thời gian"))

    def _try_ftp_folder_fallback(self, machine, item_path, remote_folder, reason):
        """Thử nạp nguyên tên thư mục qua FTP (2100/21) khi vượt giới hạn 31 byte ASCII của LNC scif_dll.dll."""
        host = machine.get("host", "192.168.1.145")
        username = machine.get("username", "1111")
        password = machine.get("password", "1111")
        last_err = ""
        ftp_base = "/" if not remote_folder or remote_folder in ("/", "ncfiles_0") else remote_folder

        for port in (2100, 21):
            try:
                if self.on_progress:
                    self.on_progress(5, f"Thư mục vượt 31 byte LNC — đang thử nạp nguyên tên qua FTP ({host}:{port})...")
                ftp_client = FTPClient(host=host, port=port, username=username, password=password, timeout=4)

                def _fb_cb(idx, total, filename, sent, total_f):
                    pct = int((idx - 1) / max(total, 1) * 100 + (sent / max(total_f, 1)) * (100 / max(total, 1)))
                    if self.on_progress:
                        self.on_progress(pct, f"[FTP:{port} {idx}/{total}] {filename}")

                ok, ftp_msg = ftp_client.upload_folder(
                    item_path, ftp_base, progress_callback=_fb_cb, cancel_event=self.cancel_event
                )
                if ok:
                    return True, f"Đã nạp nguyên tên thư mục '{item_path.name}' qua FTP ({host}:{port}) — KHÔNG rút gọn tên. {ftp_msg}"
                last_err = f"Cổng {port}: {ftp_msg}"
            except InterruptedError:
                raise
            except Exception as e:
                last_err = f"Cổng {port}: {e}"

        return (
            False,
            f"Không thể nạp nguyên tên thư mục '{item_path.name}' (không rút gọn tên):\n"
            f"• LNC (Port 5555): {reason}\n"
            f"• FTP fallback (2100/21): {last_err or 'Không thể kết nối'}"
        )

    def _worker_loop(self):
        while not self.queue.empty():
            if self.cancel_event.is_set():
                break

            item_path = self.queue.get()
            is_folder = item_path.is_dir()
            extra_dequeued = 0
            display_name = item_path.name
            machine = self.config_manager.get_active_machine()

            if not machine:
                if self.on_complete:
                    self.on_complete(False, "Chưa chọn máy CNC đích!", display_name, is_folder)
                self.queue.task_done()
                continue

            machine_name = machine.get("name", "Unknown CNC")
            protocol = machine.get("protocol", "lnc").lower()
            if protocol == "auto":
                protocol = "lnc"

            # Neu la tep don le qua LNC, gom nhom cac tep lien tiep trong queue truoc khi goi on_start
            batch_files = [item_path]
            if not is_folder and protocol in ["lnc", "lnc_comm", "lnc controller"]:
                try:
                    while not self.queue.empty():
                        next_item = self.queue.queue[0]
                        if next_item.is_file() and not next_item.is_dir():
                            batch_files.append(self.queue.get())
                            extra_dequeued += 1
                        else:
                            break
                except (IndexError, Exception):
                    pass
                if len(batch_files) > 1:
                    display_name = f"{len(batch_files)} tệp ({item_path.name}, ...)"

            if self.on_start:
                self.on_start(display_name, is_folder, machine_name)

            success = False
            msg = ""

            try:
                remote_folder = machine.get("remote_folder", "/")
                item_opts = self._item_options.pop(str(item_path.resolve()), {})
                auto_shorten = bool(item_opts.get("auto_shorten", False))
                folder_nmap = item_opts.get("name_map")
                if protocol in ["lnc", "lnc_comm", "lnc controller"]:
                    client = LNCClient(host=machine.get("host", "192.168.1.145"))
                    if is_folder:
                        def lnc_folder_cb(idx, total, filename, *args):
                            pct = int((idx / max(total, 1)) * 100)
                            if self.on_progress:
                                self.on_progress(pct, f"[{idx}/{total}] Đang truyền thư mục: {filename}")

                        if auto_shorten or folder_nmap:
                            # Người dùng đã duyệt rút gọn / tự chỉnh tên -> nạp thẳng qua LNC 5555 (không kẹt FTP)
                            success, msg = client.upload_folder(
                                item_path,
                                parent_folder=remote_folder,
                                progress_callback=lnc_folder_cb,
                                cancel_event=self.cancel_event,
                                auto_shorten=auto_shorten,
                                name_map=folder_nmap,
                            )
                            if not success and self._should_retry_conn(msg):
                                time.sleep(1.2)
                                success, msg = client.upload_folder(
                                    item_path,
                                    parent_folder=remote_folder,
                                    progress_callback=lnc_folder_cb,
                                    cancel_event=self.cancel_event,
                                    auto_shorten=auto_shorten,
                                    name_map=folder_nmap,
                                )
                        else:
                            exceeds, reason = LNCClient.folder_exceeds_lnc_limit(item_path, remote_folder)
                            if exceeds:
                                success, msg = self._try_ftp_folder_fallback(machine, item_path, remote_folder, reason)
                            else:
                                # LncBridge upload_folder tu dong kiem tra & don sach thu muc dich neu da ton tai trong cung 1 phien
                                success, msg = client.upload_folder(
                                    item_path, parent_folder=remote_folder, progress_callback=lnc_folder_cb, cancel_event=self.cancel_event
                                )
                                if not success and ("PATH_TOO_LONG" in msg or "s1=30, s2=15" in msg):
                                    success, msg = self._try_ftp_folder_fallback(machine, item_path, remote_folder, msg)
                                elif not success and self._should_retry_conn(msg):
                                    time.sleep(1.2)
                                    success, msg = client.upload_folder(
                                        item_path, parent_folder=remote_folder, progress_callback=lnc_folder_cb, cancel_event=self.cancel_event
                                    )
                    elif len(batch_files) > 1:
                        def lnc_batch_cb(idx, tot, fn):
                            pct = int((idx / max(tot, 1)) * 100)
                            if self.on_progress:
                                self.on_progress(pct, f"[{idx}/{tot}] Đang nạp tệp: {fn}")

                        batch_nmap = {}
                        for bf in batch_files:
                            bkey = str(bf.resolve())
                            self._item_options.pop(bkey, None)
                            fkey = f"FILE:{bkey}"
                            if fkey in self._batch_file_options:
                                batch_nmap[fkey] = self._batch_file_options.pop(fkey)

                        success, msg = client.upload_files_batch(
                            batch_files,
                            remote_folder=remote_folder,
                            progress_callback=lnc_batch_cb,
                            cancel_event=self.cancel_event,
                            auto_shorten=auto_shorten,
                            name_map=batch_nmap or None,
                        )
                        if not success and self._should_retry_conn(msg):
                            time.sleep(1.2)
                            success, msg = client.upload_files_batch(
                                batch_files,
                                remote_folder=remote_folder,
                                progress_callback=lnc_batch_cb,
                                cancel_event=self.cancel_event,
                                auto_shorten=auto_shorten,
                                name_map=batch_nmap or None,
                            )
                    else:
                        def lnc_file_cb(sent, total_f, filename):
                            pct = int((sent / max(total_f, 1)) * 100)
                            if self.on_progress:
                                self.on_progress(pct, f"Đang gửi {filename} ({pct}%)")

                        fkey = f"FILE:{str(item_path.resolve())}"
                        single_nmap = {fkey: self._batch_file_options.pop(fkey)} if fkey in self._batch_file_options else None

                        success, msg = client.upload_file(
                            item_path,
                            sub_folder=remote_folder,
                            progress_callback=lnc_file_cb,
                            cancel_event=self.cancel_event,
                            auto_shorten=auto_shorten,
                            name_map=single_nmap,
                        )
                        if not success and self._should_retry_conn(msg):
                            time.sleep(1.2)
                            success, msg = client.upload_file(
                                item_path,
                                sub_folder=remote_folder,
                                progress_callback=lnc_file_cb,
                                cancel_event=self.cancel_event,
                                auto_shorten=auto_shorten,
                                name_map=single_nmap,
                            )

                elif protocol == "ftp":
                    client = FTPClient(
                        host=machine.get("host", ""),
                        port=machine.get("port", 21),
                        username=machine.get("username", "1111"),
                        password=machine.get("password", "1111"),
                        timeout=machine.get("timeout", 5)
                    )
                    remote_folder = machine.get("remote_folder", "/")

                    if is_folder:
                        def folder_cb(idx, total, filename, sent, total_f):
                            pct = int((idx - 1) / total * 100 + (sent / max(total_f, 1)) * (100 / total))
                            if self.on_progress:
                                self.on_progress(pct, f"[{idx}/{total}] Đang truyền: {filename}")

                        # Dọn sạch thư mục đích trên FTP nếu đã tồn tại để chống sót file cũ
                        try:
                            client.delete_cnc_file(item_path.name, remote_folder=remote_folder, is_folder=True)
                            time.sleep(0.2)
                        except Exception:
                            pass

                        success, msg = client.upload_folder(
                            item_path, remote_folder, progress_callback=folder_cb, cancel_event=self.cancel_event
                        )
                    else:
                        def file_cb(sent, total_f, filename):
                            pct = int((sent / max(total_f, 1)) * 100)
                            if self.on_progress:
                                self.on_progress(pct, f"Đang gửi {filename} ({pct}%)")

                        success, msg = client.upload_file(
                            item_path, remote_folder, progress_callback=file_cb, cancel_event=self.cancel_event
                        )

                elif protocol == "smb":
                    client = SMBClient(
                        host=machine.get("host", ""),
                        share_name=machine.get("share_name", ""),
                        remote_folder=machine.get("remote_folder", ""),
                        username=machine.get("username", ""),
                        password=machine.get("password", "")
                    )

                    if is_folder:
                        def smb_folder_cb(idx, total, filename, sent, total_f):
                            pct = int((idx - 1) / total * 100 + (sent / max(total_f, 1)) * (100 / total))
                            if self.on_progress:
                                self.on_progress(pct, f"[{idx}/{total}] Đang sao chép: {filename}")

                        # Dọn sạch thư mục đích trên SMB nếu đã tồn tại để tránh sót tệp cũ
                        try:
                            client.delete_cnc_file(item_path.name, remote_folder=machine.get("remote_folder", ""), is_folder=True)
                        except Exception:
                            pass

                        success, msg = client.upload_folder(
                            item_path, progress_callback=smb_folder_cb, cancel_event=self.cancel_event
                        )
                    else:
                        def smb_file_cb(sent, total_f, filename):
                            pct = int((sent / max(total_f, 1)) * 100)
                            if self.on_progress:
                                self.on_progress(pct, f"Đang sao chép {filename} ({pct}%)")

                        success, msg = client.upload_file(
                            item_path, progress_callback=smb_file_cb, cancel_event=self.cancel_event
                        )
                else:
                    success = False
                    msg = f"Giao thức '{protocol}' chưa được hỗ trợ!"

            except InterruptedError:
                success = False
                msg = "Đã hủy bởi người dùng."
            except Exception as e:
                success = False
                msg = f"Lỗi: {str(e)}"

            status_str = "THÀNH CÔNG" if success else "THẤT BẠI"
            self.log(status_str, display_name, is_folder, machine_name, msg)

            if self.on_complete:
                self.on_complete(success, msg, display_name, is_folder)

            for _ in range(1 + extra_dequeued):
                self.queue.task_done()

        self.is_running = False

