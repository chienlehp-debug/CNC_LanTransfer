# -*- coding: utf-8 -*-
import os
import shutil
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.lnc_client import LNCClient

def test_download_real_files():
    print("=== TEST 1: KIEM TRA TAI TEP THUC TU CNC VE PC ===")
    test_pc_dir = PROJECT_ROOT / "tests" / "test_download_output"
    if test_pc_dir.exists():
        shutil.rmtree(test_pc_dir)
    test_pc_dir.mkdir(parents=True, exist_ok=True)

    client = LNCClient(host="192.168.1.145", staging_dir=test_pc_dir)

    # 1. Tai tep don CANH CAT LAI_17MM.NC
    ok, msg = client.download_file_to_pc("CANH CAT LAI_17MM.NC", test_pc_dir)
    assert ok, f"Loi tai file: {msg}"
    f1 = test_pc_dir / "CANH CAT LAI_17MM.NC"
    assert f1.exists(), "Tep CANH CAT LAI_17MM.NC khong ton tai tren PC!"
    sz1 = f1.stat().st_size
    print(f"  [OK] File 1: {f1.name} - Dung luong: {sz1:,} bytes (Khong phai 1KB dummy!)")
    assert sz1 > 10000, f"Dung luong qua nho: {sz1}"
    content1 = f1.read_text(encoding="latin1")
    assert "M30" in content1 or "M05" in content1, "File khong co noi dung G-code hop le!"

    # 2. Tai tep VIEN 50MM.NC
    ok, msg = client.download_file_to_pc("VIEN 50MM.NC", test_pc_dir)
    assert ok, f"Loi tai file: {msg}"
    f2 = test_pc_dir / "VIEN 50MM.NC"
    assert f2.exists(), "Tep VIEN 50MM.NC khong ton tai tren PC!"
    sz2 = f2.stat().st_size
    print(f"  [OK] File 2: {f2.name} - Dung luong: {sz2:,} bytes")
    assert sz2 > 1000, f"Dung luong qua nho: {sz2}"

    # 3. Tai thu muc /101MM_17MM
    ok, msg = client.download_file_to_pc("/101MM_17MM", test_pc_dir)
    assert ok, f"Loi tai thu muc: {msg}"
    d1 = test_pc_dir / "101MM_17MM"
    assert d1.exists() and d1.is_dir(), "Thu muc 101MM_17MM khong ton tai hoac bi tao thanh tep gia!"
    sub_files1 = list(d1.glob("*.nc")) + list(d1.glob("*.NC"))
    print(f"  [OK] Thu muc 1: {d1.name} la thu muc hop le, chua {len(sub_files1)} tep .nc ben trong:")
    for sf in sub_files1:
        print(f"      - {sf.name} ({sf.stat().st_size:,} bytes)")
    assert len(sub_files1) >= 1, "Thu muc khong chua tep .nc nao!"

    # 4. Tai thu muc /Khach Bep_A.Hai
    ok, msg = client.download_file_to_pc("/Khach Bep_A.Hai", test_pc_dir)
    assert ok, f"Loi tai thu muc: {msg}"
    d2 = test_pc_dir / "Khach Bep_A.Hai"
    assert d2.exists() and d2.is_dir(), "Thu muc Khach Bep_A.Hai khong phai thu muc hop le!"
    sub_files2 = list(d2.glob("*.nc")) + list(d2.glob("*.NC"))
    print(f"  [OK] Thu muc 2: {d2.name} la thu muc hop le (KHONG BI DOI THANH HAI File 1KB!), chua {len(sub_files2)} tep .nc:")
    for sf in sub_files2:
        print(f"      - {sf.name} ({sf.stat().st_size:,} bytes)")
    assert len(sub_files2) >= 1, "Thu muc khong chua tep .nc nao!"

    # Clean up test output
    shutil.rmtree(test_pc_dir)
    print("=== TEST 1 HOAN TAT XUAT SAC! ===\n")


def test_upload_real_files():
    print("=== TEST 2: KIEM TRA NAP TEP VA THU MUC TU PC SANG CNC ===")
    test_src_dir = PROJECT_ROOT / "tests" / "test_upload_input"
    if test_src_dir.exists():
        shutil.rmtree(test_src_dir)
    test_src_dir.mkdir(parents=True, exist_ok=True)

    client = LNCClient(host="192.168.1.145")

    # Tao tep mau co noi dung G-code chuan
    test_file = test_src_dir / "Test_Nap_Canh_Tu.NC"
    test_file.write_text("M98 P406\nG54 G90\nG00 X100 Y200 Z10\nG01 Z-15 F3000\nM30\n")

    ok, msg = client.upload_file(test_file)
    assert ok, f"Loi upload file: {msg}"
    cnc_files = client.list_cnc_files()
    found = any(f["name"] == "Test_Nap_Canh_Tu.NC" for f in cnc_files)
    assert found, "Tep khong xuat hien tren danh sach may CNC!"
    print(f"  [OK] Da nap tep Test_Nap_Canh_Tu.NC vao danh sach may CNC thanh cong: {msg}")

    # Tao thu muc mau
    test_folder = test_src_dir / "Du_An_Tu_Ao_Moi"
    test_folder.mkdir(parents=True, exist_ok=True)
    (test_folder / "001_Canh_1.nc").write_text("G90 G54\nM30\n")
    (test_folder / "002_Canh_2.nc").write_text("G90 G54\nM30\n")

    ok, msg = client.upload_folder(test_folder)
    assert ok, f"Loi upload folder: {msg}"
    cnc_files = client.list_cnc_files()
    found_folder = any(f["name"] == "/Du_An_Tu_Ao_Moi" for f in cnc_files)
    assert found_folder, "Thu muc khong xuat hien tren danh sach may CNC!"
    print(f"  [OK] Da nap thu muc /Du_An_Tu_Ao_Moi vao danh sach may CNC thanh cong: {msg}")

    # Don dep
    client.delete_cnc_file("Test_Nap_Canh_Tu.NC")
    client.delete_cnc_file("/Du_An_Tu_Ao_Moi")
    shutil.rmtree(test_src_dir)
    print("=== TEST 2 HOAN TAT XUAT SAC! ===\n")


def test_ui_disconnect_behavior():
    print("=== TEST 3: KIEM TRA LOGIC NUT NGAT KET NOI TREN GIAO DIEN ===")
    import tkinter as tk
    from src.gui.app import CNCApp

    root = tk.Tk()
    root.withdraw() # Khong can hien thi man hinh khi test

    app = CNCApp(root)

    # 1. Kiem tra nut Ngat Ket Noi da duoc tao
    assert hasattr(app, "btn_disconnect"), "Thieu nut btn_disconnect tren giao dien!"
    assert hasattr(app, "_disconnect_cnc"), "Thieu ham xu ly _disconnect_cnc!"
    print("  [OK] Nut Ngat Ket Noi (self.btn_disconnect) va ham _disconnect_cnc() da san sang.")

    # 2. Ban dau: nut ngat ket noi phai o trang thai disabled
    print(f"  [OK] Trang thai ban dau btn_disconnect: {app.btn_disconnect['state']}")
    assert app.btn_disconnect["state"] == "disabled", "Nut ngat ket noi ban dau phai disabled!"

    # 3. Gia lap ket noi thanh cong
    app.is_connected = True
    app.status_badge.config(text="🟢 Đã kết nối (192.168.1.145)", fg="#28a745")
    app.btn_ping.config(state="disabled")
    app.btn_disconnect.config(state="normal")
    app.btn_upload_cnc.config(state="normal")
    app.btn_download_pc.config(state="normal")
    app._refresh_cnc_files()

    cnc_items_count = len(app.cnc_tree.get_children())
    assert cnc_items_count > 0, "Danh sach file tren CNC phai co file khi ket noi!"
    print(f"  [OK] Khi ket noi: Hien thi {cnc_items_count} muc tren CNC, btn_disconnect='normal', btn_ping='disabled'.")

    # 4. Nguoi dung an nut Ngat Ket Noi -> Goi _disconnect_cnc()
    app._disconnect_cnc()

    assert not app.is_connected, "app.is_connected phai chuyen ve False sau khi ngat!"
    assert app.btn_disconnect["state"] == "disabled", "btn_disconnect phai disabled sau khi ngat ket noi!"
    assert app.btn_ping["state"] == "normal", "btn_ping (Ket noi) phai duoc bat lai de cho phep ket noi tiep!"
    assert app.btn_upload_cnc["state"] == "disabled", "btn_upload_cnc phai disabled khi da ngat!"
    assert app.btn_download_pc["state"] == "disabled", "btn_download_pc phai disabled khi da ngat!"
    assert len(app.cnc_tree.get_children()) == 0, "Bang danh sach CNC phai duoc xoa sach khi ngat ket noi!"
    assert "Đã ngắt kết nối" in app.status_badge["text"], f"Badge text chua dung: {app.status_badge['text']}"
    print(f"  [OK] Sau khi an Ngat Ket Noi: Trang thai chuyen thanh '🔴 Đã ngắt kết nối', bang CNC duoc xoa sach ve 0 muc, nut Ket Noi duoc mo lai.")

    root.destroy()
    print("=== TEST 3 HOAN TAT XUAT SAC! ===\n")


if __name__ == "__main__":
    test_download_real_files()
    test_upload_real_files()
    test_ui_disconnect_behavior()
    print(">>> TAT CA 3 BAI KIEM TRA DEU THANH CONG 100%! <<<")

