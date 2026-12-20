# VoiceNote — Ultra-Lightweight Windows Voice Sticky Notes (`~26 MB` RAM)

[![Windows CI](https://github.com/minhtilab/voicenote/actions/workflows/ci.yml/badge.svg)](https://github.com/minhtilab/voicenote/actions/workflows/ci.yml)
[![Release Build](https://github.com/minhtilab/voicenote/actions/workflows/release.yml/badge.svg)](https://github.com/minhtilab/voicenote/actions/workflows/release.yml)
[![Latest Release](https://img.shields.io/github/v/release/minhtilab/voicenote?label=Download&color=1B873F)](https://github.com/minhtilab/voicenote/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011%20(x64)-0078D4)](https://github.com/minhtilab/voicenote/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

**VoiceNote** is a native-feeling, ultra-lightweight desktop sticky-note & voice reminder utility for Windows 10/11 built by **[MinhtiLab](https://minhtilab.com)**. It combines instant **English & Vietnamese** voice dictation, System-Tray-only residency (`0` Taskbar clutter), and custom Win32 premultiplied-alpha anti-aliased rounded corners — consuming **17× less RAM** than Electron-based note apps.

---

## Download for Windows 10 / 11 (No Python Required)

Pre-built standalone binaries are compiled natively via **Nuitka C++** and packaged with **Inno Setup 6** automatically on GitHub Actions:

| Edition | Direct Download | Notes Storage Location | Description |
| :--- | :--- | :--- | :--- |
| **Windows Installer (Recommended)** | **[`VoiceNote_Setup_win64.exe`](https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Setup_win64.exe)** | `%LOCALAPPDATA%\VoiceNote\` | Standard per-user setup (no Admin UAC prompt), Desktop & Start Menu shortcuts, optional auto-start with Windows, clean Uninstall, safe note preservation across upgrades. |
| **Portable ZIP (Zero-Install)** | **[`VoiceNote_Portable_win64.zip`](https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Portable_win64.zip)** | `./data/` (inside app folder) | Extract anywhere or carry on a USB drive; leaves zero registry entries. |

> [!NOTE]
> **First-Time Install & Windows SmartScreen (`"Windows protected your PC"`):**
> Because VoiceNote is a free, open-source indie tool distributed without a `$400/year` commercial EV Code-Signing Certificate, Windows Defender SmartScreen may show a blue **"Windows protected your PC"** dialog when running a brand-new `.exe` for the first time.
> Click **`More info`** → **`Run anyway`** to install normally. Every release binary is built transparently by GitHub's official runners from this repository and signed with a public `SHA-256` checksum (`SHA256SUMS.txt`). See **[docs/INSTALL_AND_VERIFY.md](./docs/INSTALL_AND_VERIFY.md)** for full verification instructions.

---

## Resource Benchmark (Measured on Windows 10/11 x64)

| Metric | **VoiceNote (Win32 GDI + Nuitka)** | Tauri / WebView2 Note App | Electron Sticky Notes |
| :--- | :--- | :--- | :--- |
| **Idle RAM (Private Usage)** | **`~25 – 28 MB`** | `~95 – 140 MB` | `~380 – 520 MB` |
| **Idle CPU / GPU** | **`0.0%`** | `0.1 – 0.5%` | `0.5 – 2.0%` |
| **Taskbar Icons** | **`0` (System Tray only)** | `1` | `1` |
| **Cold Start** | **`~0.3 s`** | `~0.8 s` | `~2.5 s` |

---

## Key Engineering Features

- **Zero-Taskbar System Tray & 1-Click Auto-Start:** Lives quietly in the Windows System Tray (`—` or `✕` minimizes to Tray; right-click Tray icon or header bar to toggle **Start with Windows / Khởi động cùng Windows**; press `Ctrl+Q` to quit completely). Even modal calendar dialogs (`WindowsCalendarDialog`) leak `0` horizontal Taskbar entries.
- **Crisp `14px` Anti-Aliased Win32 Rounded Corners (No Shadow Artifacts):** Uses `SetWindowRgn` paired with a click-through (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE`) owned Win32 companion rim rendered via `UpdateLayeredWindow` (`ULW_ALPHA`, 8-bit premultiplied BGRA supersampled alpha).
- **1-Click `VI | EN` Bilingual Switch (`Ctrl+L` or Tray Menu):** Instant live switching between **English (`en-US`)** and **Vietnamese (`vi-VN`)** across the entire UI, toolbar, calendar dialog, system-tray menu, 40 classical Eastern & Stoic wisdom quotes, and Google Speech Recognition engine — while preserving 100% of existing notes.
- **Instant Voice-to-Task & Smart Spoken Reminders:** One-click microphone capture (`F2`) using native `winmm.dll` (`0` PyAudio bloat), with automatic natural-language date/time reminder extraction (e.g., *"tomorrow at 2:30 p.m. call London client"* or *"chiều mai 3 giờ gửi báo giá"*).
- **macOS-Inspired Productivity Ergonomics:**
  - **Multi-Tab Sections (`+`):** Organize separate checklists inside a single compact floating note.
  - **`WindowShade` Roll-Up (`▴` / `▾` or double-click header):** Collapse the note into a `36px` floating header strip while preserving full height in persistent storage.
  - **Live Progress Tracking:** `2px` emerald progress bar + `X/Y ✓` completion counter.
  - **Dynamic Sage Quote Card:** Auto-wrapping parchment quote banner (`Tcl/Tk` synchronous display-line `ypixels` measurement across 1–5+ lines and live window resizes).

---

## Run or Build from Source (Developers)

```powershell
# 1. Clone repository
git clone https://github.com/minhtilab/voicenote.git
cd voicenote

# 2. Install the single pure-Python speech client
pip install -r requirements.txt

# 3. Launch in windowless background mode
pythonw voicenote.py
```

### Automated Test Suite & Standalone Packaging

```powershell
# Run 23 automated Win32 GDI, Bilingual UI, Auto-Start, Spoken-Reminder & Path-Isolation tests
python -m unittest test_voicenote.py -v

# Run built-in runtime & FLAC encoder self-test gate
python voicenote.py --self-test

# Compile native C++ VoiceNote.exe (Nuitka) + Portable ZIP + Inno Setup Installer locally
pip install "nuitka>=2.6" ordered-set zstandard
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1 -Version 2.2.0
```

---

## Giới Thiệu & Hướng Dẫn Tải Nhanh (Tiếng Việt)

**VoiceNote** là tiện ích tờ giấy nhớ (Sticky Notes) & nhắc việc bằng giọng nói siêu nhẹ cho Windows 10/11 do **[MinhtiLab](https://minhtilab.com)** phát triển:

- **Tải cài dùng ngay (Không cần cài Python):** Tải trực tiếp **[`VoiceNote_Setup_win64.exe`](https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Setup_win64.exe)** (bộ cài chuẩn Windows, tự trỏ bản mới nhất) hoặc **[`VoiceNote_Portable_win64.zip`](https://github.com/minhtilab/voicenote/releases/latest/download/VoiceNote_Portable_win64.zip)** (giải nén chạy ngay) tại mục **[GitHub Releases](https://github.com/minhtilab/voicenote/releases/latest)**.
- **Lưu ý bảng xanh SmartScreen lần đầu cài trên máy lạ:** Khi mở file `.exe` mới tải từ mạng về lần đầu, nếu Windows hỏi **"Windows protected your PC"**, bạn chỉ cần bấm **`More info` → `Run anyway`** là cài đặt bình thường (do phần mềm mã nguồn mở phát hành miễn phí chưa gắn chữ ký số thương mại đắt tiền). Xem chi tiết cách kiểm chứng mã `SHA-256` tại **[docs/INSTALL_AND_VERIFY.md](./docs/INSTALL_AND_VERIFY.md)**.
- **Siêu nhẹ & Gọn tuyệt đối:** Chỉ ăn `~26 MB RAM`, `0.0% CPU/GPU` khi nghỉ, chỉ nằm dưới khay đồng hồ (**System Tray**), hỗ trợ gạt song ngữ **`VI | EN` (`Ctrl+L`)** và đọc giọng nói hẹn giờ tự nhiên bằng cả tiếng Việt lẫn tiếng Anh.

---

## Repository Structure

- [`voicenote.py`](./voicenote.py) — Single-file Win32 GDI + WinMM + System Tray + Bilingual Speech core.
- [`quotes.json`](./quotes.json) — 40 curated Eastern & Stoic wisdom quotes (`vi` + `en`).
- [`test_voicenote.py`](./test_voicenote.py) — 23 automated unit, Win32 GDI pixel-fit & disk/registry-oracle regression tests.
- [`installer/voicenote.iss`](./installer/voicenote.iss) — Inno Setup 6 per-user Windows installer configuration.
- [`scripts/build_release.ps1`](./scripts/build_release.ps1) — Reproducible Nuitka + Inno Setup + E2E silent-install verification pipeline.
- [`.github/workflows/`](./.github/workflows/) — Automated Windows CI (`ci.yml`) & Release publishing (`release.yml`).
- [`CHANGELOG.md`](./CHANGELOG.md) — Release history.

---

## License

Released under the [MIT License](./LICENSE) © 2026 [MinhtiLab](https://minhtilab.com) (`minhtilab@gmail.com`).
