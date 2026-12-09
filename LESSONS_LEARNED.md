# BÀI HỌC KINH NGHIỆM DỰ ÁN CNC LAN TRANSFER

### [2026-11-29] Ràng buộc cứng của LNC `scif_dll.dll` & Quy trình Build kiểm chứng
1. **Giới hạn 31 bytes của `scif_dll.dll` (offset `0x8e99..0x8eb9` = 32 bytes):**
   - `scif_FtpUploadFile2`: `remoteFileName` tối đa **31 byte ASCII**. Các tệp dài $\ge 32$ ký tự (như `001_MDF_VERNEER_OC_CHO_17.5MM_A.nc` = 34 ký tự, `003..010` = 32 ký tự) bị LNC từ chối với lỗi `s1=1, s2=15`.
   - `scif_FtpMakeDir`: `dirPath` (gồm cả `ncfiles_0/`) tối đa **31 byte ASCII**, tức tên thư mục gốc tại `ncfiles_0/` tối đa **21 ký tự** (`10 + 21 = 31`). Tên dài hơn (như `BEP+TU RUOU_A.TRUONG - test` = 27 ký tự) bị lỗi `s1=30, s2=15`.
   - **Giải pháp chuẩn:** Tự động chuyển tiếng Việt không dấu + rút gọn thông minh giữ đầu/đuôi và giữ nguyên đuôi `.nc` (`<= 31` ký tự cho tệp, `<= 21` ký tự cho thư mục gốc), có kiểm tra chống trùng tên.
2. **Đường dẫn PC tiếng Việt / quá dài (`s1=1, s2=11`):**
   - `scif_dll.dll` dùng Win32 ANSI (`CreateFileA`, `CP_ACP=1252`), nên đường dẫn PC có dấu tiếng Việt bị lỗi mở tệp.
   - **Giải pháp chuẩn:** `LncBridge.cs` tự copy tạm sang đường dẫn ASCII trong `%TEMP%` khi phát hiện ký tự non-ASCII hoặc đường dẫn > 240 ký tự, rồi xóa ngay trong `finally`.
3. **Báo cáo trạng thái trung thực & Kiểm tra `EnsureRemoteDir`:**
   - `EnsureRemoteDir` phải kiểm tra `s2 == 2`; nếu tạo thư mục thất bại phải dừng ngay và báo lỗi.
   - `LncBridge.cs` và `lnc_client.py` chỉ được trả về `success=True` khi `failed == 0` và `uploaded == total`.
4. **Checklist đóng gói sau mỗi lần sửa:**
   - Biên dịch `LncBridge.exe` (`/target:winexe /platform:x86`) -> Chạy `tests/test_components.py` + test thực tế -> Chạy `python build_exe.py` để cập nhật đồng bộ `dist/`, Desktop, Setup, Portable ZIP và thư mục đã cài đặt.
