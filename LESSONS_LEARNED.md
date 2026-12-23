# BÀI HỌC KINH NGHIỆM & CHỐT CHẶN KỸ THUẬT — DỰ ÁN `CNC_LANTRANSFER`

> **Phạm vi:** Kho lưu trữ chuyên biệt toàn bộ bài học thực chiến về giao thức truyền tệp LNC (`scif_dll.dll` / `LncBridge.exe`) và quy trình đóng gói đồng bộ ứng dụng `CNC_LanTransfer`.  
> **Quy tắc cập nhật:** Khi có quy tắc mới trùng lặp hoặc đối lập với quy tắc cũ, bắt buộc xóa/cập nhật tại chỗ quy tắc cũ (cấm ghi nối đuôi mâu thuẫn).

---

## 📑 MỤC LỤC TRA CỨU NHANH
- **[LL-LNC-01]** `[CẤP A — CODE-LOCKED]` Giới hạn cứng `31 byte` ASCII của `scif_dll.dll` (Cảnh báo trước khi nạp + Hộp thoại sửa tên / tự rút gọn qua LNC `5555`)
- **[LL-LNC-02]** `[CẤP A — CODE-LOCKED]` Lỗi `CreateFileA` (`s2=11`) với đường dẫn PC có dấu tiếng Việt / đường dẫn dài
- **[LL-LNC-03]** `[CẤP A — CODE-LOCKED]` Chống báo `"Hoàn thành nạp"` giả & Kiểm định mã `s2 == 2` của `EnsureRemoteDir`
- **[LL-LNC-04]** `[CẤP C — CHECKLIST]` Quy trình Debug Driver phần cứng LNC & Bắt buộc đóng gói đồng bộ `.exe` sau khi sửa code

---

## `LL-LNC-01` `[CẤP A — CODE-LOCKED]` Giới hạn cứng `31 byte` ASCII của `scif_dll.dll`
- **Lỗi đã gặp:** Các tệp `.nc` có tên dài `≥ 32` ký tự (VD: `001_MDF_VERNEER_OC_CHO_17.5MM_A.nc` = `34` ký tự) bị bộ điều khiển LNC từ chối ngầm với mã lỗi `s1=1, s2=15`; thư mục gốc dài hơn `21` ký tự (VD: `BEP+TU RUOU_A.TRUONG - test` = `27` ký tự) bị từ chối với mã `s1=30, s2=15`.
- **Nguyên nhân gốc rễ:** Vùng nhớ đệm trong `scif_dll.dll` (offset `0x8e99..0x8eb9` = `32 bytes` tính cả ký tự kết thúc `null`) giới hạn cứng **`31 ký tự ASCII`**:
  - `scif_FtpUploadFile2`: `remoteFileName` tối đa **`31` byte ASCII**.
  - `scif_FtpMakeDir`: `dirPath` (bao gồm tiền tố `ncfiles_0/` dài `10` ký tự) tối đa **`31` byte ASCII** $\Rightarrow$ tên thư mục gốc tại `ncfiles_0/` tối đa **`21` ký tự** (`10 + 21 = 31`).
- **Chốt chặn bắt buộc (đồng bộ `v1.06`):**
  1. **Mặc định an toàn:** Khi gọi `LncBridge.exe upload_folder` không kèm cờ, `LncBridge.cs` vẫn kiểm tra nghiêm ngặt non-ASCII hoặc `> 31` byte và trả mã `PATH_TOO_LONG` (không âm thầm đổi tên thư mục).
  2. **Luồng GUI `v1.06` (Phương án B — dùng ngay LNC cổng `5555`):** Trước khi nạp, `LNCClient.inspect_lnc_upload_names()` quét toàn bộ thư mục gốc, thư mục con và tệp. Nếu có mục vượt `31` byte ASCII hoặc chứa dấu tiếng Việt, mở hộp thoại cảnh báo cho phép **chỉnh sửa trực tiếp tên đích trên CNC** (không đổi tên tệp gốc trên PC), nhấn **`Rút gọn & Chuyển`** (gửi kèm `--auto-shorten` + `--name-map=<tmp.tsv>` thẳng qua LNC `5555`, không kẹt ở FTP `2100/21`) hoặc **`Tạm dừng / Hủy`**.
  3. **Ghi chú máy Rio 2 (`192.168.1.145`):** Cổng `21` đóng (`WinError 10061`), cổng `2100` mở (`vsFTPd 2.0.6`) nhưng từ chối `1111/1111` (`530 Login incorrect.`), cổng `5555` (LNC) hoạt động ổn định. Khi đổi `Hệ ĐK` trên thanh công cụ, `_on_proto_change()` bắt buộc ngắt phiên cũ để tránh báo `"● Đã kết nối"` giả.

---

## `LL-LNC-02` `[CẤP A — CODE-LOCKED]` Lỗi `CreateFileA` (`s1=1, s2=11`) khi đường dẫn PC chứa tiếng Việt có dấu
- **Lỗi đã gặp:** Truyền tệp nằm trong thư mục khách hàng có dấu tiếng Việt trên máy tính Windows thất bại ngay từ bước đọc tệp nguồn (`s1=1, s2=11`).
- **Nguyên nhân gốc rễ:** `scif_dll.dll` gọi API Win32 ANSI cũ (`CreateFileA`, `CP_ACP=1252`), không đọc được đường dẫn Unicode tiếng Việt hoặc đường dẫn dài `> 240` ký tự.
- **Chốt chặn bắt buộc:** `LncBridge.cs` tự động phát hiện đường dẫn chứa ký tự non-ASCII hoặc `> 240` ký tự, sao chép sang tệp đệm thuần ASCII trong `%TEMP%` để truyền, và luôn dọn sạch tệp tạm trong khối `finally`.

---

## `LL-LNC-03` `[CẤP A — CODE-LOCKED]` Chống báo `"✔ Hoàn thành nạp"` giả & Bắt buộc kiểm tra `s2 == 2`
- **Lỗi đã gặp:** Giao diện báo `"✔ Hoàn thành nạp"` dù thực tế `0/37` tệp được nạp sang máy CNC.
- **Nguyên nhân gốc rễ:** `EnsureRemoteDir` bỏ qua kiểm tra mã hoàn tất `s2 == 2` sau `scif_FtpMakeDir`, còn `LncBridge.cs` / `lnc_client.py` vẫn trả `success=True` khi `uploaded == 0` hoặc `failed > 0`.
- **Chốt chặn bắt buộc:**
  1. `EnsureRemoteDir` bắt buộc xác nhận `s2 == 2`; nếu tạo thư mục đích trên CNC thất bại phải dừng ngay và trả thông báo lỗi rõ ràng (ở nhánh FTP, `ftp_client.py` cũng phải `raise RuntimeError` khi `ftp.mkd()` lỗi, cấm chỉ `print` rồi bỏ qua).
  2. Chỉ trả `success=True` khi và chỉ khi **`failed == 0` VÀ `uploaded == total` (`uploaded > 0`)**.

---

## `LL-LNC-04` `[CẤP C — CHECKLIST]` Quy trình Debug Driver LNC & Đóng gói đồng bộ `.exe` sau mỗi lần sửa
- **Lỗi đã gặp:** Chỉ sửa file nguồn `.py` / `.cs` mà không biên dịch lại `LncBridge.exe` và `CNC_LanTransfer.exe`, khiến người dùng mở bản `.exe` đã cài ngoài Desktop / `AppData\Local\Programs\CNC LAN Transfer` vẫn gặp nguyên lỗi cũ.
- **Checklist bắt buộc trước khi bàn giao:**
  1. Khi điều tra lỗi phần cứng/driver LNC: luôn đọc log thực tế (`_MEI*/logs` hoặc `logs/`) và chạy kiểm chứng CLI trực tiếp qua `LncBridge.exe` để xác minh ràng buộc protocol thật.
  2. Sau bất kỳ thay đổi nào trong `lnc_engine/LncBridge.cs` hoặc `src/`:
     - Biên dịch lại `LncBridge.exe` (`/target:winexe /platform:x86`).
     - Chạy `python -m unittest` / `tests/test_components.py` đạt 100% PASS.
     - **BẮT BUỘC chạy `python build_exe.py`** để đồng bộ bản `.exe` trong `dist/`, Desktop, bộ cài `D:\Chien_Rio\AI_Antygravity\Setup\App\CNC_LanTransfer\` (Setup + Portable ZIP, tự dọn bản cũ), và `H:\My Drive\AI_Antigravity\Setup\App\CNC_LanTransfer\` nếu ổ Google Drive đang kết nối.
