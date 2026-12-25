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


def test_gcode_thickness_and_warnings(tmp_path):
    print("-> Test GCodeParser thickness, toolpath & height-above-board warnings...")
    from src.gui.gcode_viewer import GCodeParser

    # 1. Filename & comment thickness parsing
    assert GCodeParser._extract_filename_thickness("001_KL_608_17.5MM_1TRUOC.nc") == 17.5
    assert GCodeParser._extract_filename_thickness("002_MDF_18MM_2SAU.nc") == 18.0
    assert GCodeParser._extract_filename_thickness("HAU_TRANG_7MM.NC") == 7.0
    assert GCodeParser._extract_filename_thickness("panel_1200x2400mm.nc") is None
    assert GCodeParser._extract_comment_thickness(["(THICKNESS=17.5mm)", "G00 Z30"]) == 17.5

    # 2. Normal top-datum file (G00 Z30 rapid + vertical plunge G01 Z-17.6): NO air-cut warning!
    normal_f = tmp_path / "001_KL_608_17.5MM_2SAU.nc"
    normal_f.write_text(
        "T1 M6\nG90\nG00 X0 Y0 Z30\nG01 Z-17.6 F3000\nG01 X200 Y0\nG02 X250 Y50 R50\nG00 Z30\nM30\n"
    )
    d_norm = GCodeParser.parse_file(normal_f)
    assert d_norm["tools"] == ["T1"]
    assert d_norm["analysis"]["datum"] == "top"
    assert d_norm["analysis"]["thickness"] == 17.5
    assert d_norm["analysis"]["thickness_source"] == "tên file"
    assert not any(w["code"] in ("CUT_ABOVE_BOARD", "CUT_ABOVE_THICKNESS", "RAPID_IN_BOARD", "CUT_TOO_DEEP") for w in d_norm["analysis"]["warnings"])
    assert len(d_norm["segments"]) > 4

    # 3. Same-name modified file must produce a different hash
    h1 = d_norm["file_hash"]
    normal_f.write_text(
        "T1 M6\nG90\nG00 X0 Y0 Z30\nG01 Z-17.6 F3000\nG01 X210 Y0\nG00 Z30\nM30\n"
    )
    d_mod = GCodeParser.parse_file(normal_f)
    assert d_mod["file_hash"] != h1

    # 4. Bottom-datum file cutting HIGHER than board thickness (Z=20 > 17.5mm) -> ERROR warning!
    above_bot = tmp_path / "002_MDF_17.5MM_BOT.nc"
    above_bot.write_text(
        "T2 M6\nG90\nG00 X0 Y0 Z35\nG01 Z20 F4000\nG01 X300 Y0 Z20\nG01 X300 Y100 Z20\nG00 Z35\nM30\n"
    )
    d_ab = GCodeParser.parse_file(above_bot)
    assert d_ab["analysis"]["datum"] == "bottom"
    assert any(w["code"] == "CUT_ABOVE_THICKNESS" and w["level"] == "error" for w in d_ab["analysis"]["warnings"])
    assert len(d_ab["analysis"]["above_board_indices"]) >= 2

    # 5. Top-datum file cutting above board surface (Z=+2.5 > 0) -> ERROR warning!
    above_top = tmp_path / "003_MDF_18MM_TOP_AIR.nc"
    above_top.write_text(
        "G90\nG00 X0 Y0 Z30\nG01 Z-18 F4000\nG01 X100 Y0\nG01 Z2.5\nG01 X200 Y0 Z2.5\nG00 Z30\nM30\n"
    )
    d_at = GCodeParser.parse_file(above_top)
    assert d_at["analysis"]["datum"] == "top"
    assert any(w["code"] == "CUT_ABOVE_BOARD" and w["level"] == "error" for w in d_at["analysis"]["warnings"])

    # 6. Top-datum rapid G00 below board surface + cut too deep
    danger_f = tmp_path / "004_MDF_17MM_DANGER.nc"
    danger_f.write_text(
        "G90\nG00 X0 Y0 Z-1\nG00 X100 Y0\nG01 Z-20 F3000\nG01 X200 Y0\nM30\n"
    )
    d_dg = GCodeParser.parse_file(danger_f)
    codes = {w["code"] for w in d_dg["analysis"]["warnings"]}
    assert "RAPID_IN_BOARD" in codes and "CUT_TOO_DEEP" in codes

    # 7. Manual thickness override on bottom-datum file
    d_ov = GCodeParser.analyze_z_and_thickness(
        GCodeParser.parse_file(
            _write_tmp(tmp_path / "no_thk.nc", "G90\nG00 X0 Y0 Z30\nG01 Z15 F2000\nG01 X100 Y0 Z15\nM30\n")
        ),
        datum_mode="bottom",
        manual_thickness=12.0,
    )
    assert any(w["code"] == "CUT_ABOVE_THICKNESS" for w in d_ov["warnings"])
    # 8. Regression: initial G00 before any Z must NOT trigger false RAPID_IN_BOARD at Z=0.00!
    first_z_f = tmp_path / "005_MDF_17.5MM_FIRST_Z.nc"
    first_z_f.write_text(
        "T1 M6\nG90\nG00 X100 Y100\nG00 Z57\nG01 Z4 F5000\nG01 X300 Y100 Z4\nG00 Z57\nM30\n"
    )
    d_fz = GCodeParser.parse_file(first_z_f)
    assert d_fz["analysis"]["datum"] == "bottom"
    assert not any(w["code"] == "RAPID_IN_BOARD" for w in d_fz["analysis"]["warnings"]), d_fz["analysis"]["warnings"]

    print("   [OK] GCode thickness, toolpath & height warnings passed!")


def _write_tmp(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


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


def test_network_helpers_and_diagnostics():
    print("-> Test LNC IPv4, scan classification & endpoint diagnostics...")
    from unittest.mock import patch

    assert LNCClient.is_valid_ipv4("192.168.1.100")
    assert not LNCClient.is_valid_ipv4("192.168.1.999")
    assert not LNCClient.is_valid_ipv4("192.168.1")
    assert not LNCClient.is_valid_ipv4("abc.def.ghi.jkl")

    # 5555 must beat 445; 2100 must map to ftp:2100 even when 445 is also open
    c_lnc = LNCClient._classify_scan_ports("192.168.1.100", [445, 5555])
    assert c_lnc["protocol"] == "lnc" and c_lnc["port"] == 5555 and c_lnc["priority"] == 0
    c_ftp2100 = LNCClient._classify_scan_ports("192.168.1.145", [445, 2100])
    assert c_ftp2100["protocol"] == "ftp" and c_ftp2100["port"] == 2100 and c_ftp2100["priority"] == 1
    c_gw_smb = LNCClient._classify_scan_ports("192.168.1.1", [445])
    assert "Router" in c_gw_smb["type"] and c_gw_smb["priority"] > c_ftp2100["priority"]

    # Diagnose: invalid IP
    ok, lvl, msg = LNCClient.diagnose_endpoint("192.168.1.300", 5555)
    assert not ok and lvl == "error"

    # Diagnose: ICMP blocked but TCP port open -> must still succeed!
    with patch.object(LNCClient, "get_local_ips", return_value=["192.168.1.10"]), \
         patch.object(LNCClient, "ping_host", return_value=False), \
         patch.object(LNCClient, "_is_tcp_port_open", side_effect=lambda ip, p, timeout=1.0: p == 5555):
        ok, lvl, msg = LNCClient.diagnose_endpoint("192.168.1.100", 5555)
        assert ok and lvl == "ok" and "Ping bị chặn" in msg

    # Diagnose: target port 5555 closed, alt port 2100 open
    with patch.object(LNCClient, "get_local_ips", return_value=["192.168.1.10"]), \
         patch.object(LNCClient, "ping_host", return_value=True), \
         patch.object(LNCClient, "_is_tcp_port_open", side_effect=lambda ip, p, timeout=1.0: p == 2100):
        ok, lvl, msg = LNCClient.diagnose_endpoint("192.168.1.100", 5555)
        assert not ok and lvl == "warn" and "2100" in msg

    # Diagnose: .1 router ping-only warning
    with patch.object(LNCClient, "get_local_ips", return_value=["192.168.1.10"]), \
         patch.object(LNCClient, "ping_host", return_value=True), \
         patch.object(LNCClient, "_is_tcp_port_open", return_value=False):
        ok, lvl, msg = LNCClient.diagnose_endpoint("192.168.1.1", 5555)
        assert not ok and lvl == "warn" and "Router" in msg

    # Diagnose: subnet mismatch clearly reported when unreachable
    with patch.object(LNCClient, "get_local_ips", return_value=["192.168.100.15"]), \
         patch.object(LNCClient, "ping_host", return_value=False), \
         patch.object(LNCClient, "_is_tcp_port_open", return_value=False):
        ok, lvl, msg = LNCClient.diagnose_endpoint("192.168.1.100", 5555)
        assert not ok and lvl == "error" and "LỆCH DẢI MẠNG" in msg and "192.168.100.15" in msg

    print("   [OK] Network helpers & diagnostics passed!")


if __name__ == "__main__":
    test_config()
    test_smb_unc()
    test_engine_init()
    test_lnc_bridge_presence()
    test_lnc_name_normalization()
    test_network_helpers_and_diagnostics()
    
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        test_gcode_parser(p)
        test_gcode_thickness_and_warnings(p)
        test_folder_transfer_simulation(p)
    
    print("\n🎉 TẤT CẢ CÁC BÀI KIỂM THỬ ĐỀU ĐẠT CHUẨN!")

