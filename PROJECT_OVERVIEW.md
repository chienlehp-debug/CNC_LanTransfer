# CNC LAN Transfer v1.01 - Hệ Thống Quản Lý & Truyền Tệp CNC Qua Mạng LAN

Ứng dụng quản trị và truyền tệp G-code/thư mục hai chiều giữa Máy tính (PC) và Máy phay CNC gỗ công nghiệp thông qua mạng nội bộ LAN. Hỗ trợ các dòng máy chạy hệ điều khiển **LNC Controller**, **Syntec**, **Shanlong**.

---

## 1. Các Tính Năng Đã Hoàn Thiện

### 1.1 Quản Lý Đa Máy CNC
- **Lưu trữ danh sách máy**: Cho phép cấu hình nhiều máy CNC theo Tên đại diện (ví dụ: *Xưởng 1*, *Xưởng 2 - Máy Cắt Ván*, *Máy Khoan Ngang*), Địa chỉ IP và Cổng kết nối (mặc định 5555).
- **Thao tác nhanh**: Thêm mới, Lưu cập nhật, Xóa máy và chuyển đổi máy làm việc chỉ bằng 1 cú click trên combobox.
- **Tự động lưu**: File cấu hình `config/machines.json` được tự động cập nhật và duy trì qua các phiên làm việc.

### 1.2 Truyền Tệp & Thư Mục Hai Chiều
- **Ghi nhớ thư mục PC lần cuối (Dynamic PC Folder)**: Không cố định vị trí thư mục; tự động ghi nhớ và mở lại chính xác thư mục làm việc người dùng đã mở/chọn trong phiên làm việc trước.
- **Nạp CNC & Tải về PC**: Hỗ trợ truyền từng tệp lẻ, nhiều tệp chọn lọc hoặc nguyên cả cây thư mục lồng nhau.
- **Cảnh báo trùng tên**: Khi nạp hoặc tải thư mục/tệp đã tồn tại, hệ thống tự động bật hộp thoại cảnh báo cho phép người dùng lựa chọn:
  - *Ghi đè (Overwrite)*: Cập nhật tệp mới đè lên tệp cũ.
  - *Bỏ qua / Quay lại (Skip)*: Giữ nguyên tệp hiện có trên đích.
- **Thanh tiến trình & Nhật ký (Log)**: Hiển thị chi tiết từng tệp đang truyền, dung lượng và kết quả theo thời gian thực.

### 1.3 Xem Trước Đường Dao G-Code (2D Preview)
- **Review trực quan**: Tự động phân tích cú pháp G-code (`G00`, `G01`, `G02`, `G03`,...) khi người dùng nhấp chọn tệp `.nc` / `.cnc` / `.tap`.
- **Xoay 90 độ theo chiều dọc tấm ván**: Đường dao được xoay 90° để hiển thị trực quan theo chiều đặt ván công nghiệp chuẩn khổ 1220 x 2440 mm.
- **Thống kê kích thước**: Hiển thị kích thước thực tế phôi gia công ($X \times Y \times Z$ mm) ngay dưới khung đồ họa.
- **Tương tác**: Hỗ trợ nút Phóng to / Thu nhỏ / Vừa khung hình (Fit view) và Ẩn/Hiện bảng xem trước để tối ưu diện tích màn hình.

### 1.4 Động Cơ LNC Bridge & Xử Lý Xóa Siêu Tốc
- **Động cơ `LncBridge.exe` (C# .NET)**: Kết nối socket TCP chuyên dụng với LNC Controller.
- **Cơ chế Multi-stage Retry**: Thử lại kết nối 3 lần với thời gian chờ linh hoạt, tự động xử lý trạng thái bắt tay `talk == 4`, đảm bảo kết nối ổn định ngay cả khi mạng xưởng có độ trễ cao.
- **Xóa đệ quy nguyên cây thư mục**: Tối ưu xóa thư mục trên CNC trong một phiên làm việc duy nhất, dọn sạch toàn bộ tệp con và xóa dứt điểm thư mục cha mà không bị sót hay treo tiến trình.

### 1.5 Đóng Gói Độc Lập & Bộ Cài Đặt Chuẩn Windows v1.01 (Tối Ưu Tốc Độ & Dung Lượng)
- **Tối ưu tốc độ quét tệp PC**: Sử dụng `os.scandir` tránh duyệt đệ quy không cần thiết, nạp danh sách thư mục ngay tức thì (0 ms).
- **Tối ưu đồ họa G-Code Parser**: Biên dịch mẫu Regex nhận diện tọa độ trục đơn một lượt, nạp và vẽ mô phỏng đường dao chỉ mất 4 ms/tệp.
- **Kiểm tra kết nối đa cổng song song**: Kiểm tra 5 cổng mạng CNC đồng thời bằng `ThreadPoolExecutor`, giảm thời gian chờ khi máy CNC tắt/offline từ 6s xuống <0.7s.
- **Loại bỏ thư viện dư thừa**: Loại bỏ `numpy`, `pandas`, `matplotlib`, `customtkinter`, `watchdog` ra khỏi gói đóng gói, giảm dung lượng tệp chạy từ **30.3 MB xuống còn 19.1 MB** (giảm 37%), giúp giải nén và mở ứng dụng cực nhanh.
- **Trình Cài Đặt Chuẩn Inno Setup**: `CNC_LanTransfer_Setup_v1.01.exe` tự động tạo shortcut Desktop & Start Menu.
- **Bản Di Động Portable**: `CNC_LanTransfer_Portable_v1.01.zip` mang đi xưởng chạy ngay không cần cài đặt.
- **Dọn dẹp mã nguồn**: Toàn bộ script nghiên cứu thăm dò ban đầu được lưu gọn vào `tests/archive/`, giữ mã nguồn gốc sạch sẽ và ngăn nắp.

---

## 2. Cấu Trúc Thư Mục Dự Án

```
CNC_LanTransfer/
├── src/
│   ├── app.py                   # Điểm khởi chạy giao diện GUI chính (Tkinter)
│   ├── gui/
│   │   ├── main_window.py       # Cửa sổ chính & layout chia 2 cột PC/CNC
│   │   ├── gcode_viewer.py      # Module vẽ mô phỏng đường dao G-code 2D
│   │   └── dialogs.py           # Hộp thoại cảnh báo ghi đè, cấu hình máy
│   ├── core/
│   │   ├── connection_manager.py# Quản lý cấu hình & trạng thái kết nối IP
│   │   ├── transfer_engine.py   # Quản lý luồng tải/nạp tệp bất đồng bộ
│   │   └── controllers/
│   │       ├── base_controller.py
│   │       └── lnc_controller.py # Giao tiếp qua LncBridge CLI
│   └── utils/
│       └── gcode_parser.py      # Bộ phân tích tọa độ G-code NC
├── lnc_engine/
│   ├── LncBridge.exe            # Binary cầu nối TCP cho LNC Controller
│   ├── LncBridge.cs             # Mã nguồn C# (hỗ trợ đệ quy xóa & multi-retry)
│   └── build_bridge.bat         # Script biên dịch LncBridge qua .NET CSC
├── config/
│   ├── settings.json            # Cài đặt giao diện & thư mục mặc định
│   └── machines.json            # Danh sách máy CNC đã lưu
├── dist/
│   └── CNC_LanTransfer.exe      # File chạy ứng dụng hoàn chỉnh
├── build_exe.py                 # Kịch bản đóng gói PyInstaller tự động
├── Chay_Phan_Mem.bat            # Script chạy nhanh ứng dụng từ mã nguồn
└── README.md
```

---

## 3. Hướng Dẫn Sử Dụng Nhanh

1. **Khởi chạy ứng dụng**:
   - Chạy file `dist/CNC_LanTransfer.exe` (hoặc giải nén `CNC_LanTransfer_Portable.zip`).
   - Hoặc nhấp đúp `Chay_Phan_Mem.bat` nếu chạy từ môi trường phát triển.
2. **Kết nối máy CNC**:
   - Chọn máy từ danh sách hoặc nhập Tên máy + IP (ví dụ: `192.168.1.145`) và bấm **Lưu Máy**.
   - Bấm **Kết Nối Máy CNC**. Khi đèn trạng thái chuyển sang màu xanh lá (*Đã kết nối*), danh sách tệp trên CNC sẽ được nạp.
3. **Thao tác tệp**:
   - Chọn tệp `.nc` để xem trước đường cắt trên bảng đồ họa bên phải.
   - Chọn tệp/thư mục ở cột PC và bấm **Nạp CNC** để gửi sang máy.
   - Chọn tệp/thư mục ở cột CNC và bấm **Tải về** để sao chép về máy tính.
   - Chọn tệp/thư mục trên CNC và bấm **Xóa** để dọn dẹp bộ nhớ CNC an toàn.

