# Installation, SmartScreen & SHA-256 Verification Guide (EN / VI)

---

## English Guide

### 1. Choose Your Package
Download the latest release from **[GitHub Releases](https://github.com/minhtilab/voicenote/releases/latest)**:

| File | Type | Where Notes Are Stored | Best For |
| :--- | :--- | :--- | :--- |
| **`VoiceNote_Setup_win64.exe`** *(or `_v*_win64.exe`)* | Standard Windows Installer (Inno Setup) | `%LOCALAPPDATA%\VoiceNote\notes_data.json` | Everyday desktop use (includes Start Menu, Desktop shortcut, optional auto-start with Windows, and clean Uninstall) |
| **`VoiceNote_Portable_win64.zip`** *(or `_v*_win64.zip`)* | Zero-Install Portable Folder | `<VoiceNote_Folder>\data\notes_data.json` | USB drives, locked-down office PCs, or portable toolkits |

> **No Python Required:** Both packages are compiled to native 64-bit Windows code via **Nuitka** and run out-of-the-box on Windows 10 and Windows 11 (x64 & ARM64 emulation).

### 2. First-Time Launch & Windows SmartScreen ("Windows protected your PC")
Because **VoiceNote** is a free, open-source indie tool distributed without a `$400/year` commercial Extended Validation (EV) Code-Signing Certificate, Windows Defender SmartScreen may display an unrecognized-app prompt when you run a newly published `.exe` for the first time:

1. On the blue **"Windows protected your PC"** window, click **`More info`**.
2. Verify the application name (`VoiceNote_Setup_v..._win64.exe`) and click **`Run anyway`**.
3. Follow the installer wizard (no Administrator UAC password is required for default per-user installation).

### 3. Verify File Integrity (SHA-256 Checksum)
Every official release is built transparently on **GitHub Actions** directly from the public repository source code and published alongside `SHA256SUMS.txt`. To verify your downloaded installer in PowerShell:

```powershell
Get-FileHash .\VoiceNote_Setup_v2.2.0_win64.exe -Algorithm SHA256
```

Compare the output hash against `SHA256SUMS.txt` on the GitHub Release page.

### 4. Backing Up or Migrating Your Notes
- **Installed version:** Press `Win + R`, paste `%LOCALAPPDATA%\VoiceNote`, and press `Enter`. Copy `notes_data.json` (structured tabs & reminders) or `notes.txt` (plain-text mirror). Upgrading to a newer installer version automatically preserves this folder.
- **Portable version:** Your notes live inside the `data\` subfolder next to `VoiceNote.exe`.

---

## Hướng Dẫn Tiếng Việt

### 1. Chọn bản tải phù hợp
Tải bản mới nhất tại **[GitHub Releases](https://github.com/minhtilab/voicenote/releases/latest)**:

| Tên file | Loại bộ cài | Nơi lưu ghi chú cá nhân | Phù hợp cho |
| :--- | :--- | :--- | :--- |
| **`VoiceNote_Setup_win64.exe`** *(hoặc `_v*_win64.exe`)* | Bộ cài chuẩn Windows (Inno Setup) | `%LOCALAPPDATA%\VoiceNote\notes_data.json` | Dùng cố định hàng ngày (tự tạo icon Desktop/Start Menu, có tùy chọn khởi động cùng Windows, gỡ cài đặt sạch trong Settings) |
| **`VoiceNote_Portable_win64.zip`** *(hoặc `_v*_win64.zip`)* | Bản Portable giải nén chạy ngay | `<Thư_mục_VoiceNote>\data\notes_data.json` | Bỏ vào USB hoặc máy tính văn phòng không muốn cài đặt |

> **Không cần cài Python:** Cả 2 bản đều đã được biên dịch thẳng ra mã máy Windows 64-bit bằng **Nuitka**, tải về bấm chạy ngay trên mọi máy Windows 10 / Windows 11.

### 2. Lưu ý lần đầu cài trên máy lạ — Bảng xanh Windows SmartScreen
Vì **VoiceNote** là tiện ích mã nguồn mở phát hành miễn phí cho cộng đồng (không mua chứng chỉ ký số thương mại EV đắt đỏ hàng trăm USD/năm), lần đầu tải file `.exe` mới xuất xưởng về máy, Windows có thể hỏi xác nhận **"Windows protected your PC"**:

1. Bấm vào dòng chữ **`More info`** (Thông tin thêm) ngay trên bảng xanh.
2. Bấm nút **`Run anyway`** (Vẫn chạy) ở góc dưới để tiến hành cài đặt bình thường.
3. Bộ cài chạy ở quyền người dùng chuẩn (`Per-User`), **không đòi quyền Admin** và không can thiệp thư mục hệ thống của Windows.

### 3. Kiểm chứng file sạch bằng mã băm SHA-256
Toàn bộ file `.exe` trên mục Releases đều do máy chủ **GitHub Actions** của Microsoft tự động biên dịch trực tiếp từ mã nguồn công khai (không build thủ công từ máy cá nhân). Bạn có thể kiểm tra chữ ký `SHA-256` bằng PowerShell:

```powershell
Get-FileHash .\VoiceNote_Setup_v2.2.0_win64.exe -Algorithm SHA256
```

Đối chiếu chuỗi mã hiện ra trùng khớp 100% với file `SHA256SUMS.txt` đính kèm trên trang Release là tuyệt đối nguyên bản.
