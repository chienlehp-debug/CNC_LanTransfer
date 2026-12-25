# -*- coding: utf-8 -*-
"""
Script đóng gói toàn diện CNC LAN Transfer v1.03 (Release Build):
1. Tự động đóng tiến trình CNC_LanTransfer.exe đang chạy.
2. Biên dịch lại LncBridge.exe (C# .NET x86, /target:winexe).
3. Build PyInstaller HOÀN TOÀN trên ổ NTFS cục bộ (%TEMP%) để tránh lỗi DriveFS.
4. Đóng gói Trình cài đặt Inno Setup: CNC_LanTransfer_Setup_v1.03.exe.
5. Đóng gói Bản nén di động: CNC_LanTransfer_Portable_v1.03.zip.
6. Đồng bộ bản phát hành vào H:\\My Drive\\AI_Antigravity\\Setup\\App\\CNC_LanTransfer\\
   và xác thực SHA-256 + CArchiveReader toàn vẹn.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

VERSION = "v2.0"
OUTPUT_NAME = "CNC_LanTransfer"
PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_BUILD_ROOT = Path(tempfile.gettempdir()) / "CNC_LanTransfer_build"
LOCAL_SETUP_DIR = PROJECT_ROOT.parent / "Setup" / "App" / "CNC_LanTransfer"
GDRIVE_SETUP_DIR = Path(r"H:\My Drive\AI_Antigravity\Setup\App\CNC_LanTransfer")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def kill_running_processes():
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", f"{OUTPUT_NAME}.exe", "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.8)
        except Exception:
            pass


def find_iscc():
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
    return Path(which_iscc) if which_iscc else None


def verify_pyinstaller_archive(exe_path: Path) -> bool:
    from PyInstaller.archive.readers import CArchiveReader
    reader = CArchiveReader(str(exe_path))
    entries = len(reader.toc)
    print(f"    [OK] CArchiveReader({exe_path.name}): {entries} entries, {exe_path.stat().st_size:,} bytes")
    return entries > 0


def copy_and_verify(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    s_hash = sha256_file(src)
    d_hash = sha256_file(dst)
    if s_hash != d_hash:
        raise RuntimeError(f"SHA-256 mismatch: {src} ({s_hash}) != {dst} ({d_hash})")
    print(f"    [OK] Synced & SHA-256 verified -> {dst}")


def build():
    print("=" * 65)
    print(f"   ĐÓNG GÓI PHÁT HÀNH CNC LAN TRANSFER {VERSION}")
    print("=" * 65)

    kill_running_processes()

    # 1. Biên dịch LncBridge.exe (x86 winexe)
    cs_file = PROJECT_ROOT / "lnc_engine" / "LncBridge.cs"
    exe_bridge = PROJECT_ROOT / "lnc_engine" / "LncBridge.exe"
    csc_compiler = Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe")
    if csc_compiler.exists() and cs_file.exists():
        print("\n[*] Biên dịch LncBridge.exe (x86, /target:winexe)...")
        res_csc = subprocess.run([
            str(csc_compiler),
            "/target:winexe",
            "/platform:x86",
            "/optimize+",
            "/nologo",
            f"/out:{exe_bridge}",
            str(cs_file),
        ])
        if res_csc.returncode != 0:
            raise RuntimeError(f"Biên dịch LncBridge.exe lỗi mã {res_csc.returncode}")
        print("    -> Biên dịch LncBridge.exe thành công!")

    # 2. Build PyInstaller hoàn toàn trên ổ NTFS cục bộ (%TEMP%)
    if LOCAL_BUILD_ROOT.exists():
        shutil.rmtree(LOCAL_BUILD_ROOT, ignore_errors=True)
    local_work = LOCAL_BUILD_ROOT / "work"
    local_dist = LOCAL_BUILD_ROOT / "dist"
    local_work.mkdir(parents=True, exist_ok=True)
    local_dist.mkdir(parents=True, exist_ok=True)

    main_script = PROJECT_ROOT / "src" / "main.py"
    icon_file = PROJECT_ROOT / "assets" / "app_icon.ico"
    version_file = PROJECT_ROOT / "version_info.txt"

    cmd = [
        sys.executable,
        "-m", "PyInstaller",
        "--noconsole",
        "--onefile",
        f"--name={OUTPUT_NAME}",
        f"--distpath={local_dist}",
        f"--workpath={local_work}",
        f"--specpath={LOCAL_BUILD_ROOT}",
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

    print(f"\n[*] Chạy PyInstaller trên NTFS cục bộ: {LOCAL_BUILD_ROOT}...")
    if subprocess.call(cmd) != 0:
        raise RuntimeError("PyInstaller build thất bại!")

    local_exe = local_dist / f"{OUTPUT_NAME}.exe"
    verify_pyinstaller_archive(local_exe)

    # Copy về dist/ dự án
    dist_dir = PROJECT_ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    dist_exe = dist_dir / f"{OUTPUT_NAME}.exe"
    copy_and_verify(local_exe, dist_exe)

    # 3. Đóng gói Inno Setup trên NTFS cục bộ rồi copy về dist/ và Setup Archive
    setup_name = f"{OUTPUT_NAME}_Setup_{VERSION}.exe"
    local_setup = local_dist / setup_name
    iss_file = PROJECT_ROOT / "installer.iss"
    iscc_path = find_iscc()
    setup_built = False

    if iscc_path and iss_file.exists():
        print(f"\n[*] Tạo bộ cài đặt {setup_name} bằng Inno Setup...")
        res_iscc = subprocess.call([
            str(iscc_path),
            f"/O{local_dist}",
            str(iss_file),
        ])
        if res_iscc == 0 and local_setup.exists():
            copy_and_verify(local_setup, dist_dir / setup_name)
            setup_built = True
        else:
            print(f"    [!] Inno Setup thất bại (code={res_iscc})")

    # 4. Đóng gói Portable ZIP trên NTFS cục bộ
    portable_name = f"{OUTPUT_NAME}_Portable_{VERSION}.zip"
    local_zip = local_dist / portable_name
    guide_text = (
        "========================================================\n"
        f"   PHẦN MỀM CNC LAN TRANSFER {VERSION} - TRUYỀN TỆP CNC   \n"
        "========================================================\n\n"
        "CẬP NHẬT MỚI:\n"
        "- Giao diện bo tròn đồng bộ tông màu Đen–Đỏ ZoneLock.\n"
        "- Không tự động rút gọn tên thư mục (tự fallback FTP 2100/21 khi > 21 ký tự).\n"
        "- Kéo giãn linh động khung PC+CNC / Xem trước đường dao, nhớ kích thước cửa sổ.\n"
        "- Giữ logo tác giả CLV (tách nền tối).\n\n"
        "HƯỚNG DẪN SỬ DỤNG:\n"
        f"1. Khuyên dùng: Chạy '{setup_name}' để cài đặt tự động.\n"
        f"2. Dùng ngay: Giải nén và chạy '{OUTPUT_NAME}.exe'.\n"
    )
    print(f"\n[*] Đóng gói {portable_name}...")
    with zipfile.ZipFile(local_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(local_exe, arcname=f"{OUTPUT_NAME}.exe")
        zf.writestr("Huong_Dan_Su_Dung.txt", guide_text.encode("utf-8"))
        for f in (PROJECT_ROOT / "lnc_engine").iterdir():
            if f.is_file() and not f.name.endswith((".cs", ".pdb")):
                zf.write(f, arcname=f"lnc_engine/{f.name}")
        for f in (PROJECT_ROOT / "config").iterdir():
            if f.is_file():
                zf.write(f, arcname=f"config/{f.name}")
        for f in (PROJECT_ROOT / "assets").iterdir():
            if f.is_file():
                zf.write(f, arcname=f"assets/{f.name}")

    # Xác thực exe giải nén từ ZIP
    extract_dir = LOCAL_BUILD_ROOT / "zip_verify"
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(local_zip, "r") as zf:
        zf.extract(f"{OUTPUT_NAME}.exe", path=extract_dir)
    verify_pyinstaller_archive(extract_dir / f"{OUTPUT_NAME}.exe")
    copy_and_verify(local_zip, dist_dir / portable_name)

    # 5. Đồng bộ Desktop (chỉ giữ EXE chạy trực tiếp, xóa hết file cài cũ) & Setup\App\CNC_LanTransfer
    desktop_dir = Path.home() / "Desktop"
    copy_and_verify(local_exe, desktop_dir / f"{OUTPUT_NAME}.exe")

    for old_f in desktop_dir.iterdir():
        if old_f.is_file() and old_f.name.startswith((f"{OUTPUT_NAME}_Setup_", f"{OUTPUT_NAME}_Portable_")):
            try:
                old_f.unlink()
                print(f"    [CLEAN] Đã xóa file cài cũ ngoài Desktop: {old_f}")
            except Exception as e:
                print(f"    [!] Không xóa được {old_f}: {e}")

    for old_f in dist_dir.iterdir():
        if old_f.is_file() and old_f.name not in (f"{OUTPUT_NAME}.exe", setup_name, portable_name):
            if old_f.name.startswith((f"{OUTPUT_NAME}_Setup_", f"{OUTPUT_NAME}_Portable_")):
                try:
                    old_f.unlink()
                    print(f"    [CLEAN] Đã xóa bản cũ: {old_f}")
                except Exception as e:
                    print(f"    [!] Không xóa được {old_f}: {e}")

    for setup_dir in (LOCAL_SETUP_DIR, GDRIVE_SETUP_DIR):
        if setup_dir.parent.parent.exists():
            print(f"\n[*] Đồng bộ bản phát hành vào: {setup_dir}...")
            setup_dir.mkdir(parents=True, exist_ok=True)
            if setup_built:
                copy_and_verify(local_setup, setup_dir / setup_name)
            copy_and_verify(local_zip, setup_dir / portable_name)
            # Dọn sạch các bản Setup / Portable cũ hơn
            for old_f in setup_dir.iterdir():
                if old_f.is_file() and old_f.name not in (setup_name, portable_name):
                    if old_f.name.startswith(f"{OUTPUT_NAME}_"):
                        old_f.unlink()
                        print(f"    [CLEAN] Đã xóa bản cũ: {old_f}")

    # Cập nhật bản đã cài đặt cục bộ nếu có
    installed_exe = Path(r"C:\Users\Admin\AppData\Local\Programs\CNC LAN Transfer\CNC_LanTransfer.exe")
    if installed_exe.parent.exists():
        try:
            copy_and_verify(local_exe, installed_exe)
            inst_bridge = installed_exe.parent / "lnc_engine" / "LncBridge.exe"
            if exe_bridge.exists() and inst_bridge.parent.exists():
                copy_and_verify(exe_bridge, inst_bridge)
        except Exception as e:
            print(f"    [!] Không thể cập nhật bản đã cài: {e}")

    # Dọn dẹp thư mục build tạm trên NTFS cục bộ
    shutil.rmtree(LOCAL_BUILD_ROOT, ignore_errors=True)

    print("\n" + "=" * 65)
    print(f"   HOÀN TẤT ĐÓNG GÓI CNC LAN TRANSFER {VERSION}!")
    print("=" * 65)
    print(f"  EXE        : {dist_exe}")
    if setup_built:
        print(f"  Installer  : {dist_dir / setup_name}")
    print(f"  Portable   : {dist_dir / portable_name}")
    if GDRIVE_SETUP_DIR.exists():
        print(f"  Setup Dir  : {GDRIVE_SETUP_DIR}")
    print("=" * 65)
    return True


if __name__ == "__main__":
    build()
