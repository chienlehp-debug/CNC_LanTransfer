# -*- coding: utf-8 -*-
"""
Điểm khởi chạy chính của phần mềm CNC LAN Transfer.
Hỗ trợ mở giao diện trực quan và nhận tham số tệp/thư mục từ dòng lệnh (Command line / SendTo menu).
"""

import sys
import tkinter as tk
from pathlib import Path

# Thêm đường dẫn src vào sys.path
root_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root_dir))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from src.gui.app import CNCApp
except (ImportError, ModuleNotFoundError):
    from gui.app import CNCApp


def configure_windows():
    """Cấu hình Windows: Bật High DPI, gán App ID cho Taskbar và tự động ẩn cửa sổ console đen."""
    if sys.platform == "win32":
        import ctypes
        # 1. Bật High DPI để giao diện sắc nét
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

        # 2. Đăng ký AppUserModelID để Windows Taskbar hiển thị chuẩn Icon Logo riêng biệt
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("clvdesign.cnclantransfer.1.01")
        except Exception:
            pass

        # 3. Tự động ẩn cửa sổ Console đen (CMD) nếu phần mềm được chạy từ file .bat
        try:
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)  # 0 = SW_HIDE
        except Exception:
            pass


def main():
    configure_windows()
    root = tk.Tk()
    app = CNCApp(root)

    # Nếu có truyền tham số đường dẫn tệp/thư mục từ dòng lệnh
    if len(sys.argv) > 1:
        args = sys.argv[1:]
        root.after(500, lambda: app.engine.enqueue_items(args))

    root.mainloop()


if __name__ == "__main__":
    main()

