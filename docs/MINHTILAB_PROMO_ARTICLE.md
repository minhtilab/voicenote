# Bản Thảo Bài Viết Giới Thiệu & Tải App trên `minhtilab.com/apps/voicenote`

> File này soạn sẵn nội dung chuẩn **SEO & GEO (Generative Engine Optimization — tối ưu cho cả Google lẫn ChatGPT/Perplexity trích dẫn)** bằng cả Tiếng Việt và Tiếng Anh để đăng thẳng lên trang sản phẩm `minhtilab.com/apps/voicenote`.

---

## Phiên Bản Tiếng Việt (`/vi/apps/voicenote`)

### Tiêu đề: VoiceNote — Tiện Ích Ghi Chú & Hẹn Lịch Giọng Nói Siêu Nhẹ Cho Windows (`~26 MB` RAM, Song Ngữ `VI | EN`)

**Tóm tắt 30 giây:** **VoiceNote** là tờ giấy nhớ điện tử (Sticky Notes) kiêm trợ lý nhắc việc bằng giọng nói dành cho Windows 10/11 do **MinhtiLab** phát triển. Khác với các ứng dụng ghi chú hiện đại ngốn `400–500 MB RAM`, VoiceNote viết trực tiếp trên nền **Win32 GDI + WinMM** và biên dịch mã máy bằng **Nuitka C++**, chỉ tiêu thụ **`~26 MB RAM`**, **`0.0% CPU/GPU` khi chạy nền**, nằm gọn dưới khay đồng hồ (**System Tray**) và hỗ trợ chuyển đổi song ngữ **`VI | EN`** chỉ với 1 cú click.

### Bảng Đo Đạc Hiệu Năng Thực Tế (Windows 10/11 x64)

| Thông số đo đạc | **VoiceNote (MinhtiLab)** | App Ghi chú Tauri / WebView2 | App Ghi chú Electron thông thường |
| :--- | :--- | :--- | :--- |
| **RAM khi chạy nền** | **`~26.4 MB`** | `~95 – 140 MB` | `~380 – 520 MB` |
| **CPU & GPU khi nghỉ** | **`0.0%`** | `0.1 – 0.5%` | `0.5 – 2.0%` |
| **Chiếm chỗ dưới thanh Taskbar** | **`0` (Chỉ nằm ở khay đồng hồ)** | `1 ô` | `1 ô` |
| **Thời gian bật lên** | **`~0.3 giây`** | `~0.8 giây` | `~2.5 giây` |

### 5 Điểm Khác Biệt Đáng Giá Cho Dân Văn Phòng & Dev

1. **Bấm `F2` nói là ra việc — Tự bắt lịch hẹn thông minh:** Không cần gõ phím. Bạn chỉ cần bấm nút Mic (`F2`) rồi đọc tự nhiên như *"Chiều mai 3 giờ gửi báo giá cho khách"* hoặc *"Tomorrow at 2:30 p.m. call London client"* — VoiceNote tự tách ngày giờ và đặt chuông báo đúng hẹn.
2. **Nút gạt song ngữ `[VI | EN]` 1 chạm (`Ctrl + L`):** Đổi tức thì toàn bộ giao diện, lịch tháng, menu khay hệ thống, 40 câu danh ngôn Đông – Tây và bộ nhận diện giọng nói giữa Tiếng Việt (`vi-VN`) và Tiếng Anh (`en-US`), giữ nguyên 100% nội dung ghi chú đang có.
3. **Không làm rác thanh Taskbar:** Bấm thu nhỏ hay tắt cửa sổ, tờ giấy nhớ lặn êm xuống khay hệ thống cạnh đồng hồ Windows; nhấp chuột trái vào khay là bật lên ngay.
4. **Cuộn gọn 1 dòng (`WindowShade`):** Nháy đúp thanh tiêu đề để thu gọn tờ ghi chú thành một dải mỏng `36px` ghim trên góc màn hình khi bạn cần mở Excel hoặc trình duyệt toàn màn hình.
5. **An toàn dữ liệu tuyệt đối:** Ghi chú lưu cục bộ ngay trên máy tính của bạn (`%LOCALAPPDATA%\VoiceNote\notes_data.json` kèm bản sao văn bản thuần `notes.txt`), nâng cấp phiên bản mới không bao giờ mất ghi chú cũ.

### Link Tải Miễn Phí (Windows 10 / 11 — 64-bit, Không Cần Cài Python)

- **Tải Bộ Cài Chuẩn Windows (`Setup.exe` — Khuyên dùng, tự động luôn là bản mới nhất):**
  `https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Setup_win64.exe`
- **Tải Bản Giải Nén Chạy Ngay (`Portable .zip` — Luôn là bản mới nhất):**
  `https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Portable_win64.zip`
- **Bản lưu trữ ghim cố định `v2.1.0` & Mã kiểm chứng `SHA-256`:**
  `https://github.com/minhtilab/voicenote/releases/tag/v2.1.0`

> **Lưu ý nhỏ khi cài lần đầu trên Windows (SmartScreen):**
> Vì VoiceNote là phần mềm mã nguồn mở phát hành hoàn toàn miễn phí (không gắn chứng chỉ chữ ký số thương mại đắt đỏ hàng năm của Microsoft), khi bạn tải file `.exe` mới tinh về mở lần đầu, Windows có thể hiện bảng màu xanh **"Windows protected your PC"**.
> Bạn chỉ cần bấm vào chữ **`More info`** → rồi bấm **`Run anyway`** là cài đặt bình thường trong 3 giây (không đòi quyền Admin). Toàn bộ bộ cài đều được máy chủ GitHub tự động biên dịch công khai từ mã nguồn mở để bất kỳ kỹ sư nào cũng có thể kiểm tra độ sạch `100%`.

---

## English Version (`/en/apps/voicenote`)

### Title: VoiceNote — Ultra-Lightweight Bilingual Voice Sticky Notes for Windows (`~26 MB` RAM)

**TL;DR:** **VoiceNote** is a native-compiled, open-source floating sticky-note and voice reminder utility for Windows 10/11 engineered by **MinhtiLab**. Compiled directly to native x64 code with **Nuitka C++** over Win32 GDI and WinMM audio APIs, it consumes **`~26 MB` of RAM** (**17× lighter than Electron sticky-note apps**), occupies **`0` horizontal Taskbar slots**, and features a 1-click **`VI | EN`** bilingual voice & UI switch.

### Free Download (Windows 10 / 11 x64 — Standalone, No Python Needed)

- **Windows Installer (`Setup.exe` — Recommended, evergreen latest link):**
  `https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Setup_win64.exe`
- **Portable Archive (`.zip` — Zero Install, evergreen latest link):**
  `https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Portable_win64.zip`
- **Source Code, Pinned `v2.1.0` Release & `SHA256SUMS.txt`:**
  `https://github.com/minhtilab/voicenote/releases/latest`

> **First-Time Install Note (Windows SmartScreen):**
> Because VoiceNote is an open-source indie project distributed free of charge without a `$400/yr` commercial EV code-signing certificate, Windows SmartScreen may show a **"Windows protected your PC"** prompt on newly released builds. Click **`More info`** → **`Run anyway`** to proceed. Every installer is reproducibly compiled by GitHub Actions runners directly from our public MIT source tree.
