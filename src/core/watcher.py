# -*- coding: utf-8 -*-
"""
Folder Watcher: Tự động phát hiện tệp hoặc thư mục mới xuất hiện trong thư mục theo dõi (VD: thư mục xuất của Aspire/ABF)
và tự động đưa vào hàng đợi truyền sang máy CNC mà người dùng không cần thao tác bấm nút.
"""

import os
import threading
import time
from pathlib import Path


class FolderWatcher:
    def __init__(self, transfer_engine, watch_folder=None, interval=2.0):
        self.transfer_engine = transfer_engine
        self.watch_folder = Path(watch_folder) if watch_folder else None
        self.interval = float(interval)
        self.is_running = False
        self.thread = None
        self.known_items = {} # path -> mtime

    def set_watch_folder(self, folder_path):
        self.watch_folder = Path(folder_path) if folder_path else None
        self.known_items.clear()
        if self.watch_folder and self.watch_folder.exists():
            self._scan_existing()

    def _scan_existing(self):
        """Quét và ghi nhớ các tệp/thư mục đã có từ trước để tránh gửi lặp lại khi vừa khởi động."""
        if not self.watch_folder or not self.watch_folder.exists():
            return
        try:
            for entry in self.watch_folder.iterdir():
                try:
                    self.known_items[str(entry)] = entry.stat().st_mtime
                except Exception:
                    pass
        except Exception as e:
            print(f"[Watcher Scan Error] {e}")

    def start(self):
        if self.is_running:
            return
        if not self.watch_folder or not self.watch_folder.exists():
            try:
                self.watch_folder.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                print(f"[Watcher] Không thể tạo thư mục theo dõi: {e}")
                return

        self._scan_existing()
        self.is_running = True
        self.thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.thread.start()
        print(f"[Watcher] Đang theo dõi thư mục: {self.watch_folder}")

    def stop(self):
        self.is_running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.0)
        print("[Watcher] Đã dừng theo dõi thư mục.")

    def _watch_loop(self):
        while self.is_running:
            time.sleep(self.interval)
            if not self.watch_folder or not self.watch_folder.exists():
                continue

            try:
                current_entries = list(self.watch_folder.iterdir())
            except Exception:
                continue

            for entry in current_entries:
                p_str = str(entry)
                # Bỏ qua tệp tạm thời hoặc file ẩn
                if entry.name.startswith((".", "~", "$")) or entry.name.endswith(".tmp"):
                    continue

                try:
                    mtime = entry.stat().st_mtime
                except Exception:
                    continue

                if p_str not in self.known_items:
                    # Chờ file hoàn tất ghi (ổn định kích thước)
                    if self._wait_file_ready(entry):
                        self.known_items[p_str] = mtime
                        print(f"[Watcher Auto-Detect] Phát hiện mới: {entry.name}. Đang đẩy vào hàng đợi...")
                        self.transfer_engine.enqueue_item(entry)
                elif mtime > self.known_items[p_str] + 1.0:
                    # Tệp đã bị ghi đè / sửa đổi
                    if self._wait_file_ready(entry):
                        self.known_items[p_str] = mtime
                        print(f"[Watcher Auto-Detect] Phát hiện sửa đổi: {entry.name}. Đang cập nhật sang CNC...")
                        self.transfer_engine.enqueue_item(entry)

    def _wait_file_ready(self, path, wait_seconds=1.5):
        """Đợi tệp tin hoàn thành ghi đĩa (không còn bị khóa bởi Aspire/ABF)."""
        time.sleep(wait_seconds)
        if path.is_file():
            try:
                # Thử mở file đọc
                with open(path, "rb"):
                    pass
                return True
            except (IOError, PermissionError):
                return False
        return True

