# -*- coding: utf-8 -*-
"""
Script đóng gói toàn diện CNC LAN Transfer (Bản cuối - Release Build):
1. Tự động đóng các tiến trình CNC_LanTransfer đang chạy để tránh khóa file.
2. Biên dịch lại động cơ LncBridge.exe (C# .NET x86, không hiện CMD).
3. Đóng gói tệp chạy độc lập CNC_LanTransfer.exe bằng PyInstaller.
4. Đóng gói Trình Cài Đặt Chuẩn Windows CNC_LanTransfer_Setup.exe bằng Inno Setup.
5. Đóng gói Bản Nén Di Động CNC_LanTransfer_Portable.zip.
6. Đồng bộ toàn bộ sản phẩm ra Desktop để sử dụng ngay.

Cách dùng: python build_exe.py
"""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

def kill_running_processes():
    """Tự động đóng tiến trình CNC_LanTransfer nếu đang mở để tránh lỗi khóa tệp."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/IM", "CNC_LanTransfer.exe", "/T"], 
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            import time
            time.sleep(1)
        except Exception:
            pass

def find_iscc():
    """Tìm trình biên dịch Inno Setup ISCC.exe trên hệ thống."""
    candidates = [
        Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 7\ISCC.exe"),
    ]
    for p in candidates:
        if p.exists():
            return p
    which_iscc = shutil.which("iscc")
    if which_iscc:
        return Path(which_iscc)
    return None

def build():
    print("=" * 65)
    print("   BẮT ĐẦU ĐÓNG GÓI BẢN CUỐI PHẦN MỀM CNC LAN TRANSFER v1.02")
    print("=" * 65)
    
    # 0. Đảm bảo đóng các tiến trình cũ
    kill_running_processes()

    # 1. Kiểm tra PyInstaller
    try:
        import PyInstaller
    except ImportError:
        print("[!] Đang tự động cài đặt PyInstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    # 2. Biên dịch LncBridge.exe với /target:winexe
    cs_file = PROJECT_ROOT / "lnc_engine" / "LncBridge.cs"
    exe_bridge = PROJECT_ROOT / "lnc_engine" / "LncBridge.exe"
    csc_compiler = Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe")
    if csc_compiler.exists() and cs_file.exists():
        print("\n[*] Biên dịch LncBridge.exe (C# 32-bit x86, target:winexe)...")
        res_csc = subprocess.run([
            str(csc_compiler),
            "/target:winexe",
            "/platform:x86",
            f"/out:{exe_bridge}",
            str(cs_file)
        ])
        if res_csc.returncode == 0:
            print("    -> Biên dịch LncBridge.exe thành công!")
        else:
            print("    [!] Cảnh báo: Biên dịch LncBridge gặp mã lỗi", res_csc.returncode)

    main_script = PROJECT_ROOT / "src" / "main.py"
    output_name = "CNC_LanTransfer"
    dist_dir = PROJECT_ROOT / "dist"
    build_dir = PROJECT_ROOT / "build"
    icon_file = PROJECT_ROOT / "assets" / "app_icon.ico"
    if not icon_file.exists():
        icon_file = PROJECT_ROOT / "lnc_engine" / "Icon.ico"
    version_file = PROJECT_ROOT / "version_info.txt"

    # 3. Chạy PyInstaller --onefile
    print("\n[*] Đang đóng gói tệp thực thi CNC_LanTransfer.exe bằng PyInstaller...")
    
    # Tạm thời ẩn thư mục drafts để không làm phình dung lượng file exe
    drafts_dir = PROJECT_ROOT / "assets" / "drafts"
    temp_drafts = PROJECT_ROOT / ".drafts_temp"
    has_drafts = drafts_dir.exists()
    if has_drafts:
        try:
            if temp_drafts.exists():
                shutil.rmtree(temp_drafts, ignore_errors=True)
            shutil.move(str(drafts_dir), str(temp_drafts))
        except Exception:
            pass

    cmd = [
        sys.executable,
        "-m", "PyInstaller",
        "--noconsole",
        "--onefile",
        f"--name={output_name}",
        f"--distpath={dist_dir}",
        f"--workpath={build_dir}",
        "--clean",
        f"--paths={PROJECT_ROOT}",
        f"--paths={PROJECT_ROOT / 'src'}",
        f"--add-data={PROJECT_ROOT / 'lnc_engine'};lnc_engine",
        f"--add-data={PROJECT_ROOT / 'config'};config",
        f"--add-data={PROJECT_ROOT / 'assets'};assets",
        "--exclude-module=numpy",
        "--exclude-module=pandas",
        "--exclude-module=scipy",
        "--exclude-module=matplotlib",
        "--exclude-module=pymupdf",
        "--exclude-module=openpyxl",
        "--exclude-module=flask",
        "--exclude-module=unittest",
        "--exclude-module=test",
    ]

    if icon_file.exists():
        cmd.append(f"--icon={icon_file}")
    if version_file.exists():
        cmd.append(f"--version-file={version_file}")

    cmd.append(str(main_script))

    try:
        res = subprocess.call(cmd)
    finally:
        # Khôi phục lại thư mục drafts sau khi PyInstaller hoàn tất
        if has_drafts and temp_drafts.exists():
            try:
                if drafts_dir.exists():
                    shutil.rmtree(drafts_dir, ignore_errors=True)
                shutil.move(str(temp_drafts), str(drafts_dir))
            except Exception:
                pass

    if res != 0:
        print(f"\n[X] Đóng gói PyInstaller thất bại với mã lỗi: {res}")
        return False

    exe_file = dist_dir / f"{output_name}.exe"
    print(f"\n🎉 [1/3] ĐÓNG GÓI THÀNH CÔNG EXE:")
    print(f"    Vị trí: {exe_file}")
    print(f"    Dung lượng: {exe_file.stat().st_size:,} bytes")

    desktop_dir = Path.home() / "Desktop"
    desktop_exe = desktop_dir / f"{output_name}.exe"
    try:
        shutil.copy2(exe_file, desktop_exe)
        print(f"    -> Đã đồng bộ ra Desktop: {desktop_exe}")
    except Exception as e:
        print(f"    [!] Không thể copy ra Desktop: {e}")

    # 4. Biên dịch Bộ Cài Đặt (Setup Installer) bằng Inno Setup
    setup_archive_dir = PROJECT_ROOT.parent / "Setup" / "App" / "CNC_LanTransfer"
    setup_archive_dir.mkdir(parents=True, exist_ok=True)
    iscc_path = find_iscc()
    setup_file_v = dist_dir / "CNC_LanTransfer_Setup_v1.02.exe"
    iss_file = PROJECT_ROOT / "installer.iss"

    if iscc_path and iss_file.exists():
        print(f"\n[*] Đang tạo Bộ Cài Đặt Windows (Setup Installer v1.02) với Inno Setup...")
        cmd_iscc = [str(iscc_path), str(iss_file)]
        res_iscc = subprocess.call(cmd_iscc)
        if res_iscc == 0 and setup_file_v.exists():
            print(f"\n🎉 [2/3] ĐÓNG GÓI BỘ CÀI ĐẶT THÀNH CÔNG:")
            print(f"    Tệp cài đặt: {setup_file_v}")
            print(f"    Dung lượng: {setup_file_v.stat().st_size:,} bytes")
            desktop_setup_v = desktop_dir / "CNC_LanTransfer_Setup_v1.02.exe"
            desktop_setup = desktop_dir / "CNC_LanTransfer_Setup.exe"
            try:
                shutil.copy2(setup_file_v, desktop_setup_v)
                shutil.copy2(setup_file_v, desktop_setup)
                shutil.copy2(setup_file_v, setup_archive_dir / setup_file_v.name)
                print(f"    -> Đã đồng bộ Bộ Cài Đặt ra Desktop & Setup\\App: {setup_archive_dir / setup_file_v.name}")
            except Exception as e:
                print(f"    [!] Không thể copy Bộ Cài Đặt ra Desktop: {e}")
        else:
            print("    [!] Không thể biên dịch file cài đặt bằng Inno Setup.")
    else:
        print("\n[!] Bỏ qua bước Inno Setup (không tìm thấy ISCC.exe hoặc installer.iss).")

    # 5. Tạo gói Portable ZIP hoàn chỉnh
    print(f"\n[*] Đang đóng gói Bản Nén Di Động (Portable ZIP v1.02)...")
    portable_zip_dist_v = dist_dir / "CNC_LanTransfer_Portable_v1.02.zip"
    portable_zip_dist = dist_dir / "CNC_LanTransfer_Portable.zip"
    desktop_zip_v = desktop_dir / "CNC_LanTransfer_Portable_v1.02.zip"
    desktop_zip = desktop_dir / "CNC_LanTransfer_Portable.zip"
    
    guide_text = (
        "========================================================\n"
        "   PHẦN MỀM CNC LAN TRANSFER v1.02 - TRUYỀN TỆP CNC   \n"
        "========================================================\n\n"
        "HƯỚNG DẪN SỬ DỤNG CHO MÁY TÍNH XƯỞNG:\n"
        "1. Cách 1 (Khuyên dùng): Chạy tệp 'CNC_LanTransfer_Setup_v1.02.exe' để cài đặt tự động,\n"
        "   phần mềm sẽ tự tạo Shortcut ngoài màn hình chính (Desktop) và trong Start Menu.\n"
        "2. Cách 2 (Dùng ngay): Giải nén thư mục này hoặc chạy trực tiếp tệp 'CNC_LanTransfer.exe'.\n"
        "3. Phần mềm KHÔNG CẦN CÀI ĐẶT thêm Python hay bất kỳ driver nào khác.\n"
        "4. Đảm bảo máy tính và máy CNC cùng cắm chung dây mạng LAN (hoặc Switch mạng xưởng).\n"
        "5. Địa chỉ IP mặc định đã thiết lập sẵn là: 192.168.1.145 (hoặc chọn máy trong danh sách).\n"
        "6. Bấm 'Kết Nối Máy CNC' để tự động nạp danh sách tệp từ máy CNC.\n"
        "7. Chọn tệp/thư mục bên máy tính và bấm 'Nạp CNC' để truyền tệp sang máy.\n"
        "8. Chọn tệp/thư mục bên máy CNC và bấm 'Tải về' để sao chép về máy tính.\n"
        "9. Tự động ghi nhớ thư mục làm việc lần cuối sử dụng trên PC (không cố định).\n"
    )
    
    with zipfile.ZipFile(portable_zip_dist_v, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(exe_file, arcname=f"{output_name}.exe")
        zf.writestr("Huong_Dan_Su_Dung.txt", guide_text.encode("utf-8"))
        for f in (PROJECT_ROOT / "lnc_engine").iterdir():
            if f.is_file() and not f.name.endswith(".cs") and not f.name.endswith(".pdb"):
                zf.write(f, arcname=f"lnc_engine/{f.name}")
        for f in (PROJECT_ROOT / "config").iterdir():
            if f.is_file():
                zf.write(f, arcname=f"config/{f.name}")
        for f in (PROJECT_ROOT / "assets").iterdir():
            if f.is_file():
                zf.write(f, arcname=f"assets/{f.name}")

    try:
        shutil.copy2(portable_zip_dist_v, portable_zip_dist)
        shutil.copy2(portable_zip_dist_v, desktop_zip_v)
        shutil.copy2(portable_zip_dist_v, desktop_zip)
        shutil.copy2(portable_zip_dist_v, setup_archive_dir / portable_zip_dist_v.name)
    except Exception:
        pass

    installed_exe = Path(r"C:\Users\Admin\AppData\Local\Programs\CNC LAN Transfer\CNC_LanTransfer.exe")
    if installed_exe.parent.exists():
        try:
            shutil.copy2(exe_file, installed_exe)
            installed_bridge = installed_exe.parent / "lnc_engine" / "LncBridge.exe"
            if exe_bridge.exists() and installed_bridge.parent.exists():
                shutil.copy2(exe_bridge, installed_bridge)
            print(f"    -> Đã cập nhật bản cài đặt hệ thống: {installed_exe}")
        except Exception as e:
            print(f"    [!] Không thể copy vào bản cài đặt: {e}")

    print(f"\n🎉 [3/3] ĐÃ TẠO GÓI PORTABLE ZIP THÀNH CÔNG:")
    print(f"    Vị trí: {portable_zip_dist_v}")
    print(f"    Dung lượng: {portable_zip_dist_v.stat().st_size:,} bytes")
    print(f"    -> Đã đồng bộ ra Desktop: {desktop_zip_v}")

    # 6. Dọn dẹp các tệp build tạm thời để tối ưu dung lượng ổ đĩa
    if build_dir.exists():
        try:
            shutil.rmtree(build_dir, ignore_errors=True)
            print(f"\n[*] Đã dọn dẹp thư mục đệm build/ tạm thời ({build_dir.name}).")
        except Exception:
            pass

    # Xóa bản không gắn version cũ trong dist nếu có để đồng bộ v1.02
    for old_file in [dist_dir / "CNC_LanTransfer_Setup.exe", dist_dir / "CNC_LanTransfer_Portable.zip"]:
        if old_file.exists():
            try:
                old_file.unlink()
            except Exception:
                pass

    print("\n" + "=" * 65)
    print("   HOÀN THÀNH TOÀN BỘ CÔNG TÁC ĐÓNG GÓI BẢN CUỐI v1.02!")
    print("=" * 65)
    print(f"1. Bộ cài đặt (Installer) : {desktop_dir / 'CNC_LanTransfer_Setup_v1.02.exe'}")
    print(f"2. File chạy trực tiếp    : {desktop_dir / 'CNC_LanTransfer.exe'}")
    print(f"3. Bản nén gửi xưởng      : {desktop_dir / 'CNC_LanTransfer_Portable_v1.02.zip'}")
    print("=" * 65)
    return True

if __name__ == "__main__":
    build()
