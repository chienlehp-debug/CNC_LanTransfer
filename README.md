# 🚀 Dự Án: CNC LAN Transfer (Bộ Truyền Tệp & Thư Mục Sang Máy CNC Qua Mạng LAN)

## 📌 1. Giới Thiệu Dự Án
**CNC LAN Transfer** là giải pháp phần mềm độc lập và mã nguồn mở, giúp các xưởng mộc và gia công nội thất truyền tải **cả Tệp tin (.nc, .tap, .gcode, .dxf) và Toàn bộ Thư mục dự án** trực tiếp từ máy tính thiết kế sang máy cắt CNC thông qua mạng nội bộ (mạng LAN / Wifi xưởng).

---

## 🎯 2. Các Tính Năng Đã Hoàn Thiện

### 🌐 1. Kết Nối Trực Tiếp & Chuyên Biệt Theo IP Máy CNC (192.168.1.145)
- **Tập trung vào đúng máy CNC cần liên kết**: Không quét lan man hay hiển thị các máy tính văn phòng khác gây rối mắt.
- **Tích hợp sẵn cấu hình máy**: Đã thiết lập sẵn địa chỉ IP mặc định `192.168.1.145`.
- **Hỗ trợ Hệ điều khiển LNC Technology**: Tự động nhận diện và kết nối các cổng điều khiển công nghiệp (Port 5555, Port 502, Port 2100).
- **Hỗ trợ cả chuẩn FTP & SMB**: Linh hoạt chuyển đổi nếu xưởng sử dụng máy Syntec, Nanxing, Weihong...
- **Đèn báo trạng thái kết nối tức thì**: Đèn xanh `🟢 Đã kết nối` hiển thị ngay khi máy CNC đang bật và kết nối dây mạng LAN thông suốt.

### 📂 2. Giao Diện Kép Song Song (Dual-Panel UI) Giống Trực Quan Theo Yêu Cầu
- **Bảng Trái - Máy tính (PC)**:
  - Hiển thị danh sách tệp & thư mục trong thư mục làm việc (`C:\Users\Admin\Desktop\LanCNC\` hoặc thư mục tùy chọn).
  - Cột: `Tên file / Thư mục`, `Ngày sửa`, `Dung lượng`.
  - Nút: `📂 Chọn Thư Mục`, `🔄 Làm mới`, `☑ Chọn tất cả`, `✖ Xóa file PC`.
- **Cột Giữa - Nút Điều Hướng Trực Quan**:
  - **`→ Nạp CNC`**: Bắn các tệp hoặc toàn bộ thư mục được chọn từ máy tính sang máy CNC.
  - **`← Tải về`**: Tải các tệp được chọn trên máy CNC về lại máy tính.
- **Bảng Phải - Máy CNC (192.168.1.145)**:
  - Hiển thị danh sách tệp & thư mục đang lưu trực tiếp trong bộ nhớ máy CNC.
  - Lựa chọn thư mục CNC: `/`, `/User`, `/ncfiles`, `/nc`, `/00000000`.
  - Nút: `🔄 Làm mới CNC`, `☑ Chọn tất cả`, `✖ Xóa file trên CNC` (giúp giải phóng bộ nhớ máy CNC khi đầy).

---

## 🏗️ 3. Cấu Trúc Thư Mục Dự Án
```text
CNC_LanTransfer/
├── config/                 # Chứa cấu hình máy CNC (IP, Port, tài khoản, đường dẫn)
│   └── cnc_machines.json   # Cấu hình lưu sẵn máy 192.168.1.145
├── src/                    # Mã nguồn chính của phần mềm
│   ├── core/               # Xử lý kết nối mạng
│   │   ├── config_manager.py
│   │   ├── lnc_client.py       <-- Module chuyên dụng máy CNC LNC (192.168.1.145)
│   │   ├── ftp_client.py       <-- Module chuẩn FTP
│   │   ├── smb_client.py       <-- Module chia sẻ thư mục Windows SMB
│   │   ├── transfer_engine.py  <-- Điều phối truyền file và thư mục ngầm
│   │   └── watcher.py
│   ├── gui/                # Giao diện người dùng đồ họa (Tkinter UI)
│   │   └── app.py
│   └── main.py             # Điểm khởi chạy chương trình
├── logs/                   # Nhật ký truyền file (thời gian, trạng thái, lỗi)
├── tests/                  # Script kiểm thử tự động
├── Chay_Phan_Mem.bat       # Tệp nhấp đúp 1-click để mở phần mềm
└── README.md
```

---

## 🖥️ 4. Cách Sử Dụng Nhanh
1. Nhấp đúp vào [`Chay_Phan_Mem.bat`](Chay_Phan_Mem.bat) (hoặc icon `CNC_LAN_Transfer.bat` ngoài Desktop).
2. Phần mềm mở lên và **tự động kết nối trực tiếp với Máy CNC (192.168.1.145)** -> Đèn báo xanh `🟢 Đã kết nối (192.168.1.145)`.
3. Bảng bên trái hiển thị danh sách file trên máy tính (`C:\Users\Admin\Desktop\LanCNC\`), bảng bên phải hiển thị danh sách file trên máy CNC.
4. Tích chọn file/thư mục cần chuyển ở bảng bên trái rồi bấm nút **"→ Nạp CNC"** ở giữa.
5. Để tải file từ máy CNC về máy tính: Tích chọn file ở bảng bên phải rồi bấm nút **"← Tải về"**.
