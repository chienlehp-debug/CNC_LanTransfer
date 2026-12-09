# -*- coding: utf-8 -*-
"""
Kiểm thử tự động các module của CNC LAN Transfer.
"""

import sys
from pathlib import Path

# Đảm bảo đường dẫn gốc của dự án được thêm vào sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config_manager import ConfigManager
from src.core.ftp_client import FTPClient
from src.core.smb_client import SMBClient
from src.core.lnc_client import LNCClient
from src.core.transfer_engine import TransferEngine
from src.core.watcher import FolderWatcher
from src.gui.gcode_viewer import GCodeParser


def test_config():
    print("-> Test ConfigManager...")
    cfg = ConfigManager()
    machines = cfg.get_machines()
    assert len(machines) > 0, "Phải có ít nhất 1 máy cấu hình"
    active = cfg.get_active_machine()
    assert active is not None, "Phải có máy active"
    print("   [OK] ConfigManager hoạt động chính xác! Máy active:", active.get("name"))


def test_smb_unc():
    print("-> Test SMBClient UNC path generator...")
    smb = SMBClient("192.168.1.50", "CNC_Share", "GCode/ProjectA")
    unc = smb.get_target_unc_path()
    expected = r"\\192.168.1.50\CNC_Share\GCode\ProjectA"
    assert unc == expected, f"UNC path sai: {unc} != {expected}"
    print("   [OK] SMB UNC path chuẩn:", unc)


def test_engine_init():
    print("-> Test TransferEngine...")
    cfg = ConfigManager()
    engine = TransferEngine(cfg)
    assert engine.queue.empty(), "Hàng đợi ban đầu phải rỗng"
    print("   [OK] TransferEngine khởi tạo thành công!")


def test_lnc_bridge_presence():
    print("-> Test LNC Bridge Engine...")
    lnc = LNCClient(host="192.168.1.145")
    exe_path, dir_path = lnc._find_bridge()
    assert exe_path is not None and Path(exe_path).exists(), "LncBridge.exe không tồn tại hoặc không tìm thấy!"
    print(f"   [OK] LncBridge.exe sẵn sàng tại: {exe_path}")


def test_gcode_parser(tmp_path):
    print("-> Test GCodeParser...")
    sample_file = tmp_path / "sample.nc"
    sample_file.write_text("G90\nG00 X0 Y0 Z5\nG01 Z-15 F1000\nG01 X100 Y0\nG01 X100 Y50\nG01 X0 Y50\nG01 X0 Y0\nG00 Z5\nM30\n")
    info = GCodeParser.parse_file(sample_file)
    assert info is not None, "Không phân tích được tệp G-code!"
    assert info["width"] == 100.0, f"Chiều rộng width sai: {info['width']}"
    assert info["height"] == 50.0, f"Chiều dài height sai: {info['height']}"
    assert info["min_z"] == -15.0, f"Độ sâu Z sai: {info['min_z']}"
    assert len(info["cut_chains"]) > 0, "Không có chuỗi đường cắt!"
    print(f"   [OK] GCodeParser phân tích thành công: Width={info['width']}mm, Height={info['height']}mm, Z_min={info['min_z']}mm")


def test_folder_transfer_simulation(tmp_path):
    print("-> Test cấu trúc truyền tải thư mục...")
    # Tạo thư mục test với các file giả lập
    test_dir = tmp_path / "Du_An_Tu_Bep"
    test_dir.mkdir(parents=True, exist_ok=True)
    sub_dir = test_dir / "Vach_Ngan"
    sub_dir.mkdir(parents=True, exist_ok=True)

    (test_dir / "Tam_01_HoiTrai.nc").write_text("G00 X0 Y0\nG01 Z-17\nM30")
    (test_dir / "Tam_02_HoiPhai.nc").write_text("G00 X0 Y0\nG01 Z-17\nM30")
    (sub_dir / "Tam_03_Dot.nc").write_text("G00 X0 Y0\nG01 Z-17\nM30")

    all_files = list(test_dir.rglob("*.nc"))
    assert len(all_files) == 3, "Phải tìm thấy 3 tệp tin .nc"
    print(f"   [OK] Giả lập thư mục dự án gồm {len(all_files)} tệp trong các thư mục con thành công!")


def test_lnc_name_normalization():
    print("-> Test LNC 31-char / 21-char & Vietnamese normalization...")
    # Short names must stay untouched
    assert LNCClient.normalize_file_name("VIEN 50MM.NC") == "VIEN 50MM.NC"
    assert LNCClient.normalize_file_name("022_MDF_101_SON_TRANG_17.5MM.nc") == "022_MDF_101_SON_TRANG_17.5MM.nc"
    assert LNCClient.normalize_folder_name("BEP+TU RUOU_A.TRUONG") == "BEP+TU RUOU_A.TRUONG"

    # Long filenames (>31) must shrink <= 31 while keeping .nc and distinguishing _A/_B
    f_a = LNCClient.normalize_file_name("001_MDF_VERNEER_OC_CHO_17.5MM_A.nc")
    f_b = LNCClient.normalize_file_name("001_MDF_VERNEER_OC_CHO_17.5MM_B.nc")
    assert len(f_a) <= 31 and f_a.endswith(".nc"), f"Invalid normalized A: {f_a}"
    assert len(f_b) <= 31 and f_b.endswith(".nc"), f"Invalid normalized B: {f_b}"
    assert f_a != f_b, f"Collision between _A and _B: {f_a} == {f_b}"

    # Long folders (>21) must shrink <= 21 so ncfiles_0/<folder> <= 31
    d_long = LNCClient.normalize_folder_name("BEP+TU RUOU_A.TRUONG - test")
    assert len(d_long) <= 21, f"Folder too long: {d_long} ({len(d_long)})"
    assert len(f"ncfiles_0/{d_long}") <= 31

    # Vietnamese diacritics stripped cleanly
    f_vn = LNCClient.normalize_file_name("Bếp + Tủ Rượu Đẹp.nc")
    assert f_vn.isascii() and len(f_vn) <= 31 and f_vn.endswith(".nc"), f"Bad VN: {f_vn}"
    print(f"   [OK] LNC name normalization: _A='{f_a}', folder='{d_long}', VN='{f_vn}'")


if __name__ == "__main__":
    test_config()
    test_smb_unc()
    test_engine_init()
    test_lnc_bridge_presence()
    test_lnc_name_normalization()
    
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        test_gcode_parser(p)
        test_folder_transfer_simulation(p)
    
    print("\n🎉 TẤT CẢ CÁC BÀI KIỂM THỬ ĐỀU ĐẠT CHUẨN!")

