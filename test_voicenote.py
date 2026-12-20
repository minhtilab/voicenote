from datetime import date, datetime
import ctypes
from ctypes import wintypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
import uuid
import wave
import winreg

import voicenote


def _find_taskbar_eligible_hwnds_for_current_pid():
    """Oracle độc lập dùng thẳng Win32 EnumWindows kiểm tra xem PID hiện tại có cửa sổ nào lọt lên Taskbar ngang không."""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    GWL_EXSTYLE = -20
    GW_OWNER = 4
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_NOACTIVATE = 0x08000000
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    pid = os.getpid()
    leaked = []

    def _cb(hwnd, _lp):
        wpid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and u32.IsWindowVisible(hwnd):
            owner = u32.GetWindow(hwnd, GW_OWNER)
            ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
            on_taskbar = bool(ex & WS_EX_APPWINDOW) or (
                not owner and not (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_NOACTIVATE)
            )
            if on_taskbar:
                cls = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(hwnd, cls, 128)
                txt = ctypes.create_unicode_buffer(128)
                u32.GetWindowTextW(hwnd, txt, 128)
                leaked.append((hex(hwnd), cls.value, txt.value, hex(ex)))
        return True

    u32.EnumWindows(WNDENUMPROC(_cb), 0)
    return leaked


class TestVoiceNoteCore(unittest.TestCase):
    def test_select_preferred_mic_filters_virtual_and_permutation_invariant(self):
        devices_order_a = [
            (0, "Microphone (High Definition Aud"),
            (1, "Microphone (DeskIn(R) Virtual A"),
        ]
        devices_order_b = [
            (0, "Microphone (DeskIn(R) Virtual A"),
            (1, "Stereo Mix (Realtek Audio)"),
            (2, "Microphone (High Definition Aud"),
        ]
        self.assertEqual(voicenote.choose_preferred_mic_id(devices_order_a), 0)
        self.assertEqual(voicenote.choose_preferred_mic_id(devices_order_b), 2)
        only_virtual = [(0, "Microphone (DeskIn(R) Virtual A")]
        self.assertEqual(voicenote.choose_preferred_mic_id(only_virtual), 0)
        self.assertEqual(voicenote.choose_preferred_mic_id([]), voicenote.WAVE_MAPPER)

    def test_pcm_to_wav_and_silence_detection_independent_wave_oracle(self):
        silent_pcm = b"\x00\x00" * 3200
        self.assertTrue(voicenote.is_pcm_silent(silent_pcm))

        loud_pcm = b"\x00\x20\x00\xe0" * 1600
        self.assertFalse(voicenote.is_pcm_silent(loud_pcm))

        wav_bytes = voicenote.build_wav_bytes(loud_pcm, sample_rate=16000)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnframes(), 3200)
            self.assertEqual(wf.readframes(3200), loud_pcm)

    def test_format_toggle_with_trash_icon_and_sweep(self):
        self.assertEqual(voicenote.format_todo_line("  gửi demo cho khách Declan  "), "☐ Gửi demo cho khách Declan")
        self.assertEqual(voicenote.format_todo_line(""), "")
        self.assertEqual(voicenote.format_todo_line("   "), "")

        # Ticking ☐ adds trailing trash icon; unticking ☑ strips trailing trash cleanly
        ticked = voicenote.toggle_checkbox_in_line("☐ Mua keo tản nhiệt MX-6")
        self.assertEqual(ticked, f"☑ Mua keo tản nhiệt MX-6{voicenote.TRASH_SUFFIX}")
        unticked = voicenote.toggle_checkbox_in_line(ticked)
        self.assertEqual(unticked, "☐ Mua keo tản nhiệt MX-6")

        # Ticking/unticking reminder line preserves reminder badge 100% BMP-safe
        rem_line = voicenote.format_reminder_todo_line("15/07/2026", "08:30", "đi xem Triển lãm")
        self.assertEqual(rem_line, f"☐ {voicenote.BELL_CHAR} 15/07/2026 • 08:30 — Đi xem Triển lãm")
        self.assertTrue(all(ord(c) <= 0xFFFF for c in rem_line))
        rem_ticked = voicenote.toggle_checkbox_in_line(rem_line)
        self.assertEqual(rem_ticked, f"☑ {voicenote.BELL_CHAR} 15/07/2026 • 08:30 — Đi xem Triển lãm{voicenote.TRASH_SUFFIX}")
        self.assertEqual(voicenote.toggle_checkbox_in_line(rem_ticked), rem_line)

        # Backward compatibility: ☑ line without trash suffix still unticks cleanly
        self.assertEqual(voicenote.toggle_checkbox_in_line("☑ Việc cũ"), "☐ Việc cũ")

        # Neutral freeform text remains untouched
        self.assertEqual(voicenote.toggle_checkbox_in_line("Link: http://192.168.0.1"), "Link: http://192.168.0.1")

        # Sweep completed ☑ lines
        raw_note = "\n".join([
            "Ghi chú tự do: Pass Wi-Fi giữ nguyên",
            f"☑ Việc đã xong số 1{voicenote.TRASH_SUFFIX}",
            "☐ Việc chưa xong tiếng Việt có dấu Đắk Lắk",
            f"☑ Việc đã xong số 2{voicenote.TRASH_SUFFIX}",
        ])
        cleaned, removed_count = voicenote.remove_completed_lines(raw_note)
        self.assertEqual(removed_count, 2)
        self.assertEqual(
            cleaned,
            "Ghi chú tự do: Pass Wi-Fi giữ nguyên\n☐ Việc chưa xong tiếng Việt có dấu Đắk Lắk",
        )

    def test_vietnamese_spoken_reminder_parser_metamorphic_and_counterexamples(self):
        ref_today = date(2026, 7, 1)

        # 1. Explicit full date in spoken Vietnamese ("ngày 15 tháng 7 năm 2026 đi xem Triển lãm")
        r1 = voicenote.parse_spoken_reminder("ngày 15 tháng 7 năm 2026 đi xem Triển lãm", today=ref_today)
        self.assertIsNotNone(r1)
        self.assertEqual(r1["date_str"], "15/07/2026")
        self.assertEqual(r1["time_str"], "08:30")
        self.assertEqual(r1["task_text"], "Đi xem Triển lãm")

        # 2. Explicit date + spoken Vietnamese time ("15 tháng 7 lúc 9 giờ 45 họp đối tác")
        r2 = voicenote.parse_spoken_reminder("ngày 15 tháng 7 lúc 9 giờ 45 họp đối tác", today=ref_today)
        self.assertIsNotNone(r2)
        self.assertEqual(r2["date_str"], "15/07/2026")
        self.assertEqual(r2["time_str"], "09:45")
        self.assertEqual(r2["task_text"], "Họp đối tác")

        # 3. Relative day ("ngày mai 8 rưỡi gửi báo giá")
        r3 = voicenote.parse_spoken_reminder("ngày mai 8 rưỡi gửi báo giá", today=ref_today)
        self.assertIsNotNone(r3)
        self.assertEqual(r3["date_str"], "02/07/2026")
        self.assertEqual(r3["time_str"], "08:30")
        self.assertEqual(r3["task_text"], "Gửi báo giá")

        # 4. Counterexamples / Neutral inputs with numbers that are NOT dates (MUST return None!)
        for neutral in (
            "Làm dự án Poliwag 16k",
            "Code nốt OpenTrans V2",
            "Mua 3 gói cà phê trung nguyên",
            "ngày 31 tháng 2 năm 2026 lịch sai",
            "",
        ):
            self.assertIsNone(
                voicenote.parse_spoken_reminder(neutral, today=ref_today),
                msg=f"Không được bắt nhầm câu thường thành lịch hẹn: {neutral}",
            )

        # 5. Permutation invariance of extract_active_reminders (ignores ☑ completed lines)
        line_a = voicenote.format_reminder_todo_line("15/07/2026", "08:30", "Đi xem Triển lãm")
        line_b = voicenote.format_reminder_todo_line("20/07/2026", "14:00", "Gửi hợp đồng")
        line_done = voicenote.toggle_checkbox_in_line(
            voicenote.format_reminder_todo_line("10/07/2026", "09:00", "Việc đã xong")
        )
        doc_order_1 = "\n".join([line_a, "☐ Việc thường", line_done, line_b])
        doc_order_2 = "\n".join([line_b, line_done, line_a, "☐ Việc thường"])
        rems_1 = voicenote.extract_active_reminders(doc_order_1)
        rems_2 = voicenote.extract_active_reminders(doc_order_2)
        self.assertEqual(len(rems_1), 2)
        self.assertEqual(
            {(r["date_str"], r["time_str"], r["task_text"]) for r in rems_1},
            {(r["date_str"], r["time_str"], r["task_text"]) for r in rems_2},
        )

    def test_sage_quotes_catalog_and_rotation_independent_disk_check(self):
        self.assertTrue(os.path.exists(voicenote.QUOTES_PATH))
        with open(voicenote.QUOTES_PATH, "r", encoding="utf-8") as f:
            raw_quotes = json.load(f)
        self.assertGreaterEqual(len(raw_quotes), 35)

        quotes = voicenote.load_sage_quotes()
        self.assertEqual(len(quotes), len(raw_quotes))
        for item in quotes:
            self.assertTrue(item["quote"].strip())
            self.assertTrue(item["author"].strip())
            self.assertTrue(all(ord(c) <= 0xFFFF for c in item["quote"]))
            self.assertTrue(all(ord(c) <= 0xFFFF for c in item["author"]))

    def test_atomic_storage_and_zero_byte_recovery_independent_disk_read(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "notes_state.json")
            payload = {
                "content": "☐ Kiểm tra tiến độ Upwork\n☑ Chỉnh mát CPU 99%  🗑",
                "topmost": True,
                "theme": "dark",
                "geometry": "350x430+100+100",
            }
            voicenote.save_state_atomic(storage_path, payload)

            self.assertTrue(os.path.exists(storage_path))
            self.assertFalse(os.path.exists(storage_path + ".tmp"))
            self.assertGreater(os.path.getsize(storage_path), 20)
            with open(storage_path, "r", encoding="utf-8") as f:
                on_disk = json.load(f)
            self.assertEqual(on_disk["content"], payload["content"])

            # Verify legacy U+1F5D1 astral trash in existing notes_data.json auto-migrates to BMP U+E74D on load_state!
            migrated = voicenote.load_state(storage_path)
            self.assertNotIn("\U0001f5d1", migrated["content"])
            self.assertIn(voicenote.TRASH_CHAR, migrated["content"])
            self.assertTrue(all(ord(c) <= 0xFFFF for c in migrated["content"]))

            with open(storage_path, "w", encoding="utf-8") as f:
                f.write("")
            recovered = voicenote.load_state(storage_path)
            self.assertIsInstance(recovered, dict)
            self.assertIn("content", recovered)

    def test_v2_ui_themes_calendar_reminder_alarm_quote_and_live_voice(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "ui_v2_state.json")
            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(root, storage_path=storage_path, enable_tray=False)
                app.text.delete("1.0", tk.END)
                app.save_now()

                # 1. Switch across all 4 Sticky Note themes cleanly (yellow, mint, sky, dark)
                for theme_key in ("yellow", "mint", "sky", "dark"):
                    app.set_paper_theme(theme_key)
                    self.assertEqual(app.theme_name, theme_key)

                # 2. Live Streaming Text & Auto-Reminder from Spoken Vietnamese (past/due -> reminder_overdue; future -> reminder_badge)
                app.begin_live_voice_line()
                self.assertIn(voicenote.LIVE_PREFIX_CHAR, app.get_note_text())
                app.update_live_voice_line("ngày 15 tháng 7 năm 2026 đi xem triển lãm")
                app.finalize_live_voice_line("ngày 15 tháng 7 năm 2026 đi xem Triển lãm")
                self.assertEqual(
                    app.get_note_text(),
                    f"☐ {voicenote.BELL_CHAR} 15/07/2026 • 08:30 — Đi xem Triển lãm",
                )
                self.assertIn("1 lịch hẹn", app.reminder_count_label.cget("text"))
                self.assertGreaterEqual(
                    len(app.text.tag_ranges("reminder_badge")) + len(app.text.tag_ranges("reminder_overdue")),
                    2,
                )

                # 3. Add normal line + Future Calendar-inserted reminder line + check BMP safety & upcoming amber badge
                app.append_voice_text("Làm dự án Poliwag")
                app.insert_reminder_task("20/07/2028", "14:15", "Họp khách hàng")
                self.assertGreaterEqual(len(app.text.tag_ranges("reminder_badge")), 2)
                self.assertIn("2 lịch hẹn", app.reminder_count_label.cget("text"))
                self.assertTrue(all(ord(c) <= 0xFFFF for c in app.get_note_text()))

                # 4. Due reminder alarm firing: before due -> 0 fired; at due -> fires once, never duplicates!
                fired_early = app.check_due_reminders(now_dt=datetime(2026, 7, 15, 8, 29), silent_sound=True)
                self.assertEqual(fired_early, [])

                fired_exact = app.check_due_reminders(now_dt=datetime(2026, 7, 15, 8, 30), silent_sound=True)
                self.assertEqual(len(fired_exact), 1)
                self.assertEqual(fired_exact[0]["task_text"], "Đi xem Triển lãm")

                fired_repeat = app.check_due_reminders(now_dt=datetime(2026, 7, 15, 8, 31), silent_sound=True)
                self.assertEqual(fired_repeat, [])

                # 5. Sage Quote click rotation + independent JSON persistence verification
                q_before = app.get_current_quote_display_text()
                app.next_sage_quote()
                q_after = app.get_current_quote_display_text()
                self.assertNotEqual(q_before, q_after)
                app.save_now()

                with open(storage_path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                self.assertEqual(saved["theme"], "dark")
                self.assertGreaterEqual(len(saved.get("fired_reminders", [])), 1)
                self.assertIsInstance(saved.get("quote_index"), int)

                # 6. Tick & Trash deletion still works seamlessly on V2
                app.toggle_line_at_index(2)
                self.assertTrue(app.get_note_text().splitlines()[1].endswith(voicenote.TRASH_SUFFIX))
                app.delete_line_at_index(2)
                self.assertEqual(len(app.get_note_text().splitlines()), 2)

                # 7. Strict BMP + Non-PUA Segoe UI Widget Gate (prevents any surrogate or missing-glyph box!)
                for lbl in (app.header_title_lbl, app.status_bar, app.reminder_count_label):
                    txt_val = lbl.cget("text")
                    self.assertTrue(all(ord(c) <= 0xFFFF for c in txt_val))
                    self.assertFalse(any(0xE000 <= ord(c) <= 0xF8FF for c in txt_val))
                q_txt_val = app.get_current_quote_display_text()
                self.assertTrue(all(ord(c) <= 0xFFFF for c in q_txt_val))
                self.assertFalse(any(0xE000 <= ord(c) <= 0xF8FF for c in q_txt_val))

                # 8. Open WindowsCalendarDialog, navigate to July 2026 day 15, submit & verify added line!
                app.open_calendar_dialog()
                dlg = app._cal_dialog
                self.assertIsNotNone(dlg)
                self.assertTrue(dlg.winfo_exists())
                dlg.view_year = 2026
                dlg.view_month = 7
                dlg._select_day(15)
                dlg.time_entry.delete(0, tk.END)
                dlg.time_entry.insert(0, "09:15")
                dlg.task_entry.delete(0, tk.END)
                dlg.task_entry.insert(0, "Đi xem Triển lãm Quốc tế")
                dlg._submit()
                self.assertIn("15/07/2026 • 09:15 — Đi xem Triển lãm Quốc tế", app.get_note_text())
            finally:
                if app is not None:
                    app.shutdown_cleanly()
                else:
                    root.destroy()

    def test_desktop_scoped_mutex_isolates_sandbox_from_default_desktop(self):
        desk = voicenote._get_current_desktop_name()
        self.assertTrue(isinstance(desk, str) and len(desk) >= 1)
        m_default = voicenote._build_mutex_name_for_desktop("Default")
        m_sandbox = voicenote._build_mutex_name_for_desktop("exebox-TTHYKPYZPUEFWXEFW46BDRN5MV")
        self.assertNotEqual(m_default, m_sandbox)
        self.assertTrue(m_default.startswith("Local\\VoiceNoteStickySingleton_v2_"))

    def test_zero_taskbar_icon_and_tray_resident_toggle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "tray_only_state.json")
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(
                    root,
                    storage_path=storage_path,
                    enable_tray=True,
                    frameless=True,
                    hide_from_taskbar=True,
                )
                root.update_idletasks()
                app.enable_frameless_chrome()
                root.deiconify()
                root.update()
                app.enable_frameless_chrome()

                # 1. Cửa sổ chính hiện trên màn hình nhưng KHÔNG lọt bất kỳ icon nào lên Taskbar ngang
                top_hwnd = app._get_win32_top_hwnd()
                self.assertTrue(bool(u32.IsWindowVisible(top_hwnd)))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # 2. Đảo ghim Always-on-top (True -> False -> True) vẫn giữ sạch 0 icon trên Taskbar ngang
                app.toggle_topmost()
                root.update()
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])
                app.toggle_topmost()
                root.update()
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # 3. Bật bảng Lịch Hẹn Nhắc (WindowsCalendarDialog) cũng KHÔNG lọt icon lên Taskbar ngang
                app.open_calendar_dialog()
                root.update()
                self.assertIsNotNone(app._cal_dialog)
                self.assertTrue(app._cal_dialog.winfo_exists())
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])
                app._cal_dialog.destroy()
                root.update()

                # 4. Kể cả khi 0 lịch hẹn (giống dữ liệu thật của anh), bấm '—' hoặc '✕' đều thu gọn xuống khay Bluetooth
                app.text.delete("1.0", tk.END)
                app.text.insert("1.0", "☐ Làm dự án Poliwag\n☐ Code nốt OpenTrans V2")
                app._refresh_line_tags()
                self.assertEqual(voicenote.extract_active_reminders(app.get_note_text()), [])

                app.minimize_window()
                root.update()
                self.assertTrue(root.winfo_exists())
                self.assertIsNotNone(app._tray.hwnd)
                self.assertFalse(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # 5. Nhấp icon khay (toggle_from_tray) -> bật lên lại, nhấp đúp liền (<0.45s) không bị nháy tắt
                app._last_tray_toggle_ts = 0.0
                app.toggle_from_tray()
                root.update()
                self.assertTrue(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # Nhịp click thứ 2 ngay sát (mô phỏng double-click vào icon khay) phải giữ nguyên cửa sổ đang mở
                app.toggle_from_tray()
                root.update()
                self.assertTrue(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))

                # Nhịp click đơn sau khoảng nghỉ (>0.45s) khi cửa sổ đang hiện trên đỉnh -> thu gọn lại xuống khay!
                app.is_topmost = True
                app._last_tray_toggle_ts = 0.0
                app.toggle_from_tray()
                root.update()
                self.assertFalse(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))
                app.restore_window()
                root.update()
                self.assertTrue(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # 6. Bấm nút '✕' (on_close) khi 0 lịch hẹn vẫn ẩn gọn xuống khay (không tắt mất icon khay!)
                self.assertTrue(app.is_hwnd_visible_threadsafe())
                geom_before_hide = app._current_window_geometry_str()
                app.on_close()
                root.update()
                self.assertTrue(root.winfo_exists())
                self.assertIsNotNone(app._tray.hwnd)
                self.assertFalse(app.is_hwnd_visible_threadsafe())
                self.assertFalse(bool(u32.IsWindowVisible(app._get_win32_top_hwnd())))

                app.shutdown_cleanly()
                # Gọi shutdown_cleanly lần 2 (idempotent) vẫn không ném TclError
                app.shutdown_cleanly()
                with open(storage_path, "r", encoding="utf-8") as f:
                    saved_final = json.load(f)
                self.assertEqual(saved_final["geometry"], geom_before_hide)
            finally:
                if app is not None:
                    app.shutdown_cleanly()

    def test_rounded_corners_win32_region_and_8bit_alpha_rim(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "rounded_state.json")
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi = ctypes.WinDLL("gdi32", use_last_error=True)
            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(
                    root,
                    storage_path=storage_path,
                    enable_tray=True,
                    frameless=True,
                    hide_from_taskbar=True,
                )
                root.update_idletasks()
                app.enable_frameless_chrome()
                root.deiconify()
                root.update()
                app.enable_frameless_chrome()
                root.update()

                top_hwnd = app._get_win32_top_hwnd()
                rc = wintypes.RECT()
                u32.GetWindowRect(top_hwnd, ctypes.byref(rc))
                w, h = rc.right - rc.left, rc.bottom - rc.top

                # 1. Oracle độc lập kiểm tra thẳng vùng cắt HRGN trong nhân Windows (4 góc nhọn đã bị cắt bỏ)
                hrgn = gdi.CreateRectRgn(0, 0, 0, 0)
                try:
                    rgn_type = u32.GetWindowRgn(top_hwnd, hrgn)
                    COMPLEXREGION = 3
                    self.assertEqual(rgn_type, COMPLEXREGION)
                    for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
                        self.assertFalse(bool(gdi.PtInRegion(hrgn, cx, cy)), f"Góc nhọn ({cx},{cy}) chưa được cắt bo!")
                    self.assertTrue(bool(gdi.PtInRegion(hrgn, w // 2, h // 2)))
                    self.assertTrue(bool(gdi.PtInRegion(hrgn, 16, 16)))
                finally:
                    gdi.DeleteObject(hrgn)

                # 2. Oracle độc lập kiểm tra lớp viền khử răng cưa 8-bit ULW_ALPHA (xuyên chuột, khóa Z-order, 0 icon Taskbar)
                self.assertIsNotNone(app._rounded_rim)
                rim_hwnd = app._rounded_rim.hwnd
                self.assertTrue(bool(rim_hwnd and u32.IsWindow(rim_hwnd) and u32.IsWindowVisible(rim_hwnd)))

                GWL_EXSTYLE = -20
                GW_OWNER = 4
                WS_EX_LAYERED = 0x00080000
                WS_EX_TRANSPARENT = 0x00000020
                WS_EX_TOOLWINDOW = 0x00000080
                WS_EX_NOACTIVATE = 0x08000000
                rim_ex = u32.GetWindowLongW(rim_hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
                self.assertTrue(bool(rim_ex & WS_EX_LAYERED))
                self.assertTrue(bool(rim_ex & WS_EX_TRANSPARENT))
                self.assertTrue(bool(rim_ex & WS_EX_TOOLWINDOW))
                self.assertTrue(bool(rim_ex & WS_EX_NOACTIVATE))
                self.assertEqual(u32.GetWindow(rim_hwnd, GW_OWNER), top_hwnd)

                rim_rc = wintypes.RECT()
                u32.GetWindowRect(rim_hwnd, ctypes.byref(rim_rc))
                self.assertEqual((rim_rc.left, rim_rc.top, rim_rc.right, rim_rc.bottom), (rc.left, rc.top, rc.right, rc.bottom))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # 3. Chứng minh toán học bộ đệm ARGB 32-bit có điểm ảnh bán trong suốt trung gian (0% răng cưa) và 0 bóng lem
                argb_buf = voicenote._build_rounded_rim_bgra_bytes(120, 120, voicenote.CORNER_RADIUS, "#DFCA74")
                self.assertEqual(len(argb_buf), 120 * 120 * 4)
                # Góc ngoài cùng (0,0) và tâm (60,60) phải trong suốt tuyệt đối (alpha == 0)
                self.assertEqual(argb_buf[3], 0)
                center_off = (60 * 120 + 60) * 4
                self.assertEqual(argb_buf[center_off + 3], 0)
                # Quanh cung tròn góc trên-trái phải có các điểm ảnh khử răng cưa bán trong suốt (15 <= alpha <= 240)
                corner_alphas = [
                    argb_buf[(py * 120 + px) * 4 + 3]
                    for py in range(16)
                    for px in range(16)
                ]
                smooth_mid_alphas = [a for a in corner_alphas if 15 <= a <= 240]
                self.assertGreaterEqual(len(smooth_mid_alphas), 12)

                # 4. Đổi màu giấy, kéo giãn kích thước, ẩn xuống khay & mở lại -> lớp viền bám khít 1:1 và tự dọn sạch khi thoát
                app.set_paper_theme("dark")
                root.geometry("410x495+110+95")
                root.update()
                u32.GetWindowRect(top_hwnd, ctypes.byref(rc))
                u32.GetWindowRect(app._rounded_rim.hwnd, ctypes.byref(rim_rc))
                self.assertEqual((rim_rc.left, rim_rc.top, rim_rc.right, rim_rc.bottom), (rc.left, rc.top, rc.right, rc.bottom))

                app.hide_to_tray()
                root.update()
                self.assertFalse(bool(u32.IsWindowVisible(app._rounded_rim.hwnd)))

                app.restore_window()
                root.update()
                self.assertTrue(bool(u32.IsWindowVisible(app._rounded_rim.hwnd)))
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                saved_rim_hwnd = app._rounded_rim.hwnd
                app.shutdown_cleanly()
                app = None
                self.assertFalse(bool(u32.IsWindow(saved_rim_hwnd)))
            finally:
                if app is not None:
                    app.shutdown_cleanly()

    def test_macos_tabs_progress_windowshade_and_inline_serif_quote(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "macos_v2_state.json")
            # Ghi giả lập file notes_data.json đời cũ (chưa có trường 'tabs') để test tự động nâng cấp 0 mất dữ liệu
            legacy_payload = {
                "content": (
                    "☐ Làm dự án Poliwag\n"
                    f"☑ Code nốt OpenTrans V2{voicenote.TRASH_SUFFIX}\n"
                    "☐ Bản dịch của Flora chờ reviewer"
                ),
                "topmost": False,
                "theme": "yellow",
                "geometry": "370x445+150+120",
                "quote_index": 1,
                "quote_day": "2026-12-07",
                "fired_reminders": [],
            }
            voicenote.save_state_atomic(storage_path, legacy_payload)

            u32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi = ctypes.WinDLL("gdi32", use_last_error=True)
            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(
                    root,
                    storage_path=storage_path,
                    enable_tray=False,
                    frameless=True,
                    hide_from_taskbar=True,
                )
                root.update_idletasks()
                app.enable_frameless_chrome()
                root.deiconify()
                root.update()
                app.enable_frameless_chrome()
                root.update()

                # 1. Kiểm tra nâng cấp không mất dữ liệu sang Tab 0 + Thanh tiến độ 2px ('1/3 ✓')
                self.assertEqual(len(app.tabs), 1)
                self.assertEqual(app.tabs[0]["title"], "Việc chính")
                self.assertIn("Làm dự án Poliwag", app.get_note_text())
                self.assertEqual(voicenote.compute_task_progress(app.get_note_text()), (1, 3))
                self.assertEqual(app.progress_label.cget("text"), "1/3 ✓")

                # 2. Thêm Tab nhiệm vụ mới bằng dấu '+', đặt lịch hẹn ở Tab 2 rồi quay về Tab 1 vẫn canh chuông đủ!
                new_idx = app.add_new_tab("Dự án Code")
                self.assertEqual(new_idx, 1)
                self.assertEqual(len(app.tabs), 2)
                self.assertEqual(app.active_tab_index, 1)
                app.insert_reminder_task("15/07/2026", "08:30", "Họp tiến độ Dự án Code")

                app.switch_tab(0)
                self.assertEqual(app.active_tab_index, 0)
                self.assertIn("Làm dự án Poliwag", app.get_note_text())
                self.assertIn("1 lịch hẹn", app.reminder_count_label.cget("text"))

                # Chuông hẹn ở Tab 2 vẫn nổ chuẩn xác dù anh đang mở xem Tab 1!
                fired = app.check_due_reminders(now_dt=datetime(2026, 7, 15, 8, 30), silent_sound=True)
                self.assertEqual(len(fired), 1)
                self.assertEqual(fired[0]["task_text"], "Họp tiến độ Dự án Code")

                # Đổi tên Tab + Lưu đĩa độc lập + Xóa Tab an toàn (không bao giờ cho xóa mất Tab cuối cùng)
                app.rename_tab(1, "OpenTrans V2")
                self.assertEqual(app.tabs[1]["title"], "OpenTrans V2")
                app.save_now()
                with open(storage_path, "r", encoding="utf-8") as f:
                    disk_data = json.load(f)
                self.assertEqual(len(disk_data["tabs"]), 2)
                self.assertEqual(disk_data["tabs"][1]["title"], "OpenTrans V2")

                self.assertTrue(app.delete_tab(1, confirm=False))
                self.assertEqual(len(app.tabs), 1)
                self.assertFalse(app.delete_tab(0, confirm=False))
                self.assertEqual(len(app.tabs), 1)

                # 3. Kiểm tra thẻ Chữ Thánh Nhân Mẫu 4 (Thư Tịch Á Đông 「...」 đậm nghiêng, tác giả nhỏ nhạt nối liền dòng, 0 '\n')
                q_disp = app.get_current_quote_display_text()
                self.assertNotIn("\n", q_disp)
                self.assertIn("「", q_disp)
                self.assertIn("」", q_disp)
                self.assertIn(" — ", q_disp)
                self.assertEqual(app.font_quote.actual("slant"), "italic")
                self.assertEqual(app.font_quote.actual("weight"), "bold")
                self.assertEqual(app.font_quote_author.actual("weight"), "normal")
                self.assertGreaterEqual(len(app.quote_text.tag_ranges("q_body")), 2)
                self.assertGreaterEqual(len(app.quote_text.tag_ranges("q_author")), 2)

                # Kiểm tra ngay từ lúc khởi động (withdraw -> deiconify) khung thẻ đã ôm sát chân chữ (chênh <= 3px, đối xứng trên-dưới!)
                yp_val = int(app.quote_text.count("1.0", "end", "ypixels")[0])
                holder_h = app.quote_text_holder.winfo_height()
                self.assertGreaterEqual(holder_h, yp_val)
                self.assertLessEqual(holder_h - yp_val, 3, f"Thừa khung đáy chữ: holder={holder_h}px vs text={yp_val}px")

                # 4. Kiểm tra Cuộn gọn 1 dòng kiểu macOS Stickies (WindowShade) + giữ nguyên bo tròn & bảo toàn chiều cao gốc trên đĩa
                top_hwnd = app._get_win32_top_hwnd()
                rc_full = wintypes.RECT()
                u32.GetWindowRect(top_hwnd, ctypes.byref(rc_full))
                full_h = rc_full.bottom - rc_full.top
                self.assertGreaterEqual(full_h, 310)

                app.toggle_window_shade()
                root.update()
                self.assertTrue(app.is_shaded)
                rc_shaded = wintypes.RECT()
                u32.GetWindowRect(top_hwnd, ctypes.byref(rc_shaded))
                shaded_h = rc_shaded.bottom - rc_shaded.top
                self.assertLessEqual(shaded_h, 46)
                self.assertIn("1/3", app.shaded_badge_lbl.cget("text"))

                # Thanh mảnh 1 dòng vẫn được bo tròn 4 góc & 0 icon dưới Taskbar
                hrgn = gdi.CreateRectRgn(0, 0, 0, 0)
                try:
                    self.assertEqual(u32.GetWindowRgn(top_hwnd, hrgn), 3)
                finally:
                    gdi.DeleteObject(hrgn)
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])

                # Khi lưu lúc đang cuộn gọn, file JSON trên đĩa vẫn giữ nguyên chiều cao đầy đủ (full_h), không bị ghi đè thành 36px!
                app.save_now()
                with open(storage_path, "r", encoding="utf-8") as f:
                    shaded_disk = json.load(f)
                self.assertIn(f"x{full_h}+", shaded_disk["geometry"])

                # Bấm xổ tờ giấy ra lại -> trả về đúng chiều cao full_h ban đầu
                app.toggle_window_shade()
                root.update()
                self.assertFalse(app.is_shaded)
                rc_restored = wintypes.RECT()
                u32.GetWindowRect(top_hwnd, ctypes.byref(rc_restored))
                self.assertEqual(rc_restored.bottom - rc_restored.top, full_h)
            finally:
                if app is not None:
                    app.shutdown_cleanly()

    def test_quote_card_auto_expands_and_shrinks_across_all_lengths_and_resizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage_path = os.path.join(tmp, "quote_autofit_notes.json")
            voicenote.save_state_atomic(
                storage_path,
                {
                    "content": "☐ Việc 1\n☐ Việc 2",
                    "geometry": "365x440+120+120",
                    "quote_index": 1,
                    "quote_day": "2026-12-07",
                },
            )
            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(
                    root,
                    storage_path=storage_path,
                    enable_tray=False,
                    frameless=True,
                    hide_from_taskbar=True,
                )
                root.update_idletasks()
                app.enable_frameless_chrome()
                root.deiconify()
                root.update()
                app.enable_frameless_chrome()
                root.update()

                def assert_quote_tight(tag):
                    yp_raw = app.quote_text.count("1.0", "end", "update", "ypixels")
                    yp = int(yp_raw[0]) if isinstance(yp_raw, (tuple, list)) else int(yp_raw)
                    holder_h = app.quote_text_holder.winfo_height()
                    d_first = app.quote_text.dlineinfo("1.0")
                    d_last = app.quote_text.dlineinfo("end-2c")
                    self.assertGreaterEqual(
                        holder_h - yp,
                        0,
                        f"[{tag}] Khung thiếu chiều cao gây cắt chữ: holder={holder_h}px < yp={yp}px",
                    )
                    self.assertLessEqual(
                        holder_h - yp,
                        3,
                        f"[{tag}] Khung thừa đáy chữ: holder={holder_h}px > yp={yp}px",
                    )
                    self.assertIsNotNone(d_first, f"[{tag}] Dòng đầu bị ẩn")
                    self.assertEqual(d_first[1], 0, f"[{tag}] Dòng đầu bị trôi cuộn y={d_first[1]}")
                    self.assertIsNotNone(d_last, f"[{tag}] Dòng cuối bị cắt mất (dlineinfo=None, holder={holder_h}px, yp={yp}px)")
                    self.assertLessEqual(
                        d_last[1] + d_last[3],
                        holder_h,
                        f"[{tag}] Chân dòng cuối tràn khỏi khung: bottom={d_last[1] + d_last[3]} > holder={holder_h}",
                    )
                    return yp, holder_h

                # 1. Quét toàn bộ 40 câu danh ngôn thật trong quotes.json ở bề ngang chuẩn 365px
                seen_heights = set()
                for _ in range(len(app.quotes)):
                    app.next_sage_quote()
                    root.update()
                    yp, hh = assert_quote_tight(f"real_quote_{app.quote_index}")
                    seen_heights.add(yp)
                # Phải có ít nhất cả câu 2 dòng và câu 3 dòng trong bộ 40 câu thật
                self.assertGreaterEqual(len(seen_heights), 2)

                # 2. Kiểm tra co dãn hai chiều cực hạn: 1 dòng ngắn -> 5 dòng rất dài -> co về lại 1 dòng ngắn
                app.quotes.append({"quote": "Biết đủ là giàu.", "author": "Lão Tử"})
                app.quotes.append(
                    {
                        "quote": (
                            "Người làm việc lớn trong thiên hạ không chỉ dựa vào tài trí nhất thời, "
                            "mà lấy chữ Kính, chữ Thành và chữ Hằng làm gốc rễ, mỗi ngày bền bỉ tiến "
                            "lên một tấc không ngừng nghỉ dù mưa gió bão bùng."
                        ),
                        "author": "Tăng Quốc Phiên",
                    }
                )
                short_idx = len(app.quotes) - 2
                long_idx = len(app.quotes) - 1

                app.quote_index = short_idx
                app._render_sage_quote()
                root.update()
                yp_1, hh_1 = assert_quote_tight("short_1_line")

                app.quote_index = long_idx
                app._render_sage_quote()
                root.update()
                yp_5, hh_5 = assert_quote_tight("long_5_lines")
                self.assertGreater(hh_5, hh_1 + 45)

                app.quote_index = short_idx
                app._render_sage_quote()
                root.update()
                yp_back, hh_back = assert_quote_tight("shrink_back_1_line")
                self.assertEqual(hh_back, hh_1)

                # 3. Kéo co bề ngang cửa sổ: thu hẹp 265px (chữ dồn thêm dòng) -> kéo rộng 520px (co dòng) -> về 365px
                app.quote_index = 1
                app._render_sage_quote()
                root.update()
                _, hh_365_a = assert_quote_tight("width_365_initial")

                root.geometry("265x440+120+120")
                root.update()
                _, hh_265 = assert_quote_tight("width_265_narrow")

                root.geometry("520x440+120+120")
                root.update()
                _, hh_520 = assert_quote_tight("width_520_wide")
                self.assertLessEqual(hh_520, hh_265)

                root.geometry("365x440+120+120")
                root.update()
                _, hh_365_b = assert_quote_tight("width_365_restored")
                self.assertEqual(hh_365_b, hh_365_a)
            finally:
                if app is not None:
                    app.shutdown_cleanly()

    def test_win32_system_tray_lifecycle_clean_start_and_stop(self):
        tray = voicenote.Win32TrayNotifier(
            icon_path=voicenote.ICON_PATH,
            on_open_callback=lambda: None,
            on_quit_callback=lambda: None,
        )
        tray.start()
        try:
            self.assertIsNotNone(tray.hwnd)
        finally:
            tray.stop()
        self.assertIsNone(tray.hwnd)

    def test_custom_icon_and_colorful_rgba_assets_loadable(self):
        self.assertTrue(os.path.exists(voicenote.ICON_PATH))
        self.assertGreater(os.path.getsize(voicenote.ICON_PATH), 1024)
        with open(voicenote.ICON_PATH, "rb") as f:
            header = f.read(4)
        self.assertEqual(header, b"\x00\x00\x01\x00")

        expected_assets = (
            "logo_header.png",
            "mic_btn.png",
            "stop_btn.png",
            "add_task.png",
            "broom.png",
            "calendar.png",
            "pin_red.png",
            "bell_gold.png",
            "mic_mini.png",
        )
        root = tk.Tk()
        root.withdraw()
        try:
            root.iconbitmap(voicenote.ICON_PATH)
            for asset_name in expected_assets:
                p = os.path.join(voicenote.ASSETS_DIR, asset_name)
                self.assertTrue(os.path.exists(p), f"Thiếu icon đa sắc: {asset_name}")
                img = voicenote._load_asset_photo(root, asset_name)
                self.assertIsNotNone(img)
                self.assertGreaterEqual(img.width(), 12)
            pill = voicenote._get_aa_pill_photo(root, 90, 28, 8, "#FBF1BE", "#1B873F")
            self.assertEqual((pill.width(), pill.height()), (90, 28))
            dots = voicenote._get_aa_dots_strip_photo(root, "#F7E695", "yellow")
            self.assertEqual((dots.width(), dots.height()), (80, 20))
        finally:
            root.destroy()

    def test_real_hardware_winmm_recorder_capture_and_snapshot(self):
        mics = voicenote.list_microphones()
        if not mics and (
            os.environ.get("CI", "").lower() == "true"
            or os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
        ):
            self.assertEqual(voicenote.choose_preferred_mic_id(mics), voicenote.WAVE_MAPPER)
            rec_headless = voicenote.WinMMRecorder(device_id=voicenote.WAVE_MAPPER, lang="en")
            rec_headless.start()
            time.sleep(0.15)
            pcm_headless = rec_headless.stop()
            self.assertIsInstance(pcm_headless, bytes)
            if not pcm_headless:
                self.assertIsNotNone(rec_headless.error_message)
            self.skipTest("Headless CI runner has no physical WinMM audio input device; verified graceful error path")
        self.assertGreaterEqual(len(mics), 1)
        pref_id = voicenote.choose_preferred_mic_id(mics)
        rec = voicenote.WinMMRecorder(device_id=pref_id)
        rec.start()
        deadline = time.monotonic() + 1.2
        snap = b""
        while time.monotonic() < deadline:
            snap = rec.get_pcm_snapshot()
            if len(snap) > 1600:
                break
            time.sleep(0.05)
        self.assertGreater(len(snap), 1600)
        time.sleep(0.15)
        pcm = rec.stop()
        self.assertIsNone(rec.error_message)
        self.assertGreaterEqual(len(pcm), len(snap))

    def test_english_spoken_reminder_parser_ampm_metamorphic_and_counterexamples(self):
        ref_today = date(2026, 7, 1)

        # 1. Explicit English month name + day + year + AM/PM with dots ("a.m." / "p.m." from Google en-US STT)
        e1 = voicenote.parse_spoken_reminder(
            "remind me on July 15th 2026 at 9:15 a.m. to ship international release",
            today=ref_today,
        )
        self.assertIsNotNone(e1)
        self.assertEqual(e1["date_str"], "15/07/2026")
        self.assertEqual(e1["time_str"], "09:15")
        self.assertEqual(e1["task_text"], "Ship international release")

        # 2. Day-first English date ("15 July at 2:30 p.m. call London client")
        e2 = voicenote.parse_spoken_reminder(
            "15 July at 2:30 p.m. call London client",
            today=ref_today,
        )
        self.assertIsNotNone(e2)
        self.assertEqual(e2["date_str"], "15/07/2026")
        self.assertEqual(e2["time_str"], "14:30")
        self.assertEqual(e2["task_text"], "Call London client")

        # 3. 12-hour midnight vs noon boundary ("12:30 am" -> 00:30, "12:30 pm" -> 12:30)
        e_mid = voicenote.parse_spoken_reminder("tomorrow at 12:30 am server maintenance", today=ref_today)
        self.assertIsNotNone(e_mid)
        self.assertEqual((e_mid["date_str"], e_mid["time_str"], e_mid["task_text"]), ("02/07/2026", "00:30", "Server maintenance"))

        e_noon = voicenote.parse_spoken_reminder("tomorrow at 12:30 pm lunch with team", today=ref_today)
        self.assertIsNotNone(e_noon)
        self.assertEqual((e_noon["date_str"], e_noon["time_str"], e_noon["task_text"]), ("02/07/2026", "12:30", "Lunch with team"))

        # 4. Relative English phrases ("tomorrow afternoon", "day after tomorrow")
        e_rel = voicenote.parse_spoken_reminder("tomorrow afternoon review pull request", today=ref_today)
        self.assertIsNotNone(e_rel)
        self.assertEqual((e_rel["date_str"], e_rel["time_str"], e_rel["task_text"]), ("02/07/2026", "14:00", "Review pull request"))

        e_dat = voicenote.parse_spoken_reminder("day after tomorrow at 10 o'clock standup sync", today=ref_today)
        self.assertIsNotNone(e_dat)
        self.assertEqual((e_dat["date_str"], e_dat["time_str"], e_dat["task_text"]), ("03/07/2026", "10:00", "Standup sync"))

        e_slash = voicenote.parse_spoken_reminder("15/07/2026 at 4:45 p.m. demo call", today=ref_today)
        self.assertIsNotNone(e_slash)
        self.assertEqual((e_slash["date_str"], e_slash["time_str"], e_slash["task_text"]), ("15/07/2026", "16:45", "Demo call"))

        # 4B. Inherited PM context from relative afternoon/evening/night/tonight (EN & VI)
        for spoken, exp_tuple in (
            ("tonight at 8 o'clock watch movie", ("01/07/2026", "20:00", "Watch movie")),
            ("tonight at 8:30 call mom", ("01/07/2026", "20:30", "Call mom")),
            ("tomorrow afternoon at 3:15 review PR", ("02/07/2026", "15:15", "Review PR")),
            ("tomorrow afternoon at 12:30 team lunch", ("02/07/2026", "12:30", "Team lunch")),
            ("tomorrow evening at 7:30 family dinner", ("02/07/2026", "19:30", "Family dinner")),
            ("tomorrow night at 9 backup server", ("02/07/2026", "21:00", "Backup server")),
            ("chiều mai 3 giờ họp nhóm", ("02/07/2026", "15:00", "Họp nhóm")),
            ("tối mai 8 rưỡi gọi điện", ("02/07/2026", "20:30", "Gọi điện")),
        ):
            parsed_p = voicenote.parse_spoken_reminder(spoken, today=ref_today)
            self.assertIsNotNone(parsed_p, f"Expected match for {spoken!r}")
            self.assertEqual((parsed_p["date_str"], parsed_p["time_str"], parsed_p["task_text"]), exp_tuple)

        # 5. Counterexamples: English verbs "May" / "March", normal numbers, invalid calendar dates MUST return None!
        for neutral_en in (
            "May need to refactor database pool",
            "March forward with Q3 roadmap",
            "Buy 3 packs of coffee beans",
            "Fix issue 2026 on GitHub",
            "Read 5 chapters before bed",
            "February 31 2026 impossible meeting",
            " Remind me tomorrow to ",
            "Remind me on July 15th at 10 a.m.",
        ):
            self.assertIsNone(
                voicenote.parse_spoken_reminder(neutral_en, today=ref_today),
                msg=f"Must not misclassify normal English task as reminder: {neutral_en}",
            )

    def test_bilingual_en_vi_toggle_persistence_quotes_calendar_and_pixel_fit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage_path = os.path.join(tmpdir, "bilingual_state.json")

            # Verify quotes.json on disk carries complete bilingual EN + VI entries (100% BMP-safe)
            with open(voicenote.QUOTES_PATH, "r", encoding="utf-8") as f:
                raw_quotes = json.load(f)
            self.assertGreaterEqual(len(raw_quotes), 35)
            for idx, q_item in enumerate(raw_quotes):
                self.assertTrue(q_item.get("quote_en", "").strip(), f"Missing quote_en at index {idx}")
                self.assertTrue(q_item.get("author_en", "").strip(), f"Missing author_en at index {idx}")
                self.assertTrue(all(ord(c) <= 0xFFFF for c in q_item["quote_en"]))
                self.assertTrue(all(ord(c) <= 0xFFFF for c in q_item["author_en"]))

            root = tk.Tk()
            root.withdraw()
            app = None
            try:
                app = voicenote.VoiceNoteApp(
                    root,
                    storage_path=storage_path,
                    enable_tray=True,
                    frameless=True,
                    hide_from_taskbar=True,
                )
                root.update_idletasks()
                app.enable_frameless_chrome()
                root.deiconify()
                root.update()
                app.enable_frameless_chrome()
                root.update()

                # 1. Starts in 'vi' by default; EN-VI toggle button exists in header bar
                self.assertEqual(app.lang, "vi")
                self.assertEqual(app.get_speech_locale(), "vi-VN")
                self.assertTrue(hasattr(app, "btn_lang"))
                self.assertEqual(app.tabs[0]["title"], "Việc chính")
                q_vi = app.get_current_quote_display_text()

                # 2. Toggle to English ('en') -> UI chrome, speech locale, starter note, quote card & tray update live
                app.toggle_language()
                root.update()
                self.assertEqual(app.lang, "en")
                self.assertEqual(app.get_speech_locale(), "en-US")
                self.assertEqual(app.tabs[0]["title"], "Main")
                self.assertIn("Speak (F2)", app.get_note_text())
                self.assertEqual(app.btn_mic._text, "Speak (F2)")
                self.assertEqual(app.btn_add_box._text, "Task")
                self.assertEqual(app.btn_clean._text, "Clean")
                self.assertEqual(app.btn_cal._text, "Remind")
                self.assertIn("reminder", app.reminder_count_label.cget("text").lower())
                self.assertIn("F2 to speak", app._default_status_text())
                q_en = app.get_current_quote_display_text()
                self.assertNotEqual(q_en, q_vi)

                # 3. Verify real Windows GDI pixel fit of all 4 toolbar buttons in BOTH 'en' and 'vi' (zero text overflow)
                for check_lang in ("en", "vi"):
                    app.set_language(check_lang)
                    root.update()
                    for btn in (app.btn_mic, app.btn_add_box, app.btn_clean, app.btn_cal):
                        tw = btn._font_text.measure(btn._text)
                        icon_p = voicenote._load_asset_photo(btn, btn._icon_asset) if btn._icon_asset else None
                        iw = icon_p.width() if icon_p is not None else (btn._font_icon.measure(btn._icon_char) if btn._icon_char else 0)
                        gap = 5 if (iw and btn._text) else 0
                        self.assertLessEqual(
                            iw + gap + tw + 8,
                            btn._btn_w,
                            f"Toolbar button '{btn._text}' ({check_lang}) overflows pill width {btn._btn_w}px",
                        )

                # 3B. Verify zero GDI clipping on header_bar (unshaded & WindowShade) and status_frame reminder counter at 390px, 385px & minsize 335px
                for w_px in (390, 385, 335):
                    for shaded_mode in (False, True):
                        if app.is_shaded != shaded_mode:
                            app.toggle_window_shade()
                        root.geometry(f"{w_px}x{36 if shaded_mode else 460}+80+80")
                        root.update()
                        for check_lang in ("vi", "en"):
                            app.set_language(check_lang)
                            app.set_status(voicenote.tr(check_lang, "status_finish_rec_first"))
                            root.update()
                            self.assertGreaterEqual(
                                app.header_right.winfo_width(),
                                app.header_right.winfo_reqwidth(),
                                f"header_right clipped at w={w_px} shaded={shaded_mode} lang={check_lang}",
                            )
                            if not shaded_mode:
                                self.assertGreaterEqual(
                                    app.header_title_lbl.winfo_width(),
                                    app.header_title_lbl.winfo_reqwidth(),
                                    f"header_title_lbl clipped at w={w_px} lang={check_lang}",
                                )
                                self.assertGreaterEqual(
                                    app.reminder_count_label.winfo_width(),
                                    app.reminder_count_label.winfo_reqwidth(),
                                    f"reminder_count_label squeezed at w={w_px} lang={check_lang}",
                                )
                            else:
                                self.assertGreaterEqual(
                                    app.shaded_badge_lbl.winfo_width(),
                                    app.shaded_badge_lbl.winfo_reqwidth(),
                                    f"shaded_badge_lbl clipped at w={w_px} lang={check_lang}",
                                )

                # Extreme WindowShade stress at minsize 335px: 99 tasks ('87/99') & 24x'W' freeform tab title
                saved_starter_doc = app.get_note_text()
                saved_starter_title = app.tabs[0]["title"]
                for stress_doc, stress_title in (
                    ("\n".join(["☐ T"] * 12 + ["☑ D"] * 87), "Global Sprint"),
                    ("Freeform note without checkboxes", "WWWWWWWWWWWWWWWWWWWWWWWW"),
                ):
                    if app.is_shaded:
                        app.toggle_window_shade()
                    app.text.delete("1.0", tk.END)
                    app.text.insert("1.0", stress_doc)
                    app.rename_tab(0, stress_title)
                    app._refresh_line_tags()
                    app.toggle_window_shade()
                    root.geometry("335x36+80+80")
                    for check_lang in ("vi", "en"):
                        app.set_language(check_lang)
                        root.update()
                        self.assertGreaterEqual(
                            app.shaded_badge_lbl.winfo_width(),
                            app.shaded_badge_lbl.winfo_reqwidth(),
                        )
                        gap_px = app.header_right.winfo_x() - (app.header_left.winfo_x() + app.header_left.winfo_width())
                        self.assertGreaterEqual(gap_px, 4)

                if app.is_shaded:
                    app.toggle_window_shade()
                app.rename_tab(0, saved_starter_title)
                app.text.delete("1.0", tk.END)
                app.text.insert("1.0", saved_starter_doc)
                app._refresh_line_tags()
                root.geometry("385x460+80+80")
                root.update()

                # Switch back to English and verify all 40 English quotes fit tightly in the parchment quote card
                app.set_language("en")
                root.update()
                for _ in range(len(app.quotes)):
                    app.next_sage_quote()
                    root.update()
                    yp_raw = app.quote_text.count("1.0", "end", "update", "ypixels")
                    yp = int(yp_raw[0]) if isinstance(yp_raw, (tuple, list)) else int(yp_raw)
                    holder_h = app.quote_text_holder.winfo_height()
                    self.assertGreaterEqual(holder_h - yp, 0)
                    self.assertLessEqual(holder_h - yp, 3)
                    q_txt = app.get_current_quote_display_text()
                    self.assertTrue(all(ord(c) <= 0xFFFF for c in q_txt))
                    self.assertFalse(any(0xE000 <= ord(c) <= 0xF8FF for c in q_txt))

                # 4. Custom user notes & custom tab titles are NEVER overwritten when toggling EN <-> VI
                app.text.delete("1.0", tk.END)
                app.save_now()
                app.rename_tab(0, "Global Sprint")
                app.begin_live_voice_line()
                self.assertIn("Listening", app.get_note_text())
                app.finalize_live_voice_line("July 15 2028 at 2:30 p.m. launch product on ProductHunt")
                self.assertEqual(
                    app.get_note_text(),
                    f"☐ {voicenote.BELL_CHAR} 15/07/2028 • 14:30 — Launch product on ProductHunt",
                )
                self.assertEqual(app.reminder_count_label.cget("text"), "1 reminder")
                app.append_voice_text("write release changelog")
                self.assertIn("☐ Write release changelog", app.get_note_text())

                # Toggle EN -> VI -> EN: custom tab title & custom notes stay 100% intact
                note_snapshot = app.get_note_text()
                app.toggle_language()
                self.assertEqual(app.lang, "vi")
                self.assertEqual(app.tabs[0]["title"], "Global Sprint")
                self.assertEqual(app.get_note_text(), note_snapshot)
                self.assertEqual(app.reminder_count_label.cget("text"), "1 lịch hẹn")

                app.toggle_language()
                self.assertEqual(app.lang, "en")
                self.assertEqual(app.tabs[0]["title"], "Global Sprint")
                self.assertEqual(app.get_note_text(), note_snapshot)
                self.assertEqual(app.reminder_count_label.cget("text"), "1 reminder")

                # 5. Calendar dialog in English + live language switch while open + 0 Taskbar icons
                app.open_calendar_dialog()
                root.update()
                dlg = app._cal_dialog
                self.assertIsNotNone(dlg)
                self.assertEqual(dlg.title(), "Set Reminder")
                self.assertEqual(dlg.submit_btn.cget("text"), "+ Set")
                self.assertEqual(_find_taskbar_eligible_hwnds_for_current_pid(), [])
                dlg.view_year = 2028
                dlg.view_month = 8
                dlg._select_day(20)
                dlg.time_entry.delete(0, tk.END)
                dlg.time_entry.insert(0, "16:00")
                dlg.task_entry.delete(0, tk.END)
                dlg.task_entry.insert(0, "Demo with US customer")
                dlg._submit()
                root.update()
                self.assertEqual(app.reminder_count_label.cget("text"), "2 reminders")

                # 6. Independent Disk Persistence Oracle: save & reload fresh instance -> comes back in English!
                app.save_now()
                with open(storage_path, "r", encoding="utf-8") as f:
                    disk_json = json.load(f)
                self.assertEqual(disk_json["lang"], "en")

                app.shutdown_cleanly()
                app = None

                root2 = tk.Tk()
                root2.withdraw()
                app2 = voicenote.VoiceNoteApp(root2, storage_path=storage_path, enable_tray=False)
                try:
                    self.assertEqual(app2.lang, "en")
                    self.assertEqual(app2.get_speech_locale(), "en-US")
                    self.assertEqual(app2.btn_mic._text, "Speak (F2)")
                    self.assertEqual(app2.reminder_count_label.cget("text"), "2 reminders")
                finally:
                    app2.shutdown_cleanly()
            finally:
                if app is not None:
                    app.shutdown_cleanly()

    def test_runtime_path_resolution_installer_portable_and_readonly_fallback(self):
        """Kiểm thử tách RESOURCE_DIR vs USER_DATA_DIR cho bản .py, bản cài đặt Inno Setup, Portable và fallback chống PermissionError."""
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = os.path.join(tmp, "bundle")
            exe_dir = os.path.join(tmp, "installed_app")
            local_appdata = os.path.join(tmp, "LocalAppData")
            fallback_tmp = os.path.join(tmp, "TempFallback")
            os.makedirs(bundle_dir, exist_ok=True)
            os.makedirs(exe_dir, exist_ok=True)

            # 1. Chế độ chạy trực tiếp mã nguồn .py (giữ nguyên hành vi tại chỗ cho dev)
            dev_paths = voicenote.resolve_runtime_paths(
                is_compiled=False,
                module_file=os.path.join(bundle_dir, "voicenote.py"),
                executable_path=os.path.join(exe_dir, "pythonw.exe"),
                local_appdata=local_appdata,
                env_data_dir="",
                temp_root=fallback_tmp,
            )
            self.assertEqual(os.path.abspath(dev_paths["resource_dir"]), os.path.abspath(bundle_dir))
            self.assertEqual(os.path.abspath(dev_paths["user_data_dir"]), os.path.abspath(bundle_dir))

            # 2. Chế độ bản .exe cài đặt chuẩn Inno Setup (kể cả khi Nuitka __compiled__.containing_dir trỏ ra thư mục cha dist/)
            parent_out_dir = os.path.join(tmp, "dist_parent")
            os.makedirs(parent_out_dir, exist_ok=True)
            with open(os.path.join(bundle_dir, "quotes.json"), "w", encoding="utf-8") as qf:
                qf.write("[]")
            inst_paths = voicenote.resolve_runtime_paths(
                is_compiled=True,
                module_file=os.path.join(bundle_dir, "voicenote.py"),
                executable_path=os.path.join(exe_dir, "VoiceNote.exe"),
                local_appdata=local_appdata,
                env_data_dir="",
                temp_root=fallback_tmp,
                compiled_containing_dir=parent_out_dir,
            )
            expected_appdata_vn = os.path.join(local_appdata, "VoiceNote")
            self.assertEqual(os.path.abspath(inst_paths["resource_dir"]), os.path.abspath(bundle_dir))
            self.assertEqual(os.path.abspath(inst_paths["user_data_dir"]), os.path.abspath(expected_appdata_vn))
            self.assertTrue(os.path.isdir(expected_appdata_vn))

            # 3. Chế độ Portable (có file portable.flag cạnh VoiceNote.exe) -> lưu vào <exe_dir>\data
            portable_flag = os.path.join(exe_dir, "portable.flag")
            with open(portable_flag, "w", encoding="utf-8") as f:
                f.write("portable\n")
            port_paths = voicenote.resolve_runtime_paths(
                is_compiled=True,
                module_file=os.path.join(bundle_dir, "voicenote.py"),
                executable_path=os.path.join(exe_dir, "VoiceNote.exe"),
                local_appdata=local_appdata,
                env_data_dir="",
                temp_root=fallback_tmp,
            )
            expected_port_data = os.path.join(exe_dir, "data")
            self.assertEqual(os.path.abspath(port_paths["user_data_dir"]), os.path.abspath(expected_port_data))
            self.assertTrue(os.path.isdir(expected_port_data))

            # 4. Biến môi trường VOICENOTE_DATA_DIR ưu tiên cao nhất
            override_dir = os.path.join(tmp, "CustomEnvData")
            env_paths = voicenote.resolve_runtime_paths(
                is_compiled=True,
                module_file=os.path.join(bundle_dir, "voicenote.py"),
                executable_path=os.path.join(exe_dir, "VoiceNote.exe"),
                local_appdata=local_appdata,
                env_data_dir=override_dir,
                temp_root=fallback_tmp,
            )
            self.assertEqual(os.path.abspath(env_paths["user_data_dir"]), os.path.abspath(override_dir))
            self.assertTrue(os.path.isdir(override_dir))

            # 5. Ca phản ví dụ: thư mục ưu tiên và LocalAppData đều bị khóa ghi (parent là file thường) -> tự lùi về temp_root không crash
            os.remove(portable_flag)
            blocker_file = os.path.join(tmp, "locked_parent_file")
            with open(blocker_file, "w", encoding="utf-8") as f:
                f.write("not a directory")
            safe_paths = voicenote.resolve_runtime_paths(
                is_compiled=True,
                module_file=os.path.join(bundle_dir, "voicenote.py"),
                executable_path=os.path.join(exe_dir, "VoiceNote.exe"),
                local_appdata=blocker_file,
                env_data_dir=os.path.join(blocker_file, "SubDir"),
                temp_root=fallback_tmp,
            )
            self.assertEqual(
                os.path.abspath(safe_paths["user_data_dir"]),
                os.path.abspath(os.path.join(fallback_tmp, "VoiceNote")),
            )
            self.assertTrue(os.path.isdir(safe_paths["user_data_dir"]))

    def test_self_test_gate_and_installer_graceful_quit_ipc(self):
        """Kiểm thử cổng --self-test (Tkinter + Assets + FLAC encoder + Disk I/O) và tín hiệu đóng êm WM_APP_SHUTDOWN_APP cho Inno Setup."""
        with tempfile.TemporaryDirectory() as tmp:
            report_path = os.path.join(tmp, "self_test_report.json")
            rc = voicenote.run_self_test(report_path=report_path)
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(report_path))
            with open(report_path, "r", encoding="utf-8") as f:
                rep = json.load(f)
            self.assertTrue(rep.get("ok"))
            self.assertEqual(rep.get("version"), voicenote.APP_VERSION)
            self.assertGreaterEqual(rep.get("quotes_count", 0), 40)
            self.assertEqual(rep.get("assets_loaded"), 9)
            self.assertEqual(rep.get("flac_magic"), "fLaC")
            self.assertGreater(rep.get("flac_bytes", 0), 32)
            self.assertTrue(rep.get("notes_saved"))

        # Kiểm chứng tín hiệu IPC WM_APP_SHUTDOWN_APP từ bộ cài Inno Setup gọi thẳng on_quit_callback
        quit_calls = []
        tray = voicenote.Win32TrayNotifier(
            icon_path=voicenote.ICON_PATH,
            on_open_callback=lambda: None,
            on_quit_callback=lambda: quit_calls.append("quit"),
        )
        res = tray._wnd_proc(0, voicenote.WM_APP_SHUTDOWN_APP, 0, 0)
        self.assertEqual(res, 0)
        self.assertEqual(quit_calls, ["quit"])

    def test_windowless_nuitka_invalid_std_handle_flac_encoding(self):
        """Phòng vệ lỗi thực tế Nuitka --windows-console-mode=disable gán STD_ERROR_HANDLE = -2 gây [WinError 6] khi gọi flac-win32.exe."""
        import subprocess as _sp
        import speech_recognition as _sr

        orig_get_std = _sp._winapi.GetStdHandle
        try:
            _sp._winapi.GetStdHandle = lambda _h: 0xFFFFFFFE
            flac_bytes = _sr.AudioData(b"\x00\x00" * 1600, voicenote.SAMPLE_RATE, voicenote.SAMPLE_WIDTH).get_flac_data()
            self.assertTrue(flac_bytes.startswith(b"fLaC"))
            self.assertGreater(len(flac_bytes), 32)
        finally:
            _sp._winapi.GetStdHandle = orig_get_std

    def test_packaging_script_covers_speech_recognition_runtime_data_files(self):
        """Khóa cổng chống thiếu speech_recognition/version.txt (đọc ngay lúc import) và flac-win32.exe trong scripts/build_release.ps1."""
        script_path = os.path.join(voicenote.RESOURCE_DIR, "scripts", "build_release.ps1")
        self.assertTrue(os.path.isfile(script_path))
        with open(script_path, "r", encoding="utf-8") as f:
            ps_src = f.read()
        self.assertIn("version.txt", ps_src)
        self.assertIn("speech_recognition/version.txt", ps_src)
        self.assertIn("flac-win32.exe", ps_src)
        self.assertIn("pocketsphinx-data", ps_src)

    def test_windows_autostart_command_builder_source_vs_compiled_and_stale_target_detection(self):
        """Kiểm thử sinh lệnh HKCU Run cho cả mã nguồn .py (ưu tiên pythonw.exe, bọc ngoặc kép khoảng trắng) và .exe Nuitka + nhận diện đường dẫn cũ."""
        # 1. Chế độ mã nguồn .py khởi chạy từ python.exe -> phải tự chuyển sang pythonw.exe cùng thư mục để không hiện cửa sổ đen khi mở máy
        py_dir = r"C:\Program Files\Python 311"
        py_exe = os.path.join(py_dir, "python.exe")
        pyw_exe = os.path.join(py_dir, "pythonw.exe")
        script_path = r"G:\My Projects\VoiceNote\voicenote.py"

        cmd_src = voicenote.build_autostart_command(
            is_compiled=False,
            executable_path=py_exe,
            module_file=script_path,
            isfile_fn=lambda p: os.path.normcase(p) == os.path.normcase(pyw_exe),
        )
        self.assertEqual(cmd_src, f'"{os.path.abspath(pyw_exe)}" "{os.path.abspath(script_path)}"')

        # Fallback về python.exe nếu máy không có pythonw.exe
        cmd_src_fallback = voicenote.build_autostart_command(
            is_compiled=False,
            executable_path=py_exe,
            module_file=script_path,
            isfile_fn=lambda _p: False,
        )
        self.assertEqual(cmd_src_fallback, f'"{os.path.abspath(py_exe)}" "{os.path.abspath(script_path)}"')

        # 2. Chế độ biên dịch Nuitka .exe -> khớp 1-1 định dạng ValueData của Inno Setup (installer/voicenote.iss)
        compiled_exe = r"C:\Users\Minh Ti\AppData\Local\Programs\VoiceNote\VoiceNote.exe"
        cmd_exe = voicenote.build_autostart_command(
            is_compiled=True,
            executable_path=compiled_exe,
            module_file=script_path,
        )
        self.assertEqual(cmd_exe, f'"{os.path.abspath(compiled_exe)}"')

        # 3. Kiểm thử bất biến chữ hoa/thường Windows, cờ phụ (--minimized), và ca phản ví dụ (thư mục Portable bị dời chỗ)
        self.assertTrue(
            voicenote._autostart_command_matches_current_target(
                cmd_exe.lower(),
                is_compiled=True,
                executable_path=compiled_exe,
            )
        )
        self.assertTrue(
            voicenote._autostart_command_matches_current_target(
                f'"{os.path.abspath(compiled_exe)}" --minimized',
                is_compiled=True,
                executable_path=compiled_exe,
            )
        )
        self.assertFalse(
            voicenote._autostart_command_matches_current_target(
                r'"D:\OldUSB\VoiceNote\VoiceNote.exe"',
                is_compiled=True,
                executable_path=compiled_exe,
            )
        )
        self.assertTrue(
            voicenote._autostart_command_matches_current_target(
                cmd_src.upper(),
                is_compiled=False,
                executable_path=py_exe,
                module_file=script_path,
            )
        )
        self.assertFalse(
            voicenote._autostart_command_matches_current_target(
                f'"{os.path.abspath(pyw_exe)}" "D:\\OtherFolder\\voicenote.py"',
                is_compiled=False,
                executable_path=py_exe,
                module_file=script_path,
            )
        )
        self.assertFalse(
            voicenote._autostart_command_matches_current_target(
                "",
                is_compiled=True,
                executable_path=compiled_exe,
            )
        )

    def test_windows_autostart_registry_roundtrip_ui_toggle_and_system32_cwd_boot(self):
        """Oracle độc lập đọc trực tiếp HKCU trên khóa tạm cô lập + kiểm thử bật/tắt từ VoiceNoteApp/Tray + chạy từ CWD C:\\Windows\\System32."""
        test_subkey = rf"Software\MinhtiLab_VoiceNote_UnitTest_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        try:
            # 1. Ban đầu chưa có khóa -> is_autostart_enabled == False, tắt lần nữa vẫn idempotent == True
            self.assertFalse(voicenote.is_autostart_enabled(reg_subkey=test_subkey))
            self.assertTrue(voicenote.set_autostart_enabled(False, reg_subkey=test_subkey))

            # 2. Bật tự khởi động -> đọc chéo độc lập bằng winreg.OpenKey + QueryValueEx (không tin hàm tự khai)
            self.assertTrue(voicenote.set_autostart_enabled(True, reg_subkey=test_subkey))
            self.assertTrue(voicenote.is_autostart_enabled(reg_subkey=test_subkey))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_READ) as k_oracle:
                raw_val, raw_type = winreg.QueryValueEx(k_oracle, voicenote.AUTOSTART_REG_VALUE_NAME)
            self.assertEqual(raw_type, winreg.REG_SZ)
            self.assertIn(os.path.basename(voicenote.__file__).lower(), raw_val.lower())

            # 3. Ghi giả lập đường dẫn cũ khác thư mục vào Registry -> is_autostart_enabled phải báo False, bấm toggle sẽ ghi đè lại đường dẫn chuẩn
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_SET_VALUE) as k_stale:
                winreg.SetValueEx(k_stale, voicenote.AUTOSTART_REG_VALUE_NAME, 0, winreg.REG_SZ, r'"D:\MovedAway\VoiceNote.exe"')
            self.assertFalse(voicenote.is_autostart_enabled(reg_subkey=test_subkey))

            with tempfile.TemporaryDirectory() as tmpdir:
                storage_path = os.path.join(tmpdir, "autostart_ui_state.json")
                root = tk.Tk()
                root.withdraw()
                app = None
                try:
                    app = voicenote.VoiceNoteApp(
                        root,
                        storage_path=storage_path,
                        enable_tray=False,
                        autostart_reg_subkey=test_subkey,
                    )
                    self.assertFalse(app.is_autostart_active())

                    # Bật từ UI -> cập nhật lại đường dẫn thật vào HKCU + thông báo song ngữ chuẩn BMP
                    self.assertTrue(app.toggle_autostart())
                    self.assertTrue(app.is_autostart_active())
                    self.assertIn("Windows", app.status_bar.cget("text"))
                    self.assertTrue(all(ord(c) <= 0xFFFF for c in app.status_bar.cget("text")))

                    # Kiểm tra menu khay hệ thống (Win32TrayNotifier) gắn đúng cờ MF_CHECKED cho ID_TRAY_AUTOSTART
                    tray = voicenote.Win32TrayNotifier(
                        icon_path=voicenote.ICON_PATH,
                        on_open_callback=lambda: None,
                        on_quit_callback=lambda: None,
                        on_autostart_callback=app.toggle_autostart,
                        is_autostart_getter=app.is_autostart_active,
                        lang="en",
                    )
                    specs_on = tray._build_menu_specs()
                    auto_items_on = [it for it in specs_on if it[1] == voicenote.ID_TRAY_AUTOSTART]
                    self.assertEqual(len(auto_items_on), 1)
                    self.assertTrue(bool(auto_items_on[0][0] & voicenote.MF_CHECKED))
                    self.assertEqual(auto_items_on[0][2], "Start with Windows")

                    # Đổi sang EN và tắt tự khởi động -> xóa sạch Value khỏi Registry
                    app.set_language("en", announce=False)
                    self.assertTrue(app.set_autostart(False))
                    self.assertFalse(app.is_autostart_active())
                    specs_off = tray._build_menu_specs()
                    auto_items_off = [it for it in specs_off if it[1] == voicenote.ID_TRAY_AUTOSTART]
                    self.assertFalse(bool(auto_items_off[0][0] & voicenote.MF_CHECKED))

                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_READ) as k_check:
                        with self.assertRaises(FileNotFoundError):
                            winreg.QueryValueEx(k_check, voicenote.AUTOSTART_REG_VALUE_NAME)
                finally:
                    if app is not None:
                        app.shutdown_cleanly()
                    elif root.winfo_exists():
                        root.destroy()

            # 4. Kiểm chứng chạy VoiceNote --self-test khi Windows khởi động với CWD = C:\Windows\System32
            sys32_dir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
            if os.path.isdir(sys32_dir):
                with tempfile.TemporaryDirectory() as boot_tmp:
                    rep_file = os.path.join(boot_tmp, "boot_cwd_report.json")
                    env_copy = dict(os.environ)
                    env_copy["VOICENOTE_DATA_DIR"] = os.path.join(boot_tmp, "data")
                    proc = subprocess.run(
                        [sys.executable, os.path.abspath(voicenote.__file__), "--self-test", "--self-test-out", rep_file],
                        cwd=sys32_dir,
                        env=env_copy,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(proc.returncode, 0, msg=f"Boot from System32 failed: {proc.stderr}")
                    with open(rep_file, "r", encoding="utf-8") as rf:
                        boot_rep = json.load(rf)
                    self.assertTrue(boot_rep.get("ok"))
        finally:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_ALL_ACCESS) as k_cleanup:
                    try:
                        winreg.DeleteValue(k_cleanup, "VoiceNote")
                    except FileNotFoundError:
                        pass
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_subkey)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
