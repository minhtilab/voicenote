# Changelog

All notable changes to **VoiceNote** are documented in this file.
This project adheres to [Semantic Versioning](https://semver.org/).

---

## [2.2.0] — 2026-12-20

### Added
- **In-App "Start with Windows" (`Khởi động cùng Windows`) Toggle:**
  - Live toggle with native checkmark (`MF_CHECKED`) in both the Win32 System Tray right-click menu and the Sticky Note header right-click context menu (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\VoiceNote`).
  - Automatic `pythonw.exe` windowless command resolution when running from `.py` source and direct `"VoiceNote.exe"` resolution when compiled via Nuitka, plus stale-path detection when moving Portable folders.
  - CLI flags `--enable-autostart`, `--disable-autostart`, `--autostart-status`, and `--minimized` (tray-resident quiet boot).
  - Clean registry value removal during Inno Setup uninstallation even when auto-start was enabled post-install from inside the app.

---

## [2.1.0] — 2026-12-13

### Added
- **Native Windows Installer & Portable Packaging (`Nuitka` + `Inno Setup 6`):**
  - Automated GitHub Actions release pipeline compiling `voicenote.py` to native C++ x64 `VoiceNote.exe` (`--standalone --enable-plugin=tk-inter --windows-console-mode=disable`) and packaging both `VoiceNote_Setup_v2.1.0_win64.exe` and `VoiceNote_Portable_v2.1.0_win64.zip` with `SHA256SUMS.txt`.
  - Per-user non-admin installation (`PrivilegesRequired=lowest`) into `%LOCALAPPDATA%\Programs\VoiceNote` with Desktop shortcut, Start Menu entry, optional Windows Startup launch, and clean uninstaller.
  - Isolated persistent user-data resolution (`resolve_runtime_paths`): installed `.exe` builds store notes safely in `%LOCALAPPDATA%\VoiceNote`, portable builds (`portable.flag`) store notes in `./data`, and source `.py` runs keep local directory behavior.
  - Graceful Win32 shutdown IPC (`WM_APP_SHUTDOWN_APP` / `--quit`) so Inno Setup updates and uninstalls atomically save user notes and remove the System Tray icon before replacing files.
  - Built-in end-to-end binary verification gate (`--self-test` / `--version`) validating Tcl/Tk initialization, PNG RGBA assets, 40 bilingual quotes, FLAC audio encoding (`flac-win32.exe`), and atomic JSON persistence in CI.
- **1-Click `VI | EN` Bilingual Switch (`Ctrl+L` or Tray Menu):**
  - Instant live switching between **Vietnamese (`vi-VN`)** and **English (`en-US`)** across header pills, toolbar, `WindowsCalendarDialog`, System Tray menu/tooltips, 40 Eastern & Stoic wisdom quotes, and Google Speech Recognition.
  - Full natural-language English & Vietnamese spoken reminder parser (supporting month-day, day-month, `a.m.`/`p.m.`, `half past`, `o'clock`, and relative afternoon/evening context inheritance).

---

## [2.0.0] — 2026-12-08

### Added
- Zero-Taskbar Win32 System Tray architecture (`Shell_NotifyIconW`) + desktop-scoped singleton Mutex.
- Anti-aliased `14px` Win32 rounded corners (`SetWindowRgn` + `UpdateLayeredWindow` 8-bit premultiplied BGRA companion rim).
- Native WinMM (`winmm.dll`) 16 kHz PCM audio capture with zero `PyAudio` / `Pillow` dependencies (`~26 MB` idle RAM).
- Multi-tab checklist sections, `WindowShade` `36px` header roll-up, inline reminder badges, and auto-wrapping sage quote banner.
