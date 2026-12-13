# VoiceNote — Ultra-Lightweight Windows Voice Sticky Notes (`~26 MB` RAM)

**VoiceNote** is a native-feeling, ultra-lightweight desktop sticky-note & daily task utility for Windows 10/11 built by **[MinhtiLab](https://minhtilab.com)**. It combines instant Vietnamese/English voice dictation, System-Tray-only residency (`0` Taskbar clutter), and custom Win32 premultiplied-alpha anti-aliased rounded corners — consuming **17× less RAM** than Electron-based note apps.

---

## Resource Benchmark (Measured on Windows 10 x64)

| Metric | **VoiceNote (Python + Win32 GDI)** | Tauri / WebView2 Note App | Electron Sticky Notes |
| :--- | :--- | :--- | :--- |
| **Idle RAM (Working Set)** | **`~26.4 MB`** | `~95 – 140 MB` | `~380 – 520 MB` |
| **Idle CPU / GPU** | **`0.0%`** | `0.1 – 0.5%` | `0.5 – 2.0%` |
| **Taskbar Icons** | **`0` (System Tray only)** | `1` | `1` |
| **Cold Start** | **`~0.3 s`** | `~0.8 s` | `~2.5 s` |

---

## Key Engineering Features

- **Zero-Taskbar System Tray Architecture:** Lives quietly in the Windows System Tray (`—` or `✕` minimizes to Tray; right-click Tray icon to quit completely via `Ctrl+Q`). Even modal calendar dialogs (`WindowsCalendarDialog`) maintain `0` horizontal Taskbar entries.
- **Crisp `14px` Anti-Aliased Win32 Rounded Corners (No Shadow Artifacts):** Uses `SetWindowRgn` paired with a click-through (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE`) owned Win32 companion rim rendered via `UpdateLayeredWindow` (`ULW_ALPHA`, 8-bit premultiplied BGRA supersampled alpha).
- **1-Click `VI | EN` Bilingual Switch (`Ctrl+L` or Tray Menu):** Instant live switching between **English (`en-US`)** and **Vietnamese (`vi-VN`)** across the entire UI, toolbar, calendar dialog, system-tray menu, 40 classical Eastern & Stoic wisdom quotes, and Google Speech Recognition engine — while preserving 100% of existing notes.
- **Instant Voice-to-Task & Smart Spoken Reminders:** One-click microphone capture (`F2`) for rapid English & Vietnamese dictation, with automatic natural-language date/time reminder extraction (e.g., *"tomorrow at 2:30 p.m. call London client"* or *"ngày mai 8 rưỡi gửi báo giá"*).
- **macOS-Inspired Productivity Ergonomics:**
  - **Multi-Tab Sections (`+`):** Organize separate checklists inside a single compact floating note.
  - **`WindowShade` Roll-Up (`▴` / `▾` or double-click header):** Collapse the note into a `36px` floating header strip while preserving full height in persistent storage.
  - **Live Progress Tracking:** `2px` emerald progress bar + `X/Y ✓` completion counter.
  - **Dynamic Sage Quote Card:** Auto-wrapping parchment quote banner (`Tcl/Tk` synchronous display-line `ypixels` measurement across 1–5+ lines and live window resizes).

---

## Quick Start (Windows 10 / 11)

```powershell
# 1. Clone repository
git clone https://github.com/minhtilab/voicenote.git
cd voicenote

# 2. Install the single pure-Python speech client (audio & tray use native Win32 winmm.dll / shell32.dll — zero PyAudio/Pillow bloat)
pip install SpeechRecognition

# 3. Launch (windowless background mode)
pythonw voicenote.py
```

### Run Automated Regression Suite (17 Win32 + Bilingual UI Geometry Tests)

```powershell
python -m unittest test_voicenote.py -v
```

---

## Giới Thiệu Tiếng Việt

**VoiceNote** là tiện ích ghi chú & nhắc việc giọng nói tiếng Việt siêu nhẹ dành cho dân văn phòng trên Windows 10/11, phát triển bởi **[MinhtiLab](https://minhtilab.com)**:

- **Siêu nhẹ & Mượt:** Chỉ ăn `~26.4 MB RAM` và `0.0% CPU/GPU` khi chạy nền (nhẹ hơn 15–20 lần các ứng dụng viết bằng Electron).
- **Gọn gàng tuyệt đối:** Chỉ nằm ở khay hệ thống góc đồng hồ (**System Tray**), không chiếm bất kỳ ô nào dưới thanh Taskbar ngang.
- **Nút gạt song ngữ `VI | EN` 1 chạm (`Ctrl+L`):** Chuyển đổi tức thì toàn bộ giao diện, lịch hẹn, khay hệ thống, 40 câu danh ngôn Thánh Nhân và bộ nhận diện giọng nói giữa **Tiếng Việt (`vi-VN`)** và **Tiếng Anh (`en-US`)**.
- **Nhập liệu giọng nói & Hẹn lịch tự nhiên:** Bấm mic (`F2`) đọc nhanh đầu việc hoặc câu hẹn giờ bằng tiếng Việt lẫn tiếng Anh, tự động gắn thẻ chuông báo thông minh.
- **Thu gọn 1 dòng (`WindowShade`):** Nháy đúp thanh tiêu đề để cuộn gọn tờ ghi chú thành thanh mỏng `36px` trên màn hình khi cần không gian làm việc.

---

## License

Released under the [MIT License](./LICENSE) © 2026 [MinhtiLab](https://minhtilab.com) (`minhtilab@gmail.com`).
