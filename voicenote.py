# -*- coding: utf-8 -*-
"""
VoiceNote V2 — Ứng dụng Ghi chú Giọng nói Tiếng Việt, Lịch Hẹn & Lời Thánh Nhân siêu nhẹ cho Windows 10.
Kiến trúc: Win32 GDI (Tkinter) + WinMM waveIn (ctypes) + Shell_NotifyIconW + Streaming Google Speech (vi-VN).
Tiêu thụ: ~26 MB RAM, 0.0% CPU khi nghỉ, 0.0% GPU rời.
"""

from array import array
import base64
import calendar
import ctypes
from ctypes import wintypes
from datetime import date, datetime, timedelta
import io
import json
import logging
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox
import wave
import zlib

try:
    import winreg
except ImportError:
    winreg = None

import speech_recognition as sr

APP_VERSION = "2.2.0"
AUTOSTART_REG_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_REG_VALUE_NAME = "VoiceNote"


def is_compiled_binary():
    """Phát hiện đang chạy từ bản biên dịch Nuitka (__compiled__) hoặc frozen (.exe)."""
    return bool("__compiled__" in globals() or getattr(sys, "frozen", False))


def _ensure_writable_dir(candidates):
    """Chọn thư mục đầu tiên tạo được và ghi thử thành công để chống PermissionError (VD: Program Files)."""
    probe_name = f".vn_write_probe_{os.getpid()}_{threading.get_ident()}.tmp"
    for raw_dir in candidates:
        if not raw_dir:
            continue
        cand = os.path.abspath(raw_dir)
        probe_path = os.path.join(cand, probe_name)
        try:
            os.makedirs(cand, exist_ok=True)
            with open(probe_path, "wb") as f:
                f.write(b"ok")
            os.remove(probe_path)
            return cand
        except OSError:
            try:
                if os.path.exists(probe_path):
                    os.remove(probe_path)
            except OSError:
                pass
    return os.path.abspath(candidates[-1])


def resolve_runtime_paths(
    is_compiled=None,
    module_file=None,
    executable_path=None,
    local_appdata=None,
    env_data_dir=None,
    temp_root=None,
    meipass_dir=None,
    compiled_containing_dir=None,
):
    """Tách biệt thư mục tài nguyên tĩnh (RESOURCE_DIR) và thư mục dữ liệu người dùng (USER_DATA_DIR)."""
    if is_compiled is None:
        is_compiled = is_compiled_binary()
    mod_path = os.path.abspath(module_file or __file__)
    mod_dir = os.path.dirname(mod_path)
    exe_path = os.path.abspath(executable_path or sys.executable or mod_path)
    exe_dir = os.path.dirname(exe_path)
    compiled_obj = globals().get("__compiled__")
    comp_dir = (
        compiled_containing_dir
        if compiled_containing_dir is not None
        else (getattr(compiled_obj, "containing_dir", None) if is_compiled else None)
    )
    mei = meipass_dir if meipass_dir is not None else getattr(sys, "_MEIPASS", None)

    resource_dir = os.path.abspath(mei) if mei else mod_dir
    if is_compiled and not mei:
        for res_cand in (mod_dir, exe_dir, comp_dir):
            if res_cand and os.path.isfile(os.path.join(os.path.abspath(res_cand), "quotes.json")):
                resource_dir = os.path.abspath(res_cand)
                break

    raw_env = os.environ.get("VOICENOTE_DATA_DIR", "") if env_data_dir is None else str(env_data_dir)
    raw_env = raw_env.strip()
    raw_local_appdata = (
        os.environ.get("LOCALAPPDATA", "") if local_appdata is None else str(local_appdata)
    ).strip()
    if not raw_local_appdata:
        raw_local_appdata = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    appdata_vn = os.path.join(raw_local_appdata, "VoiceNote")
    tmp_base = os.path.abspath(temp_root or tempfile.gettempdir())
    temp_vn = os.path.join(tmp_base, "VoiceNote")

    candidates = []
    if raw_env:
        candidates.append(os.path.abspath(raw_env))
    if is_compiled:
        if os.path.isfile(os.path.join(exe_dir, "portable.flag")):
            candidates.append(os.path.join(exe_dir, "data"))
        candidates.append(appdata_vn)
    else:
        candidates.append(resource_dir)
        candidates.append(appdata_vn)
    candidates.append(temp_vn)

    user_data_dir = _ensure_writable_dir(candidates)
    return {
        "is_compiled": bool(is_compiled),
        "resource_dir": resource_dir,
        "user_data_dir": user_data_dir,
        "exe_dir": exe_dir,
    }


_RUNTIME_PATHS = resolve_runtime_paths()
RESOURCE_DIR = _RUNTIME_PATHS["resource_dir"]
USER_DATA_DIR = _RUNTIME_PATHS["user_data_dir"]
APP_DIR = RESOURCE_DIR
DEFAULT_STORAGE_PATH = os.path.join(USER_DATA_DIR, "notes_data.json")
PLAIN_TEXT_MIRROR_PATH = os.path.join(USER_DATA_DIR, "notes.txt")
QUOTES_PATH = os.path.join(RESOURCE_DIR, "quotes.json")
ASSETS_DIR = os.path.join(RESOURCE_DIR, "assets")
ICON_PATH = os.path.join(RESOURCE_DIR, "voicenote.ico")
LOG_PATH = os.path.join(USER_DATA_DIR, "voicenote.log")


def _sanitize_win32_std_handles():
    """Khử handle giả (-2 / 0xFFFFFFFE) của Nuitka --windows-console-mode=disable tránh nổ [WinError 6] trong subprocess."""
    if sys.platform != "win32":
        return
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.argtypes = [wintypes.DWORD]
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
        k32.SetStdHandle.restype = wintypes.BOOL
        k32.GetCurrentProcess.argtypes = []
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.DuplicateHandle.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        k32.DuplicateHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        cur_proc = k32.GetCurrentProcess()
        for std_id in (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4):  # STD_INPUT, STD_OUTPUT, STD_ERROR
            h = k32.GetStdHandle(std_id)
            if not h:
                continue
            dup = wintypes.HANDLE()
            ok = k32.DuplicateHandle(cur_proc, h, cur_proc, ctypes.byref(dup), 0, False, 2)
            if ok:
                if dup:
                    k32.CloseHandle(dup)
            else:
                k32.SetStdHandle(std_id, None)
    except Exception:
        pass


def _resolve_bundled_flac_converter():
    """Tìm flac-win32.exe ưu tiên trong thư mục đóng gói Nuitka trước khi fallback về speech_recognition."""
    if sys.platform == "win32":
        for cand in (
            os.path.join(RESOURCE_DIR, "speech_recognition", "flac-win32.exe"),
            os.path.join(RESOURCE_DIR, "flac-win32.exe"),
        ):
            if os.path.isfile(cand):
                return cand
    sr_audio = getattr(sr, "audio", None)
    if sr_audio is not None and hasattr(sr_audio, "get_flac_converter"):
        return sr_audio.get_flac_converter()
    return sr.get_flac_converter()


def _windowless_get_flac_data(self, convert_rate=None, convert_width=None):
    """Bọc AudioData.get_flac_data truyền tường minh stderr=DEVNULL để chạy an toàn 100% trong .exe không có console."""
    if convert_width is not None and (convert_width % 1 != 0 or not (1 <= convert_width <= 3)):
        raise ValueError("Sample width to convert to must be between 1 and 3 inclusive")
    if self.sample_width > 3 and convert_width is None:
        convert_width = 3

    wav_data = self.get_wav_data(convert_rate, convert_width)
    flac_converter = _resolve_bundled_flac_converter()
    if os.name == "nt":
        startup_info = subprocess.STARTUPINFO()
        startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup_info.wShowWindow = subprocess.SW_HIDE
    else:
        startup_info = None
    process = subprocess.Popen(
        [flac_converter, "--stdout", "--totally-silent", "--best", "-"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        startupinfo=startup_info,
    )
    flac_data, _ = process.communicate(wav_data)
    return flac_data


_sanitize_win32_std_handles()
sr.AudioData.get_flac_data = _windowless_get_flac_data

WINDOW_TITLE = "VoiceNote — Ghi chú"
WINDOW_TITLE_EN = "VoiceNote — Sticky Notes"
TRAY_IPC_WINDOW_TITLE = "VoiceNote_TrayIPC_v2"
MUTEX_NAME = "Local\\VoiceNoteStickySingleton_v1"
APP_USER_MODEL_ID = "Elina.VoiceNote.Sticky.v2"

SUPPORTED_LANGS = ("vi", "en")
SPEECH_LOCALE_BY_LANG = {"vi": "vi-VN", "en": "en-US"}


def normalize_lang(lang_code):
    """Chuẩn hóa mã ngôn ngữ giao diện & nhận diện giọng nói ('vi' hoặc 'en')."""
    if str(lang_code or "").strip().lower().startswith("en"):
        return "en"
    return "vi"


UI_TEXT = {
    "vi": {
        "window_title": WINDOW_TITLE,
        "tray_tip": "VoiceNote — Ghi chú & Lịch hẹn",
        "tray_hide": "Ẩn ghi chú xuống khay",
        "tray_open": "Mở ghi chú VoiceNote",
        "tray_mic": "Nói ghi chú mới (F2)",
        "tray_cal": "Đặt lịch hẹn mới...",
        "tray_lang_switch": "Switch to English (EN)",
        "tray_autostart": "Khởi động cùng Windows",
        "menu_topmost": "Ghim luôn nổi trên cùng",
        "tray_quit": "Thoát hẳn VoiceNote (Ctrl+Q)",
        "status_autostart_on": "✓ Đã bật tự khởi động cùng Windows",
        "status_autostart_off": "Đã tắt tự khởi động cùng Windows",
        "err_autostart": "⚠️ Không đổi được cài đặt khởi động cùng Windows",
        "btn_mic_idle": "Nói (F2)",
        "btn_mic_rec": "Chốt (F2)",
        "btn_mic_saving": "Đang chốt…",
        "btn_task": "Việc",
        "btn_clean": "Dọn",
        "btn_cal": "Hẹn",
        "shaded_done": "{done}/{total} xong",
        "shaded_notes": "Ghi chú",
        "tab_default_main": "Việc chính",
        "tab_new_prefix": "Khu {n}",
        "tab_max_limit": "Tối đa 8 khu nhiệm vụ để thanh Tab luôn gọn",
        "tab_menu_rename": "Đổi tên khu nhiệm vụ…",
        "tab_menu_delete": "Xóa khu nhiệm vụ này",
        "tab_del_title": "Xóa khu nhiệm vụ",
        "tab_del_ask": "Xóa khu «{title}»?",
        "mic_default": "Mặc định",
        "status_idle": "{mic} • F2 để nói",
        "status_mic_single": "Micro: {mic}",
        "status_mic_switched": "Đã chuyển sang: {mic}",
        "status_lang_switched": "✓ Ngôn ngữ: Tiếng Việt • Giọng nói vi-VN (F2)",
        "status_finish_rec_first": "⚠️ Hãy chốt câu đang thu trước khi đổi ngôn ngữ",
        "live_listening": "Đang nghe…",
        "status_recording": "● Đang nghe ({sec:02d}s) {meter} • F2 chốt",
        "status_transcribing": "⏳ Đang chốt câu tiếng Việt...",
        "err_mic_open": "Không mở được Micro (mã lỗi WinMM: {code})",
        "err_mic_start": "Không thể bắt đầu thu âm (mã lỗi: {code})",
        "err_mic_exc": "Lỗi thu âm: {exc}",
        "err_too_short": "⚠️ Đoạn thu quá ngắn, anh nói dài hơn chút nhé",
        "err_silent": "⚠️ Không thấy tín hiệu âm thanh (kiểm tra Mic)",
        "ok_voice_saved": "✅ Đã chốt ghi chú mới!",
        "err_unclear": "⚠️ Chưa nghe rõ chữ, anh thử nói lại nhé",
        "err_network": "⚠️ Lỗi mạng khi dịch giọng nói",
        "err_generic": "⚠️ Lỗi: {exc}",
        "ok_rem_updated": "✅ Đã hẹn lịch {date} lúc {time}",
        "ok_rem_set": "✅ Đã đặt hẹn {date} • {time}",
        "alarm_due_status": "⏰ ĐẾN HẸN: {body}",
        "alarm_balloon_title": "⏰ Nhắc hẹn VoiceNote",
        "ok_deleted_item": "✅ Đã xóa mục ghi chú",
        "ok_swept_one": "✓ Đã dọn 1 mục hoàn thành",
        "ok_swept_many": "✓ Đã dọn {n} mục hoàn thành",
        "status_none_to_sweep": "Chưa có mục ☑ nào cần dọn",
        "cal_title": "Lịch Hẹn Nhắc",
        "cal_date_time": "Ngày & Giờ:",
        "cal_save": "Lưu hẹn",
        "cal_add": "+ Đặt hẹn",
        "cal_default_task": "Việc hẹn nhắc",
    },
    "en": {
        "window_title": WINDOW_TITLE_EN,
        "tray_tip": "VoiceNote — Voice Sticky Notes & Reminders",
        "tray_hide": "Hide notes to tray",
        "tray_open": "Open VoiceNote",
        "tray_mic": "Voice dictate note (F2)",
        "tray_cal": "Set new reminder...",
        "tray_lang_switch": "Chuyển sang Tiếng Việt (VI)",
        "tray_autostart": "Start with Windows",
        "menu_topmost": "Always on top",
        "tray_quit": "Quit VoiceNote (Ctrl+Q)",
        "status_autostart_on": "✓ Enabled Start with Windows",
        "status_autostart_off": "Disabled Start with Windows",
        "err_autostart": "⚠️ Could not update Windows startup setting",
        "btn_mic_idle": "Speak (F2)",
        "btn_mic_rec": "Stop (F2)",
        "btn_mic_saving": "Saving…",
        "btn_task": "Task",
        "btn_clean": "Clean",
        "btn_cal": "Remind",
        "shaded_done": "{done}/{total} done",
        "shaded_notes": "Notes",
        "tab_default_main": "Main",
        "tab_new_prefix": "Tab {n}",
        "tab_max_limit": "Max 8 tabs to keep the tab bar compact",
        "tab_menu_rename": "Rename tab…",
        "tab_menu_delete": "Delete this tab",
        "tab_del_title": "Delete Tab",
        "tab_del_ask": "Delete tab «{title}»?",
        "mic_default": "Default",
        "status_idle": "{mic} • F2 to speak",
        "status_mic_single": "Mic: {mic}",
        "status_mic_switched": "Switched mic: {mic}",
        "status_lang_switched": "✓ Language: English • Voice en-US (F2)",
        "status_finish_rec_first": "⚠️ Finish recording before switching language",
        "live_listening": "Listening…",
        "status_recording": "● Listening ({sec:02d}s) {meter} • F2 stop",
        "status_transcribing": "⏳ Transcribing English...",
        "err_mic_open": "Cannot open microphone (WinMM error: {code})",
        "err_mic_start": "Cannot start recording (error: {code})",
        "err_mic_exc": "Recording error: {exc}",
        "err_too_short": "⚠️ Recording too short, please speak a bit longer",
        "err_silent": "⚠️ No audio signal detected (check Mic)",
        "ok_voice_saved": "✅ Voice note saved!",
        "err_unclear": "⚠️ Could not catch that, please try again",
        "err_network": "⚠️ Network error during speech recognition",
        "err_generic": "⚠️ Error: {exc}",
        "ok_rem_updated": "✅ Updated reminder {date} at {time}",
        "ok_rem_set": "✅ Reminder set for {date} • {time}",
        "alarm_due_status": "⏰ REMINDER DUE: {body}",
        "alarm_balloon_title": "⏰ VoiceNote Reminder",
        "ok_deleted_item": "✅ Deleted note item",
        "ok_swept_one": "✓ Swept 1 completed item",
        "ok_swept_many": "✓ Swept {n} completed items",
        "status_none_to_sweep": "No completed ☑ items to sweep",
        "cal_title": "Set Reminder",
        "cal_date_time": "Date & Time:",
        "cal_save": "Save",
        "cal_add": "+ Set",
        "cal_default_task": "Scheduled reminder",
    },
}


def tr(lang_code, key, **kwargs):
    """Lấy chuỗi giao diện theo ngôn ngữ ('vi' hoặc 'en') an toàn 100% BMP."""
    lg = normalize_lang(lang_code)
    template = UI_TEXT.get(lg, UI_TEXT["vi"]).get(key, UI_TEXT["vi"].get(key, key))
    return template.format(**kwargs) if kwargs else template


def format_reminder_count_text(count, lang_code="vi"):
    if normalize_lang(lang_code) == "en":
        return "1 reminder" if count == 1 else f"{count} reminders"
    return f"{count} lịch hẹn"

# Toàn bộ icon ký tự trong tk.Text & nút bấm đều nằm trong mặt phẳng BMP 16-bit (<= U+FFFF)
# của font hệ thống Windows 10 "Segoe MDL2 Assets" để không bao giờ vỡ surrogate trên Tcl/Tk 8.6.
MIC_CHAR = "\ue720"       # Vector Microphone
STOP_CHAR = "\ue71a"      # Vector Stop Square
SWEEP_CHAR = "\ue75c"     # Vector Sweep / Erase
CAL_CHAR = "\ue787"       # Vector Calendar
BELL_CHAR = "\uea8f"      # Vector Ringer / Alarm Bell
PIN_CHAR = "\ue718"       # Vector Pin
REFRESH_CHAR = "\ue72c"   # Vector Refresh
TRASH_CHAR = "\ue74d"     # Vector Trash Can

LEGACY_ASTRAL_TRASH = "\U0001f5d1"
LEGACY_ASTRAL_BELL = "\U0001f514"
TRASH_SUFFIX = f"  {TRASH_CHAR}"
LIVE_PREFIX_CHAR = "●"

WM_APP_SHOW_MAIN = 0x8000 + 42
WM_APP_QUIT_TRAY = 0x8000 + 43
WM_APP_SHUTDOWN_APP = 0x8000 + 44
CORNER_RADIUS = 14

try:
    logging.basicConfig(
        filename=LOG_PATH,
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(message)s",
        encoding="utf-8",
    )
except OSError:
    logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("voicenote")


# ============================================================================
# 0B. WINDOWS STARTUP REGISTRY INTEGRATION (HKCU\...\CurrentVersion\Run)
# ============================================================================
def build_autostart_command(
    is_compiled=None,
    executable_path=None,
    module_file=None,
    isfile_fn=os.path.isfile,
):
    """Sinh câu lệnh khởi động cùng Windows chuẩn xác cho cả bản .py (pythonw.exe) lẫn bản Nuitka .exe."""
    if is_compiled is None:
        is_compiled = is_compiled_binary()
    mod_abs = os.path.abspath(module_file or __file__)
    exe_abs = os.path.abspath(executable_path or sys.executable or mod_abs)
    if is_compiled:
        return f'"{exe_abs}"'
    cand_pythonw = os.path.join(os.path.dirname(exe_abs), "pythonw.exe")
    if os.path.basename(exe_abs).lower() != "pythonw.exe" and isfile_fn(cand_pythonw):
        runner = os.path.abspath(cand_pythonw)
    else:
        runner = exe_abs
    return f'"{runner}" "{mod_abs}"'


def _split_win32_cmdline_tokens(cmd_str):
    """Tách đối số dòng lệnh Windows giữ nguyên dấu gạch chéo ngược '\\' và khoảng trắng trong dấu ngoặc kép."""
    if not cmd_str or not isinstance(cmd_str, str):
        return []
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in re.finditer(r'"([^"]+)"|(\S+)', cmd_str.strip())]


def _autostart_command_matches_current_target(
    reg_cmd,
    is_compiled=None,
    executable_path=None,
    module_file=None,
):
    """Kiểm tra giá trị Registry hiện tại có trỏ đúng vào đúng bản VoiceNote đang chạy không (tránh báo ảo khi dời thư mục)."""
    if not reg_cmd or not isinstance(reg_cmd, str) or not reg_cmd.strip():
        return False
    if is_compiled is None:
        is_compiled = is_compiled_binary()
    raw_stripped = reg_cmd.strip()
    tokens = _split_win32_cmdline_tokens(raw_stripped)
    if not tokens:
        return False

    if is_compiled:
        target_exe = os.path.normcase(os.path.normpath(os.path.abspath(executable_path or sys.executable)))
        unquoted_whole = os.path.normcase(os.path.normpath(raw_stripped.strip('"')))
        first_tok = os.path.normcase(os.path.normpath(tokens[0]))
        return first_tok == target_exe or unquoted_whole == target_exe

    target_mod = os.path.normcase(os.path.normpath(os.path.abspath(module_file or __file__)))
    if len(tokens) < 2:
        return False
    runner_base = os.path.basename(tokens[0]).lower()
    if runner_base not in ("pythonw.exe", "python.exe", "pyw.exe", "py.exe"):
        return False
    return any(os.path.normcase(os.path.normpath(tok)) == target_mod for tok in tokens[1:])


def get_autostart_registry_value(
    reg_root=None,
    reg_subkey=AUTOSTART_REG_SUBKEY,
    value_name=AUTOSTART_REG_VALUE_NAME,
):
    """Đọc giá trị lệnh khởi động VoiceNote từ HKCU Run (trả về None nếu chưa đăng ký)."""
    if sys.platform != "win32" or winreg is None:
        return None
    root_key = winreg.HKEY_CURRENT_USER if reg_root is None else reg_root
    try:
        with winreg.OpenKey(root_key, reg_subkey, 0, winreg.KEY_READ) as key_handle:
            val, reg_type = winreg.QueryValueEx(key_handle, value_name)
        if reg_type in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(val, str):
            return val
        return None
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("Không đọc được khóa khởi động Windows (%s): %s", reg_subkey, exc)
        return None


def is_autostart_enabled(
    reg_root=None,
    reg_subkey=AUTOSTART_REG_SUBKEY,
    value_name=AUTOSTART_REG_VALUE_NAME,
    is_compiled=None,
    executable_path=None,
    module_file=None,
):
    """Kiểm tra VoiceNote hiện hành đã được đăng ký tự khởi động cùng Windows chưa."""
    reg_val = get_autostart_registry_value(
        reg_root=reg_root,
        reg_subkey=reg_subkey,
        value_name=value_name,
    )
    return _autostart_command_matches_current_target(
        reg_val,
        is_compiled=is_compiled,
        executable_path=executable_path,
        module_file=module_file,
    )


def set_autostart_enabled(
    enabled,
    reg_root=None,
    reg_subkey=AUTOSTART_REG_SUBKEY,
    value_name=AUTOSTART_REG_VALUE_NAME,
    is_compiled=None,
    executable_path=None,
    module_file=None,
    isfile_fn=os.path.isfile,
):
    """Bật hoặc tắt tự khởi động cùng Windows trong HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run."""
    if sys.platform != "win32" or winreg is None:
        return False
    root_key = winreg.HKEY_CURRENT_USER if reg_root is None else reg_root
    if enabled:
        cmd = build_autostart_command(
            is_compiled=is_compiled,
            executable_path=executable_path,
            module_file=module_file,
            isfile_fn=isfile_fn,
        )
        try:
            with winreg.CreateKeyEx(root_key, reg_subkey, 0, winreg.KEY_SET_VALUE) as key_handle:
                winreg.SetValueEx(key_handle, value_name, 0, winreg.REG_SZ, cmd)
            return True
        except OSError as exc:
            logger.warning("Không ghi được khóa khởi động Windows (%s): %s", reg_subkey, exc)
            return False

    try:
        with winreg.OpenKey(root_key, reg_subkey, 0, winreg.KEY_SET_VALUE) as key_handle:
            winreg.DeleteValue(key_handle, value_name)
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        logger.warning("Không xóa được khóa khởi động Windows (%s): %s", reg_subkey, exc)
        return False

# ============================================================================
# 1. WIN32 AUDIO CAPTURE (winmm.dll — ZERO PyAudio / ZERO NumPy bloat)
# ============================================================================
WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1
CALLBACK_NULL = 0x00000000
WHDR_DONE = 0x00000001
WHDR_PREPARED = 0x00000002
MMSYSERR_NOERROR = 0
SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2  # 16-bit signed PCM
CHANNELS = 1
MAX_RECORD_SECONDS = 60

VIRTUAL_MIC_KEYWORDS = ("deskin", "virtual", "stereo mix", "vb-audio", "cable output", "loopback")


class WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    pass


WAVEHDR._fields_ = [
    ("lpData", ctypes.c_void_p),
    ("dwBufferLength", wintypes.DWORD),
    ("dwBytesRecorded", wintypes.DWORD),
    ("dwUser", ctypes.c_size_t),
    ("dwFlags", wintypes.DWORD),
    ("dwLoops", wintypes.DWORD),
    ("lpNext", ctypes.POINTER(WAVEHDR)),
    ("reserved", ctypes.c_size_t),
]


def _setup_winmm():
    winmm = ctypes.windll.winmm
    winmm.waveInGetNumDevs.argtypes = []
    winmm.waveInGetNumDevs.restype = wintypes.UINT

    winmm.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), wintypes.UINT]
    winmm.waveInGetDevCapsW.restype = wintypes.UINT

    winmm.waveInOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.UINT,
        ctypes.POINTER(WAVEFORMATEX),
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    winmm.waveInOpen.restype = wintypes.UINT

    winmm.waveInPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
    winmm.waveInPrepareHeader.restype = wintypes.UINT

    winmm.waveInUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
    winmm.waveInUnprepareHeader.restype = wintypes.UINT

    winmm.waveInAddBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
    winmm.waveInAddBuffer.restype = wintypes.UINT

    winmm.waveInStart.argtypes = [ctypes.c_void_p]
    winmm.waveInStart.restype = wintypes.UINT

    winmm.waveInStop.argtypes = [ctypes.c_void_p]
    winmm.waveInStop.restype = wintypes.UINT

    winmm.waveInReset.argtypes = [ctypes.c_void_p]
    winmm.waveInReset.restype = wintypes.UINT

    winmm.waveInClose.argtypes = [ctypes.c_void_p]
    winmm.waveInClose.restype = wintypes.UINT

    winmm.PlaySoundW.argtypes = [wintypes.LPCWSTR, wintypes.HMODULE, wintypes.DWORD]
    winmm.PlaySoundW.restype = wintypes.BOOL
    return winmm


WINMM = _setup_winmm() if sys.platform == "win32" else None


def play_notification_chime():
    """Phát tiếng chuông thông báo nhẹ chuẩn Windows (không chặn luồng giao diện)."""
    if WINMM is None:
        return
    SND_ALIAS = 0x00010000
    SND_ASYNC = 0x00000001
    SND_NODEFAULT = 0x00000002
    try:
        WINMM.PlaySoundW("SystemNotification", None, SND_ALIAS | SND_ASYNC | SND_NODEFAULT)
    except Exception as exc:
        logger.debug("Không phát được âm báo: %s", exc)


def list_microphones():
    """Trả về danh sách [(device_id, device_name), ...] trên Windows."""
    if WINMM is None:
        return []
    count = WINMM.waveInGetNumDevs()
    devices = []
    for idx in range(count):
        caps = WAVEINCAPSW()
        if WINMM.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
            devices.append((idx, caps.szPname.strip()))
    return devices


def choose_preferred_mic_id(devices):
    """Ưu tiên Micro vật lý thật, bỏ qua Micro ảo (DeskIn Virtual, Stereo Mix...)."""
    if not devices:
        return WAVE_MAPPER
    for dev_id, name in devices:
        low = name.lower()
        if not any(kw in low for kw in VIRTUAL_MIC_KEYWORDS):
            return dev_id
    return devices[0][0]


def compute_pcm_peak(pcm_bytes):
    """Tính biên độ đỉnh (0..32768) của chuỗi PCM 16-bit."""
    if not pcm_bytes or len(pcm_bytes) < 2:
        return 0
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples = array("h")
    samples.frombytes(pcm_bytes[:usable_len])
    if not samples:
        return 0
    return max(abs(max(samples)), abs(min(samples)))


def is_pcm_silent(pcm_bytes, threshold=120):
    """Kiểm tra bản thu có bị câm/tắt tiếng hoàn toàn không."""
    return compute_pcm_peak(pcm_bytes) < threshold


def build_wav_bytes(pcm_bytes, sample_rate=SAMPLE_RATE):
    """Đóng gói dữ liệu PCM 16-bit Mono thành bộ nhớ WAV chuẩn RIFF."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class WinMMRecorder:
    """Bộ thu âm chuẩn Win32 waveIn hỗ trợ lấy snapshot thời gian thực cho chữ chạy live."""

    def __init__(self, device_id=WAVE_MAPPER, level_callback=None, lang="vi"):
        self.device_id = device_id
        self.level_callback = level_callback
        self.lang = normalize_lang(lang)
        self._stop_event = threading.Event()
        self._chunks_lock = threading.Lock()
        self._thread = None
        self._chunks = []
        self.error_message = None

    def start(self):
        self._stop_event.clear()
        with self._chunks_lock:
            self._chunks = []
        self.error_message = None
        self._thread = threading.Thread(target=self._record_loop, daemon=True)
        self._thread.start()

    def request_stop(self):
        self._stop_event.set()

    def is_stopping(self):
        return self._stop_event.is_set()

    def get_pcm_snapshot(self):
        with self._chunks_lock:
            return b"".join(self._chunks)

    def stop(self):
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        return self.get_pcm_snapshot()

    def _record_loop(self):
        hwi = ctypes.c_void_p(None)
        prepared_headers = []
        raw_buffers = []
        try:
            wfx = WAVEFORMATEX(
                wFormatTag=WAVE_FORMAT_PCM,
                nChannels=CHANNELS,
                nSamplesPerSec=SAMPLE_RATE,
                nAvgBytesPerSec=SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH,
                nBlockAlign=CHANNELS * SAMPLE_WIDTH,
                wBitsPerSample=SAMPLE_WIDTH * 8,
                cbSize=0,
            )
            res = WINMM.waveInOpen(
                ctypes.byref(hwi),
                wintypes.UINT(self.device_id),
                ctypes.byref(wfx),
                0,
                0,
                CALLBACK_NULL,
            )
            if res != MMSYSERR_NOERROR and self.device_id != WAVE_MAPPER:
                res = WINMM.waveInOpen(
                    ctypes.byref(hwi),
                    wintypes.UINT(WAVE_MAPPER),
                    ctypes.byref(wfx),
                    0,
                    0,
                    CALLBACK_NULL,
                )
            if res != MMSYSERR_NOERROR:
                self.error_message = tr(self.lang, "err_mic_open", code=res)
                return

            buf_bytes = 3200  # 0.1s per buffer at 16kHz 16-bit mono
            num_buffers = 8
            hdr_size = ctypes.sizeof(WAVEHDR)

            for _ in range(num_buffers):
                cbuf = ctypes.create_string_buffer(buf_bytes)
                raw_buffers.append(cbuf)
                hdr = WAVEHDR()
                hdr.lpData = ctypes.cast(cbuf, ctypes.c_void_p)
                hdr.dwBufferLength = buf_bytes
                hdr.dwFlags = 0
                if WINMM.waveInPrepareHeader(hwi, ctypes.byref(hdr), hdr_size) == MMSYSERR_NOERROR:
                    prepared_headers.append((hdr, cbuf))
                    WINMM.waveInAddBuffer(hwi, ctypes.byref(hdr), hdr_size)

            start_res = WINMM.waveInStart(hwi)
            if start_res != MMSYSERR_NOERROR:
                self.error_message = tr(self.lang, "err_mic_start", code=start_res)
                return

            t0 = time.monotonic()
            while not self._stop_event.is_set():
                if time.monotonic() - t0 >= MAX_RECORD_SECONDS:
                    self._stop_event.set()
                    break
                for hdr, cbuf in prepared_headers:
                    if hdr.dwFlags & WHDR_DONE:
                        recorded = hdr.dwBytesRecorded
                        if recorded > 0:
                            chunk = cbuf.raw[:recorded]
                            with self._chunks_lock:
                                self._chunks.append(chunk)
                            if self.level_callback is not None:
                                self.level_callback(compute_pcm_peak(chunk))
                        hdr.dwBytesRecorded = 0
                        hdr.dwFlags &= ~WHDR_DONE
                        if not self._stop_event.is_set():
                            WINMM.waveInAddBuffer(hwi, ctypes.byref(hdr), hdr_size)
                time.sleep(0.035)

        except Exception as exc:
            logger.exception("Lỗi trong luồng thu âm WinMM")
            self.error_message = tr(self.lang, "err_mic_exc", exc=exc)
        finally:
            if hwi.value:
                WINMM.waveInStop(hwi)
                WINMM.waveInReset(hwi)
                hdr_size = ctypes.sizeof(WAVEHDR)
                for hdr, cbuf in prepared_headers:
                    if (hdr.dwFlags & WHDR_DONE) and hdr.dwBytesRecorded > 0:
                        chunk = cbuf.raw[: hdr.dwBytesRecorded]
                        with self._chunks_lock:
                            self._chunks.append(chunk)
                    if hdr.dwFlags & WHDR_PREPARED:
                        WINMM.waveInUnprepareHeader(hwi, ctypes.byref(hdr), hdr_size)
                WINMM.waveInClose(hwi)


# ============================================================================
# 2. WIN32 NATIVE SYSTEM TRAY & TOAST BALLOON (shell32.dll — 0 MB extra lib)
# ============================================================================
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIN_BALLOONUSERCLICK = WM_USER + 5

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
MF_STRING = 0x00000000
MF_UNCHECKED = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800

ID_TRAY_TOGGLE = 1001
ID_TRAY_QUIT = 1002
ID_TRAY_MIC = 1003
ID_TRAY_CAL = 1004
ID_TRAY_LANG = 1005
ID_TRAY_AUTOSTART = 1006

WNDPROC_TYPE = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC_TYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class Win32TrayNotifier:
    """Biểu tượng khay đồng hồ Windows 10 & Thông báo Toast gốc bằng ctypes thuần."""

    def __init__(
        self,
        icon_path,
        on_open_callback,
        on_quit_callback,
        on_toggle_callback=None,
        on_mic_callback=None,
        on_calendar_callback=None,
        on_lang_callback=None,
        on_autostart_callback=None,
        is_visible_getter=None,
        is_autostart_getter=None,
        lang="vi",
    ):
        self.icon_path = icon_path
        self.on_open_callback = on_open_callback
        self.on_quit_callback = on_quit_callback
        self.on_toggle_callback = on_toggle_callback or on_open_callback
        self.on_mic_callback = on_mic_callback
        self.on_calendar_callback = on_calendar_callback
        self.on_lang_callback = on_lang_callback
        self.on_autostart_callback = on_autostart_callback
        self.is_visible_getter = is_visible_getter
        self.is_autostart_getter = is_autostart_getter
        self.lang = normalize_lang(lang)
        self.hwnd = None
        self.hicon = None
        self._ready = threading.Event()
        self._closed = False
        self._wndproc_ref = None
        self._thread = None

        if sys.platform == "win32":
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._configure_signatures()

    def _configure_signatures(self):
        u32 = self._user32
        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        u32.DefWindowProcW.restype = ctypes.c_ssize_t
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wintypes.ATOM
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            ctypes.c_void_p,
        ]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        u32.LoadImageW.restype = wintypes.HANDLE
        u32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u32.LoadIconW.restype = wintypes.HICON
        u32.DestroyIcon.argtypes = [wintypes.HICON]
        u32.DestroyIcon.restype = wintypes.BOOL
        u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u32.GetMessageW.restype = wintypes.BOOL
        u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.TranslateMessage.restype = wintypes.BOOL
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.DispatchMessageW.restype = ctypes.c_ssize_t
        u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        u32.PostMessageW.restype = wintypes.BOOL
        u32.PostQuitMessage.argtypes = [ctypes.c_int]
        u32.PostQuitMessage.restype = None
        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.DestroyWindow.restype = wintypes.BOOL
        u32.CreatePopupMenu.argtypes = []
        u32.CreatePopupMenu.restype = wintypes.HMENU
        u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u32.AppendMenuW.restype = wintypes.BOOL
        u32.DestroyMenu.argtypes = [wintypes.HMENU]
        u32.DestroyMenu.restype = wintypes.BOOL
        u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u32.GetCursorPos.restype = wintypes.BOOL
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.TrackPopupMenu.argtypes = [
            wintypes.HMENU,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            ctypes.c_void_p,
        ]
        u32.TrackPopupMenu.restype = wintypes.BOOL

        self._shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self._shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self._kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self._kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    def start(self):
        if sys.platform != "win32" or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._win32_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)

    def _win32_loop(self):
        try:
            hinst = self._kernel32.GetModuleHandleW(None)
            class_name = f"VoiceNoteTrayWnd_{os.getpid()}"
            self._wndproc_ref = WNDPROC_TYPE(self._wnd_proc)

            wcx = WNDCLASSEXW()
            wcx.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wcx.lpfnWndProc = self._wndproc_ref
            wcx.hInstance = hinst
            wcx.lpszClassName = class_name
            self._user32.RegisterClassExW(ctypes.byref(wcx))

            self.hwnd = self._user32.CreateWindowExW(
                0,
                class_name,
                TRAY_IPC_WINDOW_TITLE,
                0,
                0,
                0,
                0,
                0,
                None,
                None,
                hinst,
                None,
            )
            if not self.hwnd:
                self._ready.set()
                return

            if os.path.exists(self.icon_path):
                self.hicon = self._user32.LoadImageW(
                    None,
                    self.icon_path,
                    IMAGE_ICON,
                    0,
                    0,
                    LR_LOADFROMFILE | LR_DEFAULTSIZE,
                )
            if not self.hicon:
                IDI_APPLICATION = ctypes.cast(32512, wintypes.LPCWSTR)
                self.hicon = self._user32.LoadIconW(None, IDI_APPLICATION)

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self.hicon
            nid.szTip = tr(self.lang, "tray_tip")[:126]
            self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
            self._ready.set()

            msg = wintypes.MSG()
            while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            logger.warning("Lỗi khay hệ thống Win32: %s", exc)
            self._ready.set()
        finally:
            if self.hicon:
                try:
                    self._user32.DestroyIcon(self.hicon)
                except Exception:
                    pass
                self.hicon = None

    def _build_menu_specs(self):
        is_vis = False
        if self.is_visible_getter is not None:
            try:
                is_vis = bool(self.is_visible_getter())
            except Exception:
                is_vis = False
        toggle_label = tr(self.lang, "tray_hide") if is_vis else tr(self.lang, "tray_open")
        specs = [(MF_STRING, ID_TRAY_TOGGLE, toggle_label)]
        if self.on_mic_callback is not None:
            specs.append((MF_STRING, ID_TRAY_MIC, tr(self.lang, "tray_mic")))
        if self.on_calendar_callback is not None:
            specs.append((MF_STRING, ID_TRAY_CAL, tr(self.lang, "tray_cal")))
        if self.on_lang_callback is not None:
            specs.append((MF_STRING, ID_TRAY_LANG, tr(self.lang, "tray_lang_switch")))
        if self.on_autostart_callback is not None:
            is_auto = False
            if self.is_autostart_getter is not None:
                try:
                    is_auto = bool(self.is_autostart_getter())
                except Exception:
                    is_auto = False
            chk_flag = MF_CHECKED if is_auto else MF_UNCHECKED
            specs.append((MF_STRING | chk_flag, ID_TRAY_AUTOSTART, tr(self.lang, "tray_autostart")))
        specs.append((MF_SEPARATOR, 0, None))
        specs.append((MF_STRING, ID_TRAY_QUIT, tr(self.lang, "tray_quit")))
        return specs

    def _show_context_menu(self, hwnd):
        hmenu = self._user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            for flags, item_id, label in self._build_menu_specs():
                self._user32.AppendMenuW(hmenu, flags, item_id, label)
            pt = wintypes.POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(hwnd)
            cmd = self._user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            self._user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd == ID_TRAY_TOGGLE and self.on_toggle_callback:
                self.on_toggle_callback()
            elif cmd == ID_TRAY_MIC and self.on_mic_callback:
                self.on_mic_callback()
            elif cmd == ID_TRAY_CAL and self.on_calendar_callback:
                self.on_calendar_callback()
            elif cmd == ID_TRAY_LANG and self.on_lang_callback:
                self.on_lang_callback()
            elif cmd == ID_TRAY_AUTOSTART and self.on_autostart_callback:
                self.on_autostart_callback()
            elif cmd == ID_TRAY_QUIT and self.on_quit_callback:
                self.on_quit_callback()
        finally:
            self._user32.DestroyMenu(hmenu)

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_APP_SHOW_MAIN:
            if self.on_open_callback:
                self.on_open_callback()
            return 0
        if msg == WM_APP_QUIT_TRAY:
            self._user32.DestroyWindow(hwnd)
            return 0
        if msg in (WM_APP_SHUTDOWN_APP, 0x0010, 0x0016):
            if not self._closed and self.on_quit_callback:
                self.on_quit_callback()
            return 0
        if msg == WM_TRAYICON:
            ev = lparam & 0xFFFF
            if ev == NIN_BALLOONUSERCLICK:
                if self.on_open_callback:
                    self.on_open_callback()
                return 0
            if ev == WM_LBUTTONUP:
                if self.on_toggle_callback:
                    self.on_toggle_callback()
                return 0
            if ev == WM_RBUTTONUP:
                self._show_context_menu(hwnd)
                return 0
        if msg == WM_DESTROY:
            self._user32.PostQuitMessage(0)
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def set_language(self, lang_code):
        self.lang = normalize_lang(lang_code)
        if sys.platform != "win32" or not self.hwnd or self._closed:
            return
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_TIP
            nid.szTip = tr(self.lang, "tray_tip")[:126]
            self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception as exc:
            logger.debug("Không cập nhật được tooltip ngôn ngữ khay: %s", exc)

    def show_balloon(self, title, message):
        if sys.platform != "win32" or not self.hwnd or self._closed:
            return
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_INFO | NIF_TIP
            nid.szTip = tr(self.lang, "tray_tip")[:126]
            nid.szInfoTitle = (title or "VoiceNote")[:62]
            nid.szInfo = (message or "")[:250]
            nid.dwInfoFlags = NIIF_INFO
            nid.uTimeoutOrVersion = 8000
            self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception as exc:
            logger.debug("Không hiện được balloon thông báo: %s", exc)

    def stop(self):
        if sys.platform != "win32" or self._closed:
            return
        self._closed = True
        hwnd_local = self.hwnd
        self.hwnd = None
        if hwnd_local:
            try:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd_local
                nid.uID = 1
                self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception as exc:
                logger.debug("Lỗi xóa icon khay: %s", exc)
            try:
                self._user32.PostMessageW(hwnd_local, WM_APP_QUIT_TRAY, 0, 0)
            except Exception as exc:
                logger.debug("Lỗi đóng cửa sổ khay: %s", exc)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.2)


# ============================================================================
# 2B. WIN32 ROUNDED CORNERS & 8-BIT DWM ALPHA ANTI-ALIASED RIM (0% RĂNG CƯA)
# ============================================================================
class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER32(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _build_rounded_polygon_points(width, height, radius, inset=0.95):
    """Tạo đa giác 56 đỉnh bo tròn đối xứng tuyệt đối để cắt 4 góc nhọn của cửa sổ chính."""
    r_c = min(float(radius), width * 0.5, height * 0.5)
    r_arc = max(1.0, r_c - float(inset))
    seg = 14
    half_pi = math.pi * 0.5
    quads = (
        (r_c, r_c, math.pi),
        (width - r_c, r_c, 1.5 * math.pi),
        (width - r_c, height - r_c, 0.0),
        (r_c, height - r_c, 0.5 * math.pi),
    )
    pts = []
    cos_fn = math.cos
    sin_fn = math.sin
    for qx, qy, start_ang in quads:
        for i in range(seg):
            ang = start_ang + (half_pi * i) / (seg - 1)
            px = int(qx + r_arc * cos_fn(ang) + 0.5)
            py = int(qy + r_arc * sin_fn(ang) + 0.5)
            pts.append((px, py))
    return pts


def _build_rounded_rim_bgra_bytes(width, height, radius, border_hex, border_w=1.55):
    """
    Sinh bộ đệm 32-bit Premultiplied BGRA (8-bit Alpha 256 mức) cho đường viền bo tròn.
    Tối ưu đối xứng 4 góc + nhân bản dòng C-speed (< 0.2ms cho khung 365x440, 0% răng cưa, 0 bóng lem).
    """
    r_col, g_col, b_col = _hex_to_rgb(border_hex)
    buf = bytearray(width * height * 4)
    if width < 8 or height < 8:
        return buf

    cx = width * 0.5
    cy = height * 0.5
    rad = min(float(radius), cx, cy)
    ix = cx - rad
    iy = cy - rad
    cbox = min(width // 2, height // 2, int(math.ceil(rad)) + 3)

    def _pm_pixel(alpha_f):
        if alpha_f <= 0.002:
            return None
        a_i = min(255, max(0, int(alpha_f * 255.0 + 0.5)))
        if a_i == 0:
            return None
        return bytes((
            (b_col * a_i + 127) // 255,
            (g_col * a_i + 127) // 255,
            (r_col * a_i + 127) // 255,
            a_i,
        ))

    hypot = math.hypot
    row_bytes = width * 4

    # 1. Tính duy nhất 1 góc trên-trái (cbox x cbox ~ 16x16 = 256 điểm) rồi phản chiếu sang 4 góc
    for py in range(cbox):
        dy = abs((py + 0.5) - cy) - iy
        if dy < 0.0:
            dy = 0.0
        by = height - 1 - py
        top_row_off = py * row_bytes
        bot_row_off = by * row_bytes
        for px in range(cbox):
            dx = abs((px + 0.5) - cx) - ix
            if dx < 0.0:
                dx = 0.0
            dist = hypot(dx, dy) - rad
            if dist >= 0.5 or dist <= -(border_w + 0.5):
                continue
            outer_a = min(1.0, max(0.0, 0.5 - dist))
            inner_a = min(1.0, max(0.0, 0.5 + dist + border_w))
            px4 = _pm_pixel(outer_a * inner_a)
            if px4 is None:
                continue
            rx = width - 1 - px
            o_tl = top_row_off + px * 4
            o_tr = top_row_off + rx * 4
            o_bl = bot_row_off + px * 4
            o_br = bot_row_off + rx * 4
            buf[o_tl : o_tl + 4] = px4
            buf[o_tr : o_tr + 4] = px4
            buf[o_bl : o_bl + 4] = px4
            buf[o_br : o_br + 4] = px4

    # 2. Cạnh thẳng ngang (đỉnh & đáy) và cạnh thẳng dọc (trái & phải) bằng phép nhân mảng C-speed
    straight_thick = min(cbox, int(math.ceil(border_w + 1.0)))
    edge_pixels = []
    for k in range(straight_thick):
        d_edge = -(k + 0.5)
        oa = min(1.0, max(0.0, 0.5 - d_edge))
        ia = min(1.0, max(0.0, 0.5 + d_edge + border_w))
        edge_pixels.append(_pm_pixel(oa * ia))

    horiz_span = width - 2 * cbox
    if horiz_span > 0:
        for k, px4 in enumerate(edge_pixels):
            if px4 is None:
                continue
            run = px4 * horiz_span
            t_start = k * row_bytes + cbox * 4
            buf[t_start : t_start + horiz_span * 4] = run
            b_row = height - 1 - k
            if b_row != k:
                b_start = b_row * row_bytes + cbox * 4
                buf[b_start : b_start + horiz_span * 4] = run

    vert_span = height - 2 * cbox
    if vert_span > 0:
        one_mid = bytearray(row_bytes)
        for k, px4 in enumerate(edge_pixels):
            if px4 is None:
                continue
            one_mid[k * 4 : k * 4 + 4] = px4
            rk = width - 1 - k
            one_mid[rk * 4 : rk * 4 + 4] = px4
        mid_start = cbox * row_bytes
        buf[mid_start : mid_start + vert_span * row_bytes] = bytes(one_mid) * vert_span

    return buf


class Win32RoundedRim:
    """
    Cắt bo tròn 4 góc cửa sổ chính bằng Win32 SetWindowRgn + phủ viền mảnh 8-bit Alpha (UpdateLayeredWindow).
    Xuyên chuột 100% (WS_EX_TRANSPARENT), gắn chặt Z-order theo cửa sổ chủ (hWndParent), 0 icon Taskbar, 0% CPU nghỉ.
    """

    _registered_class_name = None
    _wndproc_singleton = None

    def __init__(self):
        self.hwnd = None
        self._owner_hwnd = None
        self._last_rgn_key = None
        self._last_bmp_key = None
        self._last_pos = None
        self._last_topmost = None

        if sys.platform == "win32":
            self._u32 = ctypes.WinDLL("user32", use_last_error=True)
            self._gdi = ctypes.WinDLL("gdi32", use_last_error=True)
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._configure_signatures()

    def _configure_signatures(self):
        u32, gdi, k32 = self._u32, self._gdi, self._k32
        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        u32.DefWindowProcW.restype = ctypes.c_ssize_t
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wintypes.ATOM
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.DestroyWindow.restype = wintypes.BOOL
        u32.IsWindow.argtypes = [wintypes.HWND]
        u32.IsWindow.restype = wintypes.BOOL
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wintypes.BOOL
        u32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        u32.SetWindowRgn.restype = ctypes.c_int
        u32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u32.SetWindowPos.restype = wintypes.BOOL
        u32.GetDC.argtypes = [wintypes.HWND]
        u32.GetDC.restype = wintypes.HDC
        u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u32.ReleaseDC.restype = ctypes.c_int
        u32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(_SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            wintypes.COLORREF, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
        ]
        u32.UpdateLayeredWindow.restype = wintypes.BOOL

        gdi.CreatePolygonRgn.argtypes = [ctypes.POINTER(wintypes.POINT), ctypes.c_int, ctypes.c_int]
        gdi.CreatePolygonRgn.restype = wintypes.HRGN
        gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi.CreateCompatibleDC.restype = wintypes.HDC
        gdi.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER32), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi.CreateDIBSection.restype = wintypes.HBITMAP
        gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi.SelectObject.restype = wintypes.HGDIOBJ
        gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi.DeleteObject.restype = wintypes.BOOL
        gdi.DeleteDC.argtypes = [wintypes.HDC]
        gdi.DeleteDC.restype = wintypes.BOOL

        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HMODULE

    def _ensure_class(self):
        if Win32RoundedRim._registered_class_name is not None:
            return Win32RoundedRim._registered_class_name
        u32 = self._u32

        def _rim_wnd_proc(hwnd, msg, wparam, lparam):
            WM_NCHITTEST = 0x0084
            if msg == WM_NCHITTEST:
                return -1  # HTTRANSPARENT — xuyên chuột 100%
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

        Win32RoundedRim._wndproc_singleton = WNDPROC_TYPE(_rim_wnd_proc)
        cls_name = f"VoiceNoteRimWnd_{os.getpid()}"
        hinst = self._k32.GetModuleHandleW(None)
        wcx = WNDCLASSEXW()
        wcx.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wcx.lpfnWndProc = Win32RoundedRim._wndproc_singleton
        wcx.hInstance = hinst
        wcx.lpszClassName = cls_name
        u32.RegisterClassExW(ctypes.byref(wcx))
        Win32RoundedRim._registered_class_name = cls_name
        return cls_name

    def _apply_owner_region(self, owner_hwnd, width, height, radius):
        rgn_key = (owner_hwnd, width, height, radius)
        if self._last_rgn_key == rgn_key:
            return
        pts_list = _build_rounded_polygon_points(width, height, radius, inset=0.95)
        arr_type = wintypes.POINT * len(pts_list)
        c_pts = arr_type(*(wintypes.POINT(px, py) for px, py in pts_list))
        WINDING = 2
        hrgn = self._gdi.CreatePolygonRgn(c_pts, len(pts_list), WINDING)
        if hrgn:
            if self._u32.SetWindowRgn(owner_hwnd, hrgn, True) == 0:
                self._gdi.DeleteObject(hrgn)
            else:
                self._last_rgn_key = rgn_key

    def _ensure_rim_window(self, owner_hwnd, x, y, width, height):
        if self.hwnd and self._owner_hwnd == owner_hwnd and self._u32.IsWindow(self.hwnd):
            return True
        self.destroy()
        cls_name = self._ensure_class()
        hinst = self._k32.GetModuleHandleW(None)
        WS_POPUP = 0x80000000
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        ex_flags = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = self._u32.CreateWindowExW(
            ex_flags,
            cls_name,
            "",
            WS_POPUP,
            x,
            y,
            width,
            height,
            owner_hwnd,
            None,
            hinst,
            None,
        )
        if not self.hwnd:
            return False
        self._owner_hwnd = owner_hwnd
        self._last_bmp_key = None
        self._last_pos = None
        self._last_topmost = None
        return True

    def _upload_layered_rim(self, x, y, width, height, radius, border_hex):
        bgra = _build_rounded_rim_bgra_bytes(width, height, radius, border_hex)
        hdc_scr = self._u32.GetDC(None)
        if not hdc_scr:
            return
        hdc_mem = self._gdi.CreateCompatibleDC(hdc_scr)
        hbmp = None
        old_obj = None
        try:
            bmi = _BITMAPINFOHEADER32()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER32)
            bmi.biWidth = width
            bmi.biHeight = -height  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0

            ppv = ctypes.c_void_p()
            hbmp = self._gdi.CreateDIBSection(hdc_scr, ctypes.byref(bmi), 0, ctypes.byref(ppv), None, 0)
            if not hbmp or not ppv.value:
                return
            ctypes.memmove(ppv.value, bytes(bgra), len(bgra))
            old_obj = self._gdi.SelectObject(hdc_mem, hbmp)

            pt_dst = wintypes.POINT(x, y)
            sz = _SIZE(width, height)
            pt_src = wintypes.POINT(0, 0)
            AC_SRC_OVER = 0x00
            AC_SRC_ALPHA = 0x01
            ULW_ALPHA = 0x00000002
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            self._u32.UpdateLayeredWindow(
                self.hwnd,
                hdc_scr,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                hdc_mem,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
        finally:
            if old_obj and hdc_mem:
                self._gdi.SelectObject(hdc_mem, old_obj)
            if hbmp:
                self._gdi.DeleteObject(hbmp)
            if hdc_mem:
                self._gdi.DeleteDC(hdc_mem)
            self._u32.ReleaseDC(None, hdc_scr)

    def sync(self, owner_hwnd, x, y, width, height, radius, border_hex, topmost=False):
        if sys.platform != "win32" or not owner_hwnd or width < 40 or height < 28:
            return
        self._apply_owner_region(owner_hwnd, width, height, radius)
        if not self._ensure_rim_window(owner_hwnd, x, y, width, height):
            return

        bmp_key = (width, height, radius, border_hex)
        if self._last_bmp_key != bmp_key:
            self._upload_layered_rim(x, y, width, height, radius, border_hex)
            self._last_bmp_key = bmp_key
            self._last_pos = (x, y)
        elif self._last_pos != (x, y):
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_NOACTIVATE = 0x0010
            self._u32.SetWindowPos(self.hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
            self._last_pos = (x, y)

        if self._last_topmost != bool(topmost):
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOACTIVATE = 0x0010
            z_hwnd = wintypes.HWND(-1 if topmost else -2)
            self._u32.SetWindowPos(self.hwnd, z_hwnd, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self._last_topmost = bool(topmost)

        if not self._u32.IsWindowVisible(self.hwnd):
            SW_SHOWNA = 8
            self._u32.ShowWindow(self.hwnd, SW_SHOWNA)

    def hide(self):
        if sys.platform == "win32" and self.hwnd and self._u32.IsWindow(self.hwnd):
            self._u32.ShowWindow(self.hwnd, 0)

    def destroy(self):
        if sys.platform == "win32" and self.hwnd:
            if self._u32.IsWindow(self.hwnd):
                try:
                    self._u32.DestroyWindow(self.hwnd)
                except Exception:
                    pass
        self.hwnd = None
        self._owner_hwnd = None
        self._last_rgn_key = None
        self._last_bmp_key = None
        self._last_pos = None
        self._last_topmost = None


# ============================================================================
# 3. DOMAIN LOGIC: REMINDERS, VIETNAMESE VOICE DATE PARSER & SAGE QUOTES
# ============================================================================
DEFAULT_FALLBACK_QUOTES = [
    {
        "quote": "Biết người là trí, biết mình là sáng; thắng người là có sức, thắng mình mới là mạnh.",
        "author": "Lão Tử",
        "quote_en": "Knowing others is intelligence; knowing yourself is true wisdom. Mastering others is strength; mastering yourself is true power.",
        "author_en": "Lao Tzu",
    },
    {
        "quote": "Tri hành hợp nhất — Biết mà chưa làm tức là chưa thực sự biết.",
        "author": "Vương Dương Minh",
        "quote_en": "Unity of knowledge and action — to know and yet not to act is not yet truly to know.",
        "author_en": "Wang Yangming",
    },
    {
        "quote": "Bậc quân tử cầu ở chính mình, kẻ tiểu nhân cầu ở người khác.",
        "author": "Khổng Tử",
        "quote_en": "The noble person seeks within themselves; the small person seeks in others.",
        "author_en": "Confucius",
    },
    {
        "quote": "Ở đời vui đạo hãy tùy duyên, đói đến thì ăn mệt ngủ liền.",
        "author": "Trần Nhân Tông",
        "quote_en": "Live in harmony with the Way as conditions flow: eat when hungry, rest when weary.",
        "author_en": "Tran Nhan Tong",
    },
    {
        "quote": "Nước tĩnh thì soi rõ râu mày, tâm tĩnh thì thấu tỏ muôn sự.",
        "author": "Trang Tử",
        "quote_en": "Still water reflects every brow clearly; a still mind perceives all things with clarity.",
        "author_en": "Zhuangzi",
    },
    {
        "quote": "Hạnh phúc của đời bạn phụ thuộc vào phẩm chất những suy nghĩ của chính bạn.",
        "author": "Marcus Aurelius",
        "quote_en": "The happiness of your life depends upon the quality of your thoughts.",
        "author_en": "Marcus Aurelius",
    },
]

# Định dạng chuẩn dòng hẹn trong tk.Text:
# ☐ \uea8f 15/07/2026 • 08:30 — Đi xem Triển lãm
REMINDER_LINE_RE = re.compile(
    rf"^(?P<lead>\s*)(?P<box>[☐☑])\s+{re.escape(BELL_CHAR)}\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s*•\s*(?P<time>\d{2}:\d{2})\s*—\s*(?P<body>.*)$"
)

_EXPLICIT_DATE_PREFIX_RE = re.compile(
    r"^(?:(?:hẹn|nhắc(?:\s+anh)?|lịch)\s+)?"
    r"(?:"
    r"(?:ngày|mùng)\s+(?P<d1>\d{1,2})\s*(?:tháng|/|-)\s*(?P<m1>\d{1,2})(?:\s*(?:năm|/|-)\s*(?P<y1>\d{4}))?"
    r"|(?P<d2>\d{1,2})\s+tháng\s+(?P<m2>\d{1,2})(?:\s+năm\s+(?P<y2>\d{4}))?"
    r"|(?P<d3>\d{1,2})/(?P<m3>\d{1,2})/(?P<y3>\d{4})"
    r")\b",
    re.IGNORECASE,
)

_RELATIVE_DATE_PREFIX_RE = re.compile(
    r"^(?:(?:hẹn|nhắc(?:\s+anh)?|lịch)\s+)?"
    r"(?P<rel>hôm nay|ngày mai|sáng mai|chiều mai|tối mai|ngày mốt|ngày kia)\b",
    re.IGNORECASE,
)

_TIME_PREFIX_RE = re.compile(
    r"^(?:\s*(?:,|vào lúc|vào|lúc|hồi)\s*|\s+)"
    r"(?P<period_pre>sáng|trưa|chiều|tối|đêm)?\s*"
    r"(?P<hour>\d{1,2})"
    r"(?:"
    r"\s*(?:giờ|h|:)\s*(?P<minute>\d{1,2})?\s*(?P<half1>rưỡi)?"
    r"|\s+(?P<half2>rưỡi)"
    r")"
    r"(?:\s*(?P<period_post>sáng|trưa|chiều|tối|đêm))?\b",
    re.IGNORECASE,
)

_EN_MONTH_MAP = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_EN_MONTH_ALT = "|".join(sorted(_EN_MONTH_MAP.keys(), key=len, reverse=True))

_EN_MONTH_DAY_PREFIX_RE = re.compile(
    rf"^(?:(?P<lead>remind(?:\s+me)?|schedule)(?:\s+(?:on|for))?\s+|on\s+)?"
    rf"(?P<mon>{_EN_MONTH_ALT})\.?\s+"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:\s*,?\s*(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)

_EN_DAY_MONTH_PREFIX_RE = re.compile(
    rf"^(?:(?P<lead>remind(?:\s+me)?|schedule)(?:\s+(?:on|for))?\s+|on\s+(?:the\s+)?)?"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?"
    rf"(?P<mon>{_EN_MONTH_ALT})\.?(?:\s*,?\s*(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)

_EN_RELATIVE_DATE_PREFIX_RE = re.compile(
    r"^(?:(?P<lead>remind(?:\s+me)?|schedule)\s+)?"
    r"(?P<rel>(?:the\s+)?day\s+after\s+tomorrow|tomorrow\s+morning|tomorrow\s+afternoon|"
    r"tomorrow\s+evening|tomorrow\s+night|tomorrow|today|tonight)\b",
    re.IGNORECASE,
)

_EN_TIME_HALF_PAST_RE = re.compile(
    r"^(?:\s*(?:,|at)\s*|\s+)half\s+past\s+(?P<hour>\d{1,2})"
    r"(?:\s*(?P<ampm>a\.?m\.?|p\.?m\.?|in the morning|in the afternoon|in the evening|at night))?(?!\w)",
    re.IGNORECASE,
)

_EN_TIME_CLOCK_RE = re.compile(
    r"^(?:"
    r"(?:\s*,?\s*at\s+)(?P<at_hour>\d{1,2})(?::(?P<at_min>\d{2}))?"
    r"(?:\s*(?P<at_oc>o'?clock))?"
    r"(?:\s*(?P<at_ampm>a\.?m\.?|p\.?m\.?|in the morning|in the afternoon|in the evening|at night))?"
    r"|(?:\s*(?:,|\s)\s*)(?P<hour>\d{1,2})"
    r"(?:"
    r":(?P<min>\d{2})(?:\s*(?P<ampm1>a\.?m\.?|p\.?m\.?))?"
    r"|\s*(?P<oc>o'?clock)(?:\s*(?P<ampm2>a\.?m\.?|p\.?m\.?|in the morning|in the afternoon|in the evening|at night))?"
    r"|\s*(?P<ampm3>a\.?m\.?|p\.?m\.?)"
    r")"
    r")(?!\w)",
    re.IGNORECASE,
)

EN_MONTH_SHORT = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def load_sage_quotes(quotes_path=QUOTES_PATH):
    """Đọc kho câu kinh điển của Thánh Nhân từ JSON, tự fallback nếu thiếu file."""
    if os.path.exists(quotes_path):
        try:
            with open(quotes_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                valid = []
                for item in raw:
                    if isinstance(item, dict) and item.get("quote") and item.get("author"):
                        q = _sanitize_bmp_for_tk_text(str(item["quote"]).strip())
                        a = _sanitize_bmp_for_tk_text(str(item["author"]).strip())
                        q_en = _sanitize_bmp_for_tk_text(str(item.get("quote_en") or item["quote"]).strip())
                        a_en = _sanitize_bmp_for_tk_text(str(item.get("author_en") or item["author"]).strip())
                        if q and a:
                            valid.append(
                                {
                                    "quote": q,
                                    "author": a,
                                    "quote_en": q_en or q,
                                    "author_en": a_en or a,
                                }
                            )
                if valid:
                    return valid
        except Exception as exc:
            logger.warning("Không đọc được quotes.json (%s), dùng danh sách mặc định", exc)
    return list(DEFAULT_FALLBACK_QUOTES)


def _capitalize_clean(raw_text):
    cleaned = " ".join((raw_text or "").strip().split())
    if not cleaned:
        return ""
    return cleaned[0].upper() + cleaned[1:]


def normalize_time_str(raw_time, default="08:30"):
    """Chuẩn hóa chuỗi giờ người dùng nhập ('8:30', '14h05', '9') thành 'HH:MM'."""
    s = (raw_time or "").strip().lower().replace("h", ":").replace("g", ":")
    m = re.match(r"^(\d{1,2})(?::(\d{1,2}))?$", s)
    if not m:
        return default
    hh = int(m.group(1))
    mm = int(m.group(2)) if m.group(2) is not None else 0
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return default


def format_reminder_todo_line(date_str, time_str, task_text, lang="vi"):
    """Tạo dòng ghi chú có gắn thẻ lịch hẹn chuẩn 16-bit BMP."""
    cap = _capitalize_clean(task_text)
    if not cap:
        cap = tr(lang, "cal_default_task")
    norm_time = normalize_time_str(time_str, default="08:30")
    return f"☐ {BELL_CHAR} {date_str} • {norm_time} — {cap}"


def _apply_en_ampm_hour(h_val, ampm_raw, inferred_pm=False):
    ampm_clean = (ampm_raw or "").lower().replace(".", "").strip()
    if ampm_clean in ("pm", "in the afternoon", "in the evening", "at night"):
        if 1 <= h_val <= 11:
            return h_val + 12
        return h_val
    if ampm_clean in ("am", "in the morning"):
        if h_val == 12:
            return 0
        return h_val
    if not ampm_clean and inferred_pm and 1 <= h_val <= 11:
        return h_val + 12
    return h_val


def _extract_english_time_prefix(rest, default_hour, default_min, inferred_pm=False):
    hour_i, min_i = default_hour, default_min
    m_hp = _EN_TIME_HALF_PAST_RE.match(rest)
    if m_hp:
        h_val = _apply_en_ampm_hour(int(m_hp.group("hour")), m_hp.group("ampm"), inferred_pm=inferred_pm)
        if 0 <= h_val <= 23:
            return h_val, 30, rest[m_hp.end() :]
        return hour_i, min_i, rest

    m_clk = _EN_TIME_CLOCK_RE.match(rest)
    if m_clk:
        if m_clk.group("at_hour") is not None:
            h_raw = int(m_clk.group("at_hour"))
            m_val = int(m_clk.group("at_min")) if m_clk.group("at_min") is not None else 0
            ampm_s = m_clk.group("at_ampm")
        else:
            h_raw = int(m_clk.group("hour"))
            m_val = int(m_clk.group("min")) if m_clk.group("min") is not None else 0
            ampm_s = m_clk.group("ampm1") or m_clk.group("ampm2") or m_clk.group("ampm3")
        h_val = _apply_en_ampm_hour(h_raw, ampm_s, inferred_pm=inferred_pm)
        if 0 <= h_val <= 23 and 0 <= m_val <= 59:
            return h_val, m_val, rest[m_clk.end() :]
    return hour_i, min_i, rest


def _parse_english_spoken_reminder(cleaned, today):
    target_date = None
    default_hour, default_min = 8, 30
    rest = ""
    had_remind_lead = False
    inferred_pm = False

    m_md = _EN_MONTH_DAY_PREFIX_RE.match(cleaned)
    m_dm = None if m_md else _EN_DAY_MONTH_PREFIX_RE.match(cleaned)
    if m_md or m_dm:
        m_obj = m_md or m_dm
        had_remind_lead = bool(m_obj.group("lead"))
        mon_i = _EN_MONTH_MAP[m_obj.group("mon").lower()]
        day_i = int(m_obj.group("day"))
        y_raw = m_obj.group("year")
        try:
            if y_raw:
                target_date = date(int(y_raw), mon_i, day_i)
            else:
                cand = date(today.year, mon_i, day_i)
                if cand < today:
                    cand = date(today.year + 1, mon_i, day_i)
                target_date = cand
        except ValueError:
            return None
        rest = cleaned[m_obj.end() :]
    else:
        m_rel = _EN_RELATIVE_DATE_PREFIX_RE.match(cleaned)
        if not m_rel:
            return None
        had_remind_lead = bool(m_rel.group("lead"))
        rel_kw = " ".join(m_rel.group("rel").lower().split())
        if rel_kw == "today":
            target_date = today
        elif rel_kw == "tonight":
            target_date = today
            default_hour, default_min = 20, 0
            inferred_pm = True
        elif rel_kw in ("tomorrow", "tomorrow morning"):
            target_date = today + timedelta(days=1)
        elif rel_kw == "tomorrow afternoon":
            target_date = today + timedelta(days=1)
            default_hour, default_min = 14, 0
            inferred_pm = True
        elif rel_kw in ("tomorrow evening", "tomorrow night"):
            target_date = today + timedelta(days=1)
            default_hour, default_min = 20, 0
            inferred_pm = True
        else:
            target_date = today + timedelta(days=2)
        rest = cleaned[m_rel.end() :]

    hour_i, min_i, rest = _extract_english_time_prefix(rest, default_hour, default_min, inferred_pm=inferred_pm)

    task_part = re.sub(r"^[\s,:;–—-]+", "", rest).strip()
    if had_remind_lead:
        task_part = re.sub(r"^to(?:\s+|$)", "", task_part, flags=re.IGNORECASE).strip()
    if not task_part:
        return None

    return {
        "date_str": target_date.strftime("%d/%m/%Y"),
        "time_str": f"{hour_i:02d}:{min_i:02d}",
        "task_text": _capitalize_clean(task_part),
    }


def parse_spoken_reminder(spoken_text, today=None):
    """
    Nhận diện câu nói tiếng Việt có mở đầu bằng ngày/tháng hẹn nhắc.
    Ví dụ: 'ngày 15 tháng 7 năm 2026 đi xem Triển lãm' -> {'date_str': '15/07/2026', 'time_str': '08:30', 'task_text': 'Đi xem Triển lãm'}
    Trả về None nếu là câu ghi chú thường (tránh bắt nhầm số thường thành ngày).
    """
    cleaned = " ".join((spoken_text or "").strip().split())
    if not cleaned:
        return None
    if today is None:
        today = date.today()

    target_date = None
    default_hour, default_min = 8, 30
    rest = ""
    inferred_vi_pm = False

    m_exp = _EXPLICIT_DATE_PREFIX_RE.match(cleaned)
    if m_exp:
        d_raw = m_exp.group("d1") or m_exp.group("d2") or m_exp.group("d3")
        m_raw = m_exp.group("m1") or m_exp.group("m2") or m_exp.group("m3")
        y_raw = m_exp.group("y1") or m_exp.group("y2") or m_exp.group("y3")
        day_i = int(d_raw)
        mon_i = int(m_raw)
        try:
            if y_raw:
                yr_i = int(y_raw)
                target_date = date(yr_i, mon_i, day_i)
            else:
                cand = date(today.year, mon_i, day_i)
                if cand < today:
                    cand = date(today.year + 1, mon_i, day_i)
                target_date = cand
        except ValueError:
            return None
        rest = cleaned[m_exp.end() :]
    else:
        m_rel = _RELATIVE_DATE_PREFIX_RE.match(cleaned)
        if not m_rel:
            return _parse_english_spoken_reminder(cleaned, today)
        rel_kw = m_rel.group("rel").lower()
        if rel_kw == "hôm nay":
            target_date = today
        elif rel_kw in ("ngày mai", "sáng mai", "chiều mai", "tối mai"):
            target_date = today + timedelta(days=1)
            if rel_kw == "chiều mai":
                default_hour, default_min = 14, 0
                inferred_vi_pm = True
            elif rel_kw == "tối mai":
                default_hour, default_min = 20, 0
                inferred_vi_pm = True
        else:
            target_date = today + timedelta(days=2)
        rest = cleaned[m_rel.end() :]

    hour_i, min_i = default_hour, default_min
    m_time = _TIME_PREFIX_RE.match(rest)
    if m_time:
        h_val = int(m_time.group("hour"))
        if m_time.group("half1") or m_time.group("half2"):
            m_val = 30
        elif m_time.group("minute") is not None:
            m_val = int(m_time.group("minute"))
        else:
            m_val = 0
        period = (m_time.group("period_pre") or m_time.group("period_post") or "").lower()
        if period in ("chiều", "tối", "đêm") and 1 <= h_val <= 11:
            h_val += 12
        elif period == "trưa" and h_val == 12:
            h_val = 12
        elif not period and inferred_vi_pm and 1 <= h_val <= 11:
            h_val += 12
        if 0 <= h_val <= 23 and 0 <= m_val <= 59:
            hour_i, min_i = h_val, m_val
            rest = rest[m_time.end() :]
    else:
        hour_i, min_i, rest = _extract_english_time_prefix(rest, default_hour, default_min, inferred_pm=inferred_vi_pm)

    task_part = re.sub(r"^[\s,:;–—-]+", "", rest).strip()
    if not task_part:
        return None

    return {
        "date_str": target_date.strftime("%d/%m/%Y"),
        "time_str": f"{hour_i:02d}:{min_i:02d}",
        "task_text": _capitalize_clean(task_part),
    }


def format_todo_line(spoken_text, today=None):
    """Chuẩn hóa câu vừa nói thành dòng việc cần làm (tự gắn thẻ hẹn nếu có đọc ngày tháng)."""
    cap = _capitalize_clean(spoken_text)
    if not cap:
        return ""
    parsed_rem = parse_spoken_reminder(cap, today=today)
    if parsed_rem is not None:
        return format_reminder_todo_line(
            parsed_rem["date_str"],
            parsed_rem["time_str"],
            parsed_rem["task_text"],
        )
    return f"☐ {cap}"


def _strip_trailing_trash(text_part):
    trimmed = text_part.rstrip()
    for tok in (TRASH_CHAR, LEGACY_ASTRAL_TRASH):
        if trimmed.endswith(tok):
            trimmed = trimmed[: -len(tok)].rstrip()
    return trimmed


def parse_reminder_from_line(line_str):
    """Phân tích 1 dòng văn bản xem có chứa thẻ lịch hẹn hợp lệ không."""
    m = REMINDER_LINE_RE.match(line_str or "")
    if not m:
        return None
    date_s = m.group("date")
    time_s = m.group("time")
    body_clean = _strip_trailing_trash(m.group("body")).strip()
    try:
        due_dt = datetime.strptime(f"{date_s} {time_s}", "%d/%m/%Y %H:%M")
    except ValueError:
        return None
    return {
        "done": m.group("box") == "☑",
        "date_str": date_s,
        "time_str": time_s,
        "due_dt": due_dt,
        "task_text": body_clean,
        "reminder_key": f"{date_s} {time_s}|{body_clean}",
    }


def extract_active_reminders(full_text):
    """Trích xuất danh sách các lịch hẹn CHƯA hoàn thành (☐) trong toàn bộ tờ Note."""
    results = []
    for idx, ln in enumerate((full_text or "").splitlines(), start=1):
        info = parse_reminder_from_line(ln)
        if info is not None and not info["done"]:
            info["line_no"] = idx
            results.append(info)
    return results


def toggle_checkbox_in_line(line):
    """Đảo ☐ -> ☑ (kèm thùng rác đỏ ở cuối câu) và ☑ -> ☐ (gỡ thùng rác)."""
    stripped = line.lstrip(" ")
    leading_len = len(line) - len(stripped)
    prefix = line[:leading_len]
    if stripped.startswith("☐"):
        body = _strip_trailing_trash(stripped[1:])
        return f"{prefix}☑{body}{TRASH_SUFFIX}"
    if stripped.startswith("☑"):
        body = _strip_trailing_trash(stripped[1:])
        return f"{prefix}☐{body}"
    return line


def compute_task_progress(full_text):
    """Đếm (số_mục_đã_xong_☑, tổng_số_mục_☐_và_☑) trong tờ ghi chú hiện tại."""
    done_cnt = 0
    todo_cnt = 0
    for ln in (full_text or "").splitlines():
        s = ln.lstrip(" ")
        if s.startswith("☑"):
            done_cnt += 1
        elif s.startswith("☐"):
            todo_cnt += 1
    return done_cnt, done_cnt + todo_cnt


def remove_completed_lines(full_text):
    """Xóa các dòng bắt đầu bằng ☑, giữ nguyên dòng ☐ và ghi chú tự do."""
    lines = (full_text or "").splitlines()
    kept = []
    removed = 0
    for ln in lines:
        if ln.lstrip(" ").startswith("☑"):
            removed += 1
        else:
            kept.append(ln)
    return "\n".join(kept), removed


def save_state_atomic(storage_path, state_dict):
    """Lưu file JSON an toàn (atomic write + fsync) chống hỏng dữ liệu khi mất điện."""
    folder = os.path.dirname(os.path.abspath(storage_path))
    os.makedirs(folder, exist_ok=True)
    tmp_path = storage_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state_dict, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, storage_path)

    if os.path.abspath(storage_path) == os.path.abspath(DEFAULT_STORAGE_PATH):
        txt_tmp = PLAIN_TEXT_MIRROR_PATH + ".tmp"
        tabs_data = state_dict.get("tabs")
        if isinstance(tabs_data, list) and len(tabs_data) > 1:
            mirror_body = "\n\n".join(
                f"=== [{t.get('title', 'Tờ')}] ===\n{t.get('content', '')}" for t in tabs_data
            )
        else:
            mirror_body = state_dict.get("content", "")
        with open(txt_tmp, "w", encoding="utf-8") as tf:
            tf.write(mirror_body)
            tf.flush()
        os.replace(txt_tmp, PLAIN_TEXT_MIRROR_PATH)


def _sanitize_bmp_for_tk_text(content_str):
    """Chuyển mọi ký tự ngoài BMP (> U+FFFF) về ký tự BMP 16-bit chuẩn cho Tcl/Tk 8.6."""
    if not content_str:
        return ""
    text = content_str.replace(LEGACY_ASTRAL_TRASH, TRASH_CHAR)
    text = text.replace(LEGACY_ASTRAL_BELL, BELL_CHAR)
    text = text.replace("\U0001f3a4", "♦").replace("\U0001f399", LIVE_PREFIX_CHAR)
    return "".join(ch for ch in text if ord(ch) <= 0xFFFF and not (0xD800 <= ord(ch) <= 0xDFFF))


DEFAULT_STARTER_CONTENT_VI = (
    "☐ Bấm nút Nói (F2) để đọc ghi chú tiếng Việt\n"
    f"☐ {BELL_CHAR} 15/07/2026 • 08:30 — Đi xem Triển lãm"
)
DEFAULT_STARTER_CONTENT_EN = (
    "☐ Press Speak (F2) to dictate a voice note\n"
    f"☐ {BELL_CHAR} 15/07/2026 • 08:30 — Visit Tech Exhibition"
)


def load_state(storage_path):
    """Đọc trạng thái ghi chú (tự nâng cấp dữ liệu cũ sang kiến trúc nhiều Tab không mất 1 chữ nào)."""
    default_content = DEFAULT_STARTER_CONTENT_VI
    default_state = {
        "content": default_content,
        "tabs": [{"title": "Việc chính", "content": default_content}],
        "active_tab": 0,
        "lang": "vi",
        "shaded": False,
        "topmost": True,
        "theme": "yellow",
        "geometry": "390x485+80+80",
        "mic_id": None,
        "quote_index": 0,
        "quote_day": date.today().isoformat(),
        "fired_reminders": [],
    }
    if not os.path.exists(storage_path):
        return default_state
    try:
        if os.path.getsize(storage_path) == 0:
            logger.warning("File trạng thái 0 byte, khởi tạo mặc định: %s", storage_path)
            return default_state
        with open(storage_path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if not isinstance(loaded, dict):
            return default_state
        merged = dict(default_state)
        merged.update(loaded)
        merged["lang"] = normalize_lang(merged.get("lang", "vi"))
        merged["content"] = _sanitize_bmp_for_tk_text(merged.get("content", ""))

        raw_tabs = loaded.get("tabs")
        clean_tabs = []
        if isinstance(raw_tabs, list):
            for idx, item in enumerate(raw_tabs):
                if isinstance(item, dict):
                    fb_title = tr(merged["lang"], "tab_new_prefix", n=idx + 1)
                    t_title = _sanitize_bmp_for_tk_text(str(item.get("title", "")).strip())[:24] or fb_title
                    t_body = _sanitize_bmp_for_tk_text(str(item.get("content", "")))
                    clean_tabs.append({"title": t_title, "content": t_body})
        if not clean_tabs:
            clean_tabs = [{"title": tr(merged["lang"], "tab_default_main"), "content": merged["content"]}]

        act_idx = merged.get("active_tab", 0)
        if not isinstance(act_idx, int):
            act_idx = 0
        act_idx = max(0, min(len(clean_tabs) - 1, act_idx))

        merged["tabs"] = clean_tabs
        merged["active_tab"] = act_idx
        merged["content"] = clean_tabs[act_idx]["content"]
        merged["shaded"] = bool(merged.get("shaded", False))

        if not isinstance(merged.get("fired_reminders"), list):
            merged["fired_reminders"] = []
        if not isinstance(merged.get("quote_index"), int):
            merged["quote_index"] = 0
        return merged
    except Exception as exc:
        logger.warning("Không đọc được %s (%s), dùng mặc định", storage_path, exc)
        return default_state


# ============================================================================
# 4. ROUNDED PILL BUTTONS, WINDOWS CALENDAR POPUP & STICKY NOTE V2 UI
# ============================================================================
THEMES = {
    "yellow": {
        "dot": "#FACC15",
        "bg": "#FFFDF0",
        "border": "#E5D487",
        "rim_border": "#D8C269",
        "header": "#F7E695",
        "header_fg": "#1F1F1F",
        "toolbar": "#FBF1BE",
        "tool_border": "#EFE09E",
        "text_bg": "#FFFDF0",
        "fg": "#1F1F1F",
        "done_fg": "#8C856B",
        "trash_fg": "#D92D20",
        "live_fg": "#0E7490",
        "btn_bg": "#EAD682",
        "btn_hover": "#E2CA66",
        "btn_fg": "#1F1F1F",
        "cal_btn_bg": "#FEF3C7",
        "cal_btn_hover": "#FDE68A",
        "cal_btn_border": "#F59E0B",
        "cal_btn_fg": "#B45309",
        "badge_bg": "#FEF3C7",
        "badge_fg": "#B45309",
        "overdue_bg": "#FEE2E2",
        "overdue_fg": "#B91C1C",
        "quote_bg": "#FAF0BE",
        "quote_fg": "#1C180E",
        "quote_card_bg": "#F7ECC2",
        "quote_card_border": "#F7ECC2",
        "quote_spine": "#C2410C",
        "quote_author_fg": "#8A733E",
        "tab_strip_bg": "#F8ECB2",
        "tab_idle_fg": "#6B5E31",
        "progress_fill": "#16A34A",
        "status_bg": "#F2E29B",
        "status_fg": "#575138",
        "mic_idle_bg": "#1B873F",
        "mic_idle_hover": "#156F33",
        "mic_idle_fg": "#FFFFFF",
        "mic_rec_bg": "#D92D20",
        "pin_on_bg": "#D97706",
        "pin_on_fg": "#FFFFFF",
        "insert_bg": "#1F1F1F",
    },
    "mint": {
        "dot": "#4ADE80",
        "bg": "#F2FBF6",
        "border": "#9ADBB8",
        "rim_border": "#82CFA6",
        "header": "#B9EBD0",
        "header_fg": "#14291E",
        "toolbar": "#DCF5E7",
        "tool_border": "#BEE6D0",
        "text_bg": "#F2FBF6",
        "fg": "#14291E",
        "done_fg": "#6D8C7B",
        "trash_fg": "#D92D20",
        "live_fg": "#0369A1",
        "btn_bg": "#BDE8D1",
        "btn_hover": "#A5DFC0",
        "btn_fg": "#14291E",
        "cal_btn_bg": "#FEF3C7",
        "cal_btn_hover": "#FDE68A",
        "cal_btn_border": "#F59E0B",
        "cal_btn_fg": "#B45309",
        "badge_bg": "#FEF3C7",
        "badge_fg": "#B45309",
        "overdue_bg": "#FEE2E2",
        "overdue_fg": "#B91C1C",
        "quote_bg": "#E1F6EA",
        "quote_fg": "#11281B",
        "quote_card_bg": "#E1F6EA",
        "quote_card_border": "#E1F6EA",
        "quote_spine": "#15803D",
        "quote_author_fg": "#537A64",
        "tab_strip_bg": "#CDEEDB",
        "tab_idle_fg": "#2D5E44",
        "progress_fill": "#16A34A",
        "status_bg": "#CBEEDB",
        "status_fg": "#28543C",
        "mic_idle_bg": "#15803D",
        "mic_idle_hover": "#166534",
        "mic_idle_fg": "#FFFFFF",
        "mic_rec_bg": "#D92D20",
        "pin_on_bg": "#D97706",
        "pin_on_fg": "#FFFFFF",
        "insert_bg": "#14291E",
    },
    "sky": {
        "dot": "#38BDF8",
        "bg": "#F2F9FE",
        "border": "#9BD2F5",
        "rim_border": "#7DC2EE",
        "header": "#BAE2FC",
        "header_fg": "#0F2537",
        "toolbar": "#DDF0FD",
        "tool_border": "#C0E2FA",
        "text_bg": "#F2F9FE",
        "fg": "#0F2537",
        "done_fg": "#6B8599",
        "trash_fg": "#D92D20",
        "live_fg": "#0E7490",
        "btn_bg": "#C2E3FB",
        "btn_hover": "#ABD8F9",
        "btn_fg": "#0F2537",
        "cal_btn_bg": "#FEF3C7",
        "cal_btn_hover": "#FDE68A",
        "cal_btn_border": "#F59E0B",
        "cal_btn_fg": "#B45309",
        "badge_bg": "#FEF3C7",
        "badge_fg": "#B45309",
        "overdue_bg": "#FEE2E2",
        "overdue_fg": "#B91C1C",
        "quote_bg": "#E3F2FD",
        "quote_fg": "#0D2436",
        "quote_card_bg": "#E3F2FD",
        "quote_card_border": "#E3F2FD",
        "quote_spine": "#0284C7",
        "quote_author_fg": "#4F7594",
        "tab_strip_bg": "#CDE8FC",
        "tab_idle_fg": "#24557A",
        "progress_fill": "#0284C7",
        "status_bg": "#CCE8FC",
        "status_fg": "#1E496B",
        "mic_idle_bg": "#1B873F",
        "mic_idle_hover": "#156F33",
        "mic_idle_fg": "#FFFFFF",
        "mic_rec_bg": "#D92D20",
        "pin_on_bg": "#D97706",
        "pin_on_fg": "#FFFFFF",
        "insert_bg": "#0F2537",
    },
    "dark": {
        "dot": "#27292D",
        "bg": "#1E1F22",
        "border": "#383A40",
        "rim_border": "#454852",
        "header": "#2B2D31",
        "header_fg": "#F2F3F5",
        "toolbar": "#26282C",
        "tool_border": "#34373C",
        "text_bg": "#1E1F22",
        "fg": "#F2F3F5",
        "done_fg": "#72767D",
        "trash_fg": "#F87171",
        "live_fg": "#38BDF8",
        "btn_bg": "#383A40",
        "btn_hover": "#474A52",
        "btn_fg": "#F2F3F5",
        "cal_btn_bg": "#452B0B",
        "cal_btn_hover": "#5C390E",
        "cal_btn_border": "#D97706",
        "cal_btn_fg": "#FBBF24",
        "badge_bg": "#452B0B",
        "badge_fg": "#FBBF24",
        "overdue_bg": "#4C1D1D",
        "overdue_fg": "#FCA5A5",
        "quote_bg": "#25272B",
        "quote_fg": "#F3F4F6",
        "quote_card_bg": "#26282E",
        "quote_card_border": "#26282E",
        "quote_spine": "#EA580C",
        "quote_author_fg": "#8E95A2",
        "tab_strip_bg": "#222428",
        "tab_idle_fg": "#949BA4",
        "progress_fill": "#22C55E",
        "status_bg": "#2B2D31",
        "status_fg": "#949BA4",
        "mic_idle_bg": "#23A55A",
        "mic_idle_hover": "#1E8E4C",
        "mic_idle_fg": "#FFFFFF",
        "mic_rec_bg": "#F23F43",
        "pin_on_bg": "#D97706",
        "pin_on_fg": "#FFFFFF",
        "insert_bg": "#F2F3F5",
    },
}


def _hex_to_rgb(hex_col):
    h = hex_col.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _png_chunk(tag, payload):
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def _encode_rgb_png_b64(width, height, raw_scanlines):
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw_scanlines), 6))
        + _png_chunk(b"IEND", b"")
    )
    return base64.b64encode(png)


def _get_tk_cache(widget, attr_name):
    top = widget.winfo_toplevel()
    cache = getattr(top, attr_name, None)
    if cache is None:
        cache = {}
        setattr(top, attr_name, cache)
    return cache


def _load_asset_photo(widget, filename):
    cache = _get_tk_cache(widget, "_vn_asset_cache")
    if filename in cache:
        return cache[filename]
    full_path = os.path.join(ASSETS_DIR, filename)
    photo = None
    if os.path.exists(full_path):
        try:
            photo = tk.PhotoImage(master=widget.winfo_toplevel(), file=full_path)
        except tk.TclError as exc:
            logger.debug("Không nạp được icon %s: %s", filename, exc)
    cache[filename] = photo
    return photo


def _get_aa_pill_photo(widget, width, height, radius, bg_hex, fill_hex, outline_hex="", border_w=1.0):
    """Sinh ảnh nút bo góc khử răng cưa sub-pixel (Signed Distance Field) siêu mịn, 0 thư viện ngoài."""
    cache = _get_tk_cache(widget, "_vn_sdf_cache")
    key = ("pill", width, height, radius, bg_hex, fill_hex, outline_hex, border_w)
    if key in cache:
        return cache[key]

    bg_r, bg_g, bg_b = _hex_to_rgb(bg_hex)
    fl_r, fl_g, fl_b = _hex_to_rgb(fill_hex)
    has_border = bool(outline_hex and outline_hex != fill_hex and border_w > 0)
    bd_r, bd_g, bd_b = _hex_to_rgb(outline_hex) if has_border else (fl_r, fl_g, fl_b)

    cx = width * 0.5
    cy = height * 0.5
    hx = cx - 1.0
    hy = cy - 1.0
    rad = min(float(radius), hx, hy)
    ix = hx - rad
    iy = hy - rad

    raw = bytearray()
    hypot = math.hypot
    for py in range(height):
        raw.append(0)
        dy = abs((py + 0.5) - cy) - iy
        if dy < 0.0:
            dy = 0.0
        for px in range(width):
            dx = abs((px + 0.5) - cx) - ix
            if dx < 0.0:
                dx = 0.0
            dist = hypot(dx, dy) - rad
            if dist >= 0.55:
                raw.extend((bg_r, bg_g, bg_b))
            else:
                outer_a = 0.5 - dist
                if outer_a > 1.0:
                    outer_a = 1.0
                elif outer_a < 0.0:
                    outer_a = 0.0

                if has_border:
                    inner_d = dist + border_w
                    inner_a = 0.5 - inner_d
                    if inner_a > 1.0:
                        inner_a = 1.0
                    elif inner_a < 0.0:
                        inner_a = 0.0
                    in_r = int(bd_r + (fl_r - bd_r) * inner_a + 0.5)
                    in_g = int(bd_g + (fl_g - bd_g) * inner_a + 0.5)
                    in_b = int(bd_b + (fl_b - bd_b) * inner_a + 0.5)
                else:
                    in_r, in_g, in_b = fl_r, fl_g, fl_b

                r_out = int(bg_r + (in_r - bg_r) * outer_a + 0.5)
                g_out = int(bg_g + (in_g - bg_g) * outer_a + 0.5)
                b_out = int(bg_b + (in_b - bg_b) * outer_a + 0.5)
                raw.extend((r_out, g_out, b_out))

    photo = tk.PhotoImage(master=widget.winfo_toplevel(), data=_encode_rgb_png_b64(width, height, raw))
    cache[key] = photo
    return photo


def _get_aa_dots_strip_photo(widget, bg_hex, active_theme):
    """Sinh dải 4 chấm tròn đổi màu giấy khử răng cưa mịn tuyệt đối."""
    cache = _get_tk_cache(widget, "_vn_sdf_cache")
    key = ("dots", bg_hex, active_theme)
    if key in cache:
        return cache[key]

    width, height = 80, 20
    bg_r, bg_g, bg_b = _hex_to_rgb(bg_hex)
    order = ["yellow", "mint", "sky", "dark"]
    centers = [(10 + i * 20, 10.0, key_name) for i, key_name in enumerate(order)]
    is_dark_ui = active_theme == "dark"

    raw = bytearray()
    hypot = math.hypot
    for py in range(height):
        raw.append(0)
        yf = py + 0.5
        for px in range(width):
            xf = px + 0.5
            r_px, g_px, b_px = bg_r, bg_g, bg_b
            for cx, cy, t_key in centers:
                if abs(xf - cx) > 8.5 or abs(yf - cy) > 8.5:
                    continue
                dist = hypot(xf - cx, yf - cy)
                is_sel = t_key == active_theme
                outer_r = 7.0 if is_sel else 6.2
                bw = 1.8 if is_sel else 1.0
                d_edge = dist - outer_r
                if d_edge >= 0.55:
                    continue
                outer_a = min(1.0, max(0.0, 0.5 - d_edge))
                inner_a = min(1.0, max(0.0, 0.5 - (d_edge + bw)))
                fl_r, fl_g, fl_b = _hex_to_rgb(THEMES[t_key]["dot"])
                if is_sel:
                    bd_hex = "#FFFFFF" if is_dark_ui else "#1F2937"
                else:
                    bd_hex = "#94A3B8" if is_dark_ui else "#857F68"
                bd_r, bd_g, bd_b = _hex_to_rgb(bd_hex)
                in_r = int(bd_r + (fl_r - bd_r) * inner_a + 0.5)
                in_g = int(bd_g + (fl_g - bd_g) * inner_a + 0.5)
                in_b = int(bd_b + (fl_b - bd_b) * inner_a + 0.5)
                r_px = int(bg_r + (in_r - bg_r) * outer_a + 0.5)
                g_px = int(bg_g + (in_g - bg_g) * outer_a + 0.5)
                b_px = int(bg_b + (in_b - bg_b) * outer_a + 0.5)
                break
            raw.extend((r_px, g_px, b_px))

    photo = tk.PhotoImage(master=widget.winfo_toplevel(), data=_encode_rgb_png_b64(width, height, raw))
    cache[key] = photo
    return photo


class PillButton(tk.Canvas):
    """Nút bấm bo góc mịn SDF + hỗ trợ Icon đa sắc RGBA PNG và hiệu ứng Hover."""

    def __init__(
        self,
        parent,
        text,
        command,
        icon_asset=None,
        icon_char=None,
        width=78,
        height=28,
        radius=7,
    ):
        super().__init__(
            parent,
            width=width,
            height=height,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._text = text
        self._icon_asset = icon_asset
        self._icon_char = icon_char
        self._command = command
        self._btn_w = width
        self._btn_h = height
        self._btn_r = radius
        self._enabled = True
        self._hovered = False

        self._parent_bg = "#FBF1BE"
        self._fill = "#EAD682"
        self._hover_fill = "#E2CA66"
        self._fg = "#1F1F1F"
        self._outline = ""

        self._font_text = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self._font_icon = tkfont.Font(family="Segoe MDL2 Assets", size=9)

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self._redraw()

    def set_style(
        self,
        parent_bg,
        fill,
        hover_fill,
        fg,
        outline="",
        text=None,
        icon_asset=False,
        icon_char=False,
        enabled=True,
    ):
        self._parent_bg = parent_bg
        self._fill = fill
        self._hover_fill = hover_fill
        self._fg = fg
        self._outline = outline
        if text is not None:
            self._text = text
        if icon_asset is not False:
            self._icon_asset = icon_asset
        if icon_char is not False:
            self._icon_char = icon_char
        self._enabled = enabled
        self.config(bg=parent_bg, cursor="hand2" if enabled else "arrow")
        self._redraw()

    def _on_enter(self, _e):
        if self._enabled:
            self._hovered = True
            self._redraw()

    def _on_leave(self, _e):
        self._hovered = False
        self._redraw()

    def _on_click(self, event):
        if not self._enabled:
            return
        if 0 <= event.x <= self._btn_w and 0 <= event.y <= self._btn_h and self._command:
            self._command()

    def _redraw(self):
        self.delete("all")
        cur_fill = self._hover_fill if (self._hovered and self._enabled) else self._fill
        bg_photo = _get_aa_pill_photo(
            self,
            self._btn_w,
            self._btn_h,
            self._btn_r,
            self._parent_bg,
            cur_fill,
            outline_hex=self._outline,
            border_w=1.2 if self._outline else 0.0,
        )
        self.create_image(0, 0, anchor="nw", image=bg_photo)

        cy = self._btn_h // 2
        icon_photo = _load_asset_photo(self, self._icon_asset) if self._icon_asset else None
        if icon_photo is not None:
            iw = icon_photo.width()
            tw = self._font_text.measure(self._text) if self._text else 0
            gap = 5 if self._text else 0
            start_x = (self._btn_w - (iw + gap + tw)) // 2
            self.create_image(start_x + iw // 2, cy, image=icon_photo)
            if self._text:
                self.create_text(
                    start_x + iw + gap + tw // 2,
                    cy,
                    text=self._text,
                    fill=self._fg,
                    font=self._font_text,
                )
        elif self._icon_char:
            tw = self._font_text.measure(self._text)
            iw = self._font_icon.measure(self._icon_char)
            gap = 5 if self._text else 0
            start_x = (self._btn_w - (iw + gap + tw)) // 2
            self.create_text(
                start_x + iw // 2,
                cy,
                text=self._icon_char,
                fill=self._fg,
                font=self._font_icon,
            )
            if self._text:
                self.create_text(
                    start_x + iw + gap + tw // 2,
                    cy,
                    text=self._text,
                    fill=self._fg,
                    font=self._font_text,
                )
        else:
            self.create_text(
                self._btn_w // 2,
                cy,
                text=self._text,
                fill=self._fg,
                font=self._font_text,
            )


class LangSwitchPill(tk.Canvas):
    """Công tắc gạt ngôn ngữ [VI | EN] bo góc SDF khử răng cưa trên thanh tiêu đề."""

    def __init__(self, parent, command, lang="vi", width=48, height=20, radius=6):
        super().__init__(
            parent,
            width=width,
            height=height,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._command = command
        self._lang = normalize_lang(lang)
        self._pill_w = width
        self._pill_h = height
        self._pill_r = radius
        self._hovered = False

        self._parent_bg = "#F7E695"
        self._track_fill = "#EAD682"
        self._outline = "#D8C269"
        self._active_fill = "#1B873F"
        self._active_hover = "#156F33"
        self._inactive_fg = "#1F1F1F"
        self._font_lbl = tkfont.Font(family="Segoe UI", size=8, weight="bold")

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self._redraw()

    def set_style(self, parent_bg, track_fill, outline, active_fill, active_hover, inactive_fg, lang=None):
        self._parent_bg = parent_bg
        self._track_fill = track_fill
        self._outline = outline
        self._active_fill = active_fill
        self._active_hover = active_hover
        self._inactive_fg = inactive_fg
        if lang is not None:
            self._lang = normalize_lang(lang)
        self.config(bg=parent_bg)
        self._redraw()

    def _on_enter(self, _e):
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e):
        self._hovered = False
        self._redraw()

    def _on_click(self, event):
        if 0 <= event.x <= self._pill_w and 0 <= event.y <= self._pill_h and self._command:
            self._command()

    def _redraw(self):
        self.delete("all")
        track_photo = _get_aa_pill_photo(
            self,
            self._pill_w,
            self._pill_h,
            self._pill_r,
            self._parent_bg,
            self._track_fill,
            outline_hex=self._outline,
            border_w=1.0 if self._outline else 0.0,
        )
        self.create_image(0, 0, anchor="nw", image=track_photo)

        thumb_w = (self._pill_w - 4) // 2
        thumb_h = self._pill_h - 4
        thumb_fill = self._active_hover if self._hovered else self._active_fill
        thumb_photo = _get_aa_pill_photo(
            self,
            thumb_w,
            thumb_h,
            max(4, self._pill_r - 1),
            self._track_fill,
            thumb_fill,
        )
        is_en = self._lang == "en"
        thumb_x = (self._pill_w - 2 - thumb_w) if is_en else 2
        self.create_image(thumb_x, 2, anchor="nw", image=thumb_photo)

        cy = self._pill_h // 2
        vi_cx = 2 + thumb_w // 2
        en_cx = self._pill_w - 2 - thumb_w // 2
        self.create_text(
            vi_cx,
            cy,
            text="VI",
            fill="#FFFFFF" if not is_en else self._inactive_fg,
            font=self._font_lbl,
        )
        self.create_text(
            en_cx,
            cy,
            text="EN",
            fill="#FFFFFF" if is_en else self._inactive_fg,
            font=self._font_lbl,
        )


class WindowsCalendarDialog(tk.Toplevel):
    """Popup Lịch Tháng kiểu Windows (T2..CN / Mo..Su) để chọn ngày & giờ hẹn nhắc nhanh."""

    def __init__(
        self,
        parent_root,
        on_confirm,
        initial_date=None,
        initial_time="08:30",
        initial_task="",
        edit_line_no=None,
        topmost=True,
        lang="vi",
    ):
        super().__init__(parent_root)
        self.withdraw()
        self.on_confirm = on_confirm
        self.edit_line_no = edit_line_no
        self.lang = normalize_lang(lang)
        self.title(tr(self.lang, "cal_title"))
        self.resizable(False, False)
        self.configure(bg="#FFFFFF")
        if sys.platform == "win32":
            try:
                self.attributes("-toolwindow", True)
            except tk.TclError:
                pass
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(ICON_PATH)
            except tk.TclError:
                pass
        if topmost:
            self.attributes("-topmost", True)

        today = date.today()
        self.selected_date = initial_date or today
        self.view_year = self.selected_date.year
        self.view_month = self.selected_date.month

        self._font_hdr = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self._font_day = tkfont.Font(family="Segoe UI", size=9)
        self._font_day_bold = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self._font_icon = tkfont.Font(family="Segoe MDL2 Assets", size=9)

        self._build_dialog_ui(initial_time, initial_task)
        self._render_month_grid()
        self._position_beside_parent(parent_root)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._submit())
        self.deiconify()
        self.lift()
        self.task_entry.focus_set()
        self.task_entry.icursor(tk.END)

    def _position_beside_parent(self, parent_root):
        self.update_idletasks()
        dlg_w = 286
        dlg_h = 312
        px = parent_root.winfo_rootx()
        py = parent_root.winfo_rooty()
        pw = parent_root.winfo_width()
        scr_w = self.winfo_screenwidth()
        scr_h = self.winfo_screenheight()

        if px + pw + dlg_w + 12 <= scr_w:
            tx = px + pw + 8
        else:
            tx = max(10, px - dlg_w - 8)
        ty = min(max(20, py), scr_h - dlg_h - 50)
        self.geometry(f"{dlg_w}x{dlg_h}+{tx}+{ty}")

    def _build_dialog_ui(self, initial_time, initial_task):
        # Thanh đỉnh màu xanh dịu giống bản mẫu
        hdr = tk.Frame(self, bg="#EFF6FF", padx=10, pady=7)
        hdr.pack(side=tk.TOP, fill=tk.X)
        tk.Frame(self, bg="#DBEAFE", height=1).pack(side=tk.TOP, fill=tk.X)

        left_hdr = tk.Frame(hdr, bg="#EFF6FF")
        left_hdr.pack(side=tk.LEFT)
        tk.Label(left_hdr, text=CAL_CHAR, font=self._font_icon, bg="#EFF6FF", fg="#1E40AF").pack(side=tk.LEFT)
        self.hdr_title_lbl = tk.Label(
            left_hdr,
            text=f" {tr(self.lang, 'cal_title')}",
            font=self._font_hdr,
            bg="#EFF6FF",
            fg="#1E40AF",
        )
        self.hdr_title_lbl.pack(side=tk.LEFT)

        nav = tk.Frame(hdr, bg="#EFF6FF")
        nav.pack(side=tk.RIGHT)
        btn_prev = tk.Label(
            nav,
            text=" ‹ ",
            font=self._font_hdr,
            bg="#DBEAFE",
            fg="#1E3A8A",
            cursor="hand2",
            padx=3,
        )
        btn_prev.pack(side=tk.LEFT)
        btn_prev.bind("<Button-1>", lambda _e: self._shift_month(-1))

        self.month_lbl = tk.Label(
            nav,
            text="",
            font=self._font_hdr,
            bg="#EFF6FF",
            fg="#1E3A8A",
            width=12,
            cursor="hand2",
        )
        self.month_lbl.pack(side=tk.LEFT, padx=3)
        self.month_lbl.bind("<Button-1>", lambda _e: self._jump_today())

        btn_next = tk.Label(
            nav,
            text=" › ",
            font=self._font_hdr,
            bg="#DBEAFE",
            fg="#1E3A8A",
            cursor="hand2",
            padx=3,
        )
        btn_next.pack(side=tk.LEFT)
        btn_next.bind("<Button-1>", lambda _e: self._shift_month(1))

        # Lưới thứ trong tuần + các ngày
        cal_wrap = tk.Frame(self, bg="#FFFFFF", padx=10, pady=6)
        cal_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        weekdays = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"] if self.lang == "en" else ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
        self._weekday_labels = []
        for col, wd in enumerate(weekdays):
            cal_wrap.columnconfigure(col, weight=1)
            fg_col = "#DC2626" if col == 6 else "#64748B"
            w_lbl = tk.Label(
                cal_wrap,
                text=wd,
                font=self._font_hdr,
                bg="#FFFFFF",
                fg=fg_col,
                pady=2,
            )
            w_lbl.grid(row=0, column=col, sticky="nsew")
            self._weekday_labels.append(w_lbl)

        self.grid_frame = tk.Frame(cal_wrap, bg="#FFFFFF")
        self.grid_frame.grid(row=1, column=0, columnspan=7, sticky="nsew", pady=(2, 0))
        for col in range(7):
            self.grid_frame.columnconfigure(col, weight=1)

        # Khung chọn giờ + nội dung dưới đáy
        tk.Frame(self, bg="#E2E8F0", height=1).pack(side=tk.TOP, fill=tk.X)
        bottom = tk.Frame(self, bg="#F8FAFC", padx=10, pady=8)
        bottom.pack(side=tk.BOTTOM, fill=tk.X)

        row_dt = tk.Frame(bottom, bg="#F8FAFC")
        row_dt.pack(side=tk.TOP, fill=tk.X, pady=(0, 6))

        self.dt_caption_lbl = tk.Label(
            row_dt,
            text=tr(self.lang, "cal_date_time"),
            font=self._font_day,
            bg="#F8FAFC",
            fg="#475569",
        )
        self.dt_caption_lbl.pack(side=tk.LEFT)

        self.sel_badge = tk.Label(
            row_dt,
            text=self.selected_date.strftime("%d/%m/%Y"),
            font=self._font_day_bold,
            bg="#DBEAFE",
            fg="#1D4ED8",
            padx=7,
            pady=2,
        )
        self.sel_badge.pack(side=tk.LEFT, padx=(6, 6))

        self.time_entry = tk.Entry(
            row_dt,
            font=self._font_day_bold,
            width=6,
            justify="center",
            relief=tk.SOLID,
            bd=1,
            bg="#FFFFFF",
            fg="#0F172A",
        )
        self.time_entry.insert(0, initial_time or "08:30")
        self.time_entry.pack(side=tk.LEFT)

        row_task = tk.Frame(bottom, bg="#F8FAFC")
        row_task.pack(side=tk.TOP, fill=tk.X)

        self.task_entry = tk.Entry(
            row_task,
            font=self._font_day,
            relief=tk.SOLID,
            bd=1,
            bg="#FFFFFF",
            fg="#0F172A",
        )
        if initial_task:
            self.task_entry.insert(0, initial_task)
        self.task_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3, padx=(0, 6))

        btn_text = tr(self.lang, "cal_save") if self.edit_line_no is not None else tr(self.lang, "cal_add")
        self.submit_btn = tk.Button(
            row_task,
            text=btn_text,
            font=self._font_hdr,
            bg="#2563EB",
            fg="#FFFFFF",
            activebackground="#1D4ED8",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=9,
            pady=3,
            cursor="hand2",
            command=self._submit,
        )
        self.submit_btn.pack(side=tk.RIGHT)

    def _jump_today(self):
        td = date.today()
        self.selected_date = td
        self.view_year = td.year
        self.view_month = td.month
        self.sel_badge.config(text=td.strftime("%d/%m/%Y"))
        self._render_month_grid()

    def _shift_month(self, delta):
        m = self.view_month + delta
        y = self.view_year
        if m < 1:
            m = 12
            y -= 1
        elif m > 12:
            m = 1
            y += 1
        self.view_year = y
        self.view_month = m
        self._render_month_grid()

    def _select_day(self, day_num):
        self.selected_date = date(self.view_year, self.view_month, day_num)
        self.sel_badge.config(text=self.selected_date.strftime("%d/%m/%Y"))
        self._render_month_grid()

    def set_language(self, lang_code):
        self.lang = normalize_lang(lang_code)
        if not self.winfo_exists():
            return
        self.title(tr(self.lang, "cal_title"))
        self.hdr_title_lbl.config(text=f" {tr(self.lang, 'cal_title')}")
        self.dt_caption_lbl.config(text=tr(self.lang, "cal_date_time"))
        btn_text = tr(self.lang, "cal_save") if self.edit_line_no is not None else tr(self.lang, "cal_add")
        self.submit_btn.config(text=btn_text)
        wds = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"] if self.lang == "en" else ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
        for col, wd in enumerate(wds):
            if col < len(self._weekday_labels):
                self._weekday_labels[col].config(text=wd)
        self._render_month_grid()

    def _render_month_grid(self):
        if self.lang == "en":
            self.month_lbl.config(text=f"{EN_MONTH_SHORT[self.view_month]} {self.view_year}")
        else:
            self.month_lbl.config(text=f"Tháng {self.view_month} / {self.view_year}")
        for child in self.grid_frame.winfo_children():
            child.destroy()

        cal = calendar.Calendar(firstweekday=0)
        weeks = cal.monthdayscalendar(self.view_year, self.view_month)
        today = date.today()

        for r_idx, week in enumerate(weeks):
            for c_idx, day_num in enumerate(week):
                if day_num == 0:
                    tk.Label(self.grid_frame, text=" ", bg="#FFFFFF", pady=3).grid(
                        row=r_idx, column=c_idx, sticky="nsew"
                    )
                    continue
                cur_d = date(self.view_year, self.view_month, day_num)
                is_sel = cur_d == self.selected_date
                is_today = cur_d == today
                if is_sel:
                    bg_c, fg_c, fnt = "#2563EB", "#FFFFFF", self._font_day_bold
                elif is_today:
                    bg_c, fg_c, fnt = "#DBEAFE", "#1D4ED8", self._font_day_bold
                else:
                    bg_c = "#FFFFFF"
                    fg_c = "#DC2626" if c_idx == 6 else "#1E293B"
                    fnt = self._font_day

                cell = tk.Label(
                    self.grid_frame,
                    text=str(day_num),
                    font=fnt,
                    bg=bg_c,
                    fg=fg_c,
                    pady=3,
                    cursor="hand2",
                )
                cell.grid(row=r_idx, column=c_idx, padx=1, pady=1, sticky="nsew")
                cell.bind("<Button-1>", lambda _e, dn=day_num: self._select_day(dn))

    def _submit(self):
        date_s = self.selected_date.strftime("%d/%m/%Y")
        time_s = normalize_time_str(self.time_entry.get(), default="08:30")
        task_s = self.task_entry.get().strip() or tr(self.lang, "cal_default_task")
        if self.on_confirm:
            self.on_confirm(date_s, time_s, task_s, self.edit_line_no)
        self.destroy()


class VoiceNoteApp:
    STATE_IDLE = "idle"
    STATE_RECORDING = "recording"
    STATE_TRANSCRIBING = "transcribing"

    def __init__(
        self,
        root,
        storage_path=DEFAULT_STORAGE_PATH,
        enable_tray=True,
        frameless=False,
        hide_from_taskbar=True,
        lang=None,
        autostart_reg_subkey=AUTOSTART_REG_SUBKEY,
    ):
        self.root = root
        self.storage_path = storage_path
        self._autostart_reg_subkey = autostart_reg_subkey
        self._header_menu_vars = ()
        self._header_popup_menu = None
        self.enable_tray = bool(enable_tray and sys.platform == "win32")
        self._frameless_enabled = bool(frameless and sys.platform == "win32")
        self._hide_from_taskbar = bool(hide_from_taskbar and sys.platform == "win32")
        if self._frameless_enabled:
            self.root.overrideredirect(True)
        if self._hide_from_taskbar:
            try:
                self.root.attributes("-toolwindow", True)
            except tk.TclError:
                pass

        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._voice_state = self.STATE_IDLE
        self._session_id = 0
        self._recorder = None
        self._live_thread = None
        self._stream_state = {}
        self._live_active = False
        self._pre_live_content = ""
        self._rec_start_time = 0.0
        self._last_peak = 0

        self._timer_after_id = None
        self._save_after_id = None
        self._reminder_after_id = None
        self._cal_dialog = None
        self._tray = None
        self._tray_hint_shown = False
        self._last_tray_toggle_ts = 0.0
        self._destroyed = False
        self._rounded_rim = Win32RoundedRim() if self._frameless_enabled else None

        self.quotes = load_sage_quotes()
        self.saved = load_state(self.storage_path)
        self.lang = normalize_lang(lang if lang is not None else self.saved.get("lang", "vi"))
        self._active_rec_lang = self.lang

        self.theme_name = self.saved.get("theme", "yellow")
        if self.theme_name not in THEMES:
            self.theme_name = "yellow"
        self.is_topmost = bool(self.saved.get("topmost", True))
        self.fired_reminders = set(self.saved.get("fired_reminders", []))

        self.tabs = [dict(t) for t in self.saved.get("tabs", [])]
        if not self.tabs:
            self.tabs = [{"title": tr(self.lang, "tab_default_main"), "content": self.saved.get("content", "")}]
        if lang is not None:
            self._localize_untouched_starter_tabs(self.lang)
        self.active_tab_index = max(0, min(len(self.tabs) - 1, int(self.saved.get("active_tab", 0))))
        self.is_shaded = False
        geom_init = self.saved.get("geometry") or "385x460+80+80"
        m_geom = re.match(r"^(\d+)x(\d+)", str(geom_init))
        self._expanded_height = max(310, int(m_geom.group(2))) if m_geom else 460
        self._quote_hovered = False
        self._tab_hitboxes = []
        self._plus_hitbox = None
        self._rename_entry = None
        self._content_loaded = False

        # Tự đổi sang câu Thánh Nhân tiếp theo mỗi khi bước sang ngày mới
        today_iso = date.today().isoformat()
        saved_idx = int(self.saved.get("quote_index", 0))
        if self.saved.get("quote_day") != today_iso and self.quotes:
            saved_idx = (saved_idx + 1) % len(self.quotes)
        self.quote_index = saved_idx % max(1, len(self.quotes))
        self.quote_day = today_iso

        self.mics = list_microphones()
        saved_mic = self.saved.get("mic_id")
        valid_ids = {m[0] for m in self.mics}
        if saved_mic in valid_ids:
            self.mic_id = saved_mic
        else:
            self.mic_id = choose_preferred_mic_id(self.mics)

        self._build_ui()
        self._apply_theme()
        self._load_initial_content()
        self._bind_shortcuts()

        if self.enable_tray:
            self._tray = Win32TrayNotifier(
                icon_path=ICON_PATH,
                on_open_callback=lambda: self.root.after(0, self.restore_window),
                on_toggle_callback=lambda: self.root.after(0, self.toggle_from_tray),
                on_mic_callback=lambda: self.root.after(0, self._tray_open_and_record),
                on_calendar_callback=lambda: self.root.after(0, self._tray_open_and_calendar),
                on_lang_callback=lambda: self.root.after(0, self.toggle_language),
                on_autostart_callback=lambda: self.root.after(0, self.toggle_autostart),
                on_quit_callback=lambda: self.root.after(0, self.shutdown_cleanly),
                is_visible_getter=self.is_hwnd_visible_threadsafe,
                is_autostart_getter=self.is_autostart_active,
                lang=self.lang,
            )
            self._tray.start()

        self._schedule_reminder_tick()

    def is_autostart_active(self):
        return is_autostart_enabled(reg_subkey=self._autostart_reg_subkey)

    def set_autostart(self, enabled, announce=True):
        target = bool(enabled)
        ok = set_autostart_enabled(target, reg_subkey=self._autostart_reg_subkey)
        actual = self.is_autostart_active()
        success = bool(ok and (actual == target))
        if announce and self._root_alive():
            if success:
                msg_key = "status_autostart_on" if target else "status_autostart_off"
                self.set_status(tr(self.lang, msg_key))
            else:
                self.set_status(tr(self.lang, "err_autostart"))
        return success

    def toggle_autostart(self):
        return self.set_autostart(not self.is_autostart_active(), announce=True)

    def _show_header_context_menu(self, event):
        if not self._root_alive():
            return
        if self._header_popup_menu is not None:
            try:
                if self._header_popup_menu.winfo_exists():
                    self._header_popup_menu.destroy()
            except tk.TclError:
                pass
            self._header_popup_menu = None
        menu = tk.Menu(self.root, tearoff=0)
        self._header_popup_menu = menu
        auto_var = tk.BooleanVar(master=self.root, value=self.is_autostart_active())
        pin_var = tk.BooleanVar(master=self.root, value=bool(self.is_topmost))
        self._header_menu_vars = (auto_var, pin_var)
        menu.add_checkbutton(
            label=tr(self.lang, "tray_autostart"),
            variable=auto_var,
            command=lambda: self.set_autostart(auto_var.get(), announce=True),
        )
        menu.add_checkbutton(
            label=tr(self.lang, "menu_topmost"),
            variable=pin_var,
            command=self.toggle_topmost,
        )
        menu.add_command(
            label=tr(self.lang, "tray_lang_switch"),
            command=self.toggle_language,
        )
        menu.add_separator()
        if self._tray is not None:
            menu.add_command(
                label=tr(self.lang, "tray_hide"),
                command=self.hide_to_tray,
            )
        menu.add_command(
            label=tr(self.lang, "tray_quit"),
            command=self.shutdown_cleanly,
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def get_speech_locale(self):
        return SPEECH_LOCALE_BY_LANG.get(self.lang, "vi-VN")

    def _localize_untouched_starter_tabs(self, target_lang):
        """Chỉ dịch tiêu đề Tab mặc định & đoạn hướng dẫn mẫu nếu người dùng chưa hề gõ sửa nội dung riêng."""
        swapped_active = False
        if len(self.tabs) == 1:
            t0 = self.tabs[0].get("title", "")
            if target_lang == "en" and t0 == "Việc chính":
                self.tabs[0]["title"] = "Main"
            elif target_lang == "vi" and t0 == "Main":
                self.tabs[0]["title"] = "Việc chính"
        for idx, tab_obj in enumerate(self.tabs):
            cur_body = (tab_obj.get("content") or "").strip()
            if target_lang == "en" and cur_body == DEFAULT_STARTER_CONTENT_VI.strip():
                tab_obj["content"] = DEFAULT_STARTER_CONTENT_EN
                if idx == self.active_tab_index:
                    swapped_active = True
            elif target_lang == "vi" and cur_body == DEFAULT_STARTER_CONTENT_EN.strip():
                tab_obj["content"] = DEFAULT_STARTER_CONTENT_VI
                if idx == self.active_tab_index:
                    swapped_active = True
        return swapped_active

    def set_language(self, new_lang, announce=True):
        target = normalize_lang(new_lang)
        if self._voice_state != self.STATE_IDLE or self._live_active:
            if announce:
                self.set_status(tr(self.lang, "status_finish_rec_first"))
            return False
        self._commit_inline_tab_rename()
        self._sync_active_tab_buffer()
        changed = target != self.lang
        self.lang = target
        swapped_active = self._localize_untouched_starter_tabs(target)
        if swapped_active and self._content_loaded and self._root_alive():
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", self.tabs[self.active_tab_index]["content"])
            self.text.edit_reset()

        if self._root_alive():
            self.root.title(tr(self.lang, "window_title"))
            self._apply_theme()
            if self._cal_dialog is not None and self._cal_dialog.winfo_exists():
                self._cal_dialog.set_language(self.lang)
            if self._tray is not None:
                self._tray.set_language(self.lang)
            if announce and changed:
                self.set_status(tr(self.lang, "status_lang_switched"))
            else:
                self.set_status(self._default_status_text())
        if changed:
            self._schedule_save()
        return True

    def toggle_language(self):
        next_lang = "en" if self.lang == "vi" else "vi"
        return self.set_language(next_lang, announce=True)

    def _build_ui(self):
        self.root.title(tr(self.lang, "window_title"))
        if os.path.exists(ICON_PATH):
            try:
                self.root.iconbitmap(ICON_PATH)
            except tk.TclError as exc:
                logger.warning("Không gắn được icon cửa sổ: %s", exc)

        geom = self.saved.get("geometry") or "385x460+80+80"
        self._top_hwnd = None
        self._drag_origin = None
        self._resize_origin = None
        try:
            self.root.geometry(geom)
        except tk.TclError:
            self.root.geometry("385x460+80+80")
        self.root.minsize(335, 310)
        self.root.attributes("-topmost", self.is_topmost)

        avail_fams = set(tkfont.families(self.root))
        serif_fam = (
            "Cambria"
            if "Cambria" in avail_fams
            else ("Georgia" if "Georgia" in avail_fams else "Segoe UI")
        )
        self.font_header = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.font_win_ctrl = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.font_tab_active = tkfont.Font(family="Segoe UI", size=8, weight="bold")
        self.font_tab_idle = tkfont.Font(family="Segoe UI", size=8)
        self.font_main = tkfont.Font(family="Segoe UI", size=11)
        self.font_strike = tkfont.Font(family="Segoe UI", size=11, overstrike=True)
        self.font_badge = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.font_trash = tkfont.Font(family="Segoe MDL2 Assets", size=11)
        self.font_bell_inline = tkfont.Font(family="Segoe MDL2 Assets", size=10)
        self.font_live = tkfont.Font(family="Segoe UI", size=11, slant="italic")
        self.font_quote = tkfont.Font(family=serif_fam, size=10, weight="bold", slant="italic")
        self.font_quote_mark = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self.font_quote_author = tkfont.Font(family="Segoe UI", size=8, weight="normal")
        self.font_status = tkfont.Font(family="Segoe UI", size=8)
        self.font_status_bold = tkfont.Font(family="Segoe UI", size=8, weight="bold")
        self.font_mdl_small = tkfont.Font(family="Segoe MDL2 Assets", size=9)

        # Khung viền mảnh 1px ôm trọn tờ giấy như Sticky Notes thật (không còn khung trắng Windows)
        self.outer_border = tk.Frame(self.root, padx=1, pady=1, bd=0)
        self.outer_border.pack(fill=tk.BOTH, expand=True)

        self.body_wrap = tk.Frame(self.outer_border, bd=0)
        self.body_wrap.pack(fill=tk.BOTH, expand=True)

        # 1. DẢI ĐỈNH STICKY NOTES (Kéo thả + Nhấp đúp cuộn gọn 1 dòng + Nút [VI|EN] + 4 Chấm Màu + Ghim)
        self.header_bar = tk.Frame(self.body_wrap, padx=6, pady=5)
        self.header_bar.pack(side=tk.TOP, fill=tk.X)

        # Pack cụm nút bên phải trước để không bao giờ bị ép tràn mất nút [VI|EN] / ✕ khi thu hẹp cửa sổ
        self.header_right = tk.Frame(self.header_bar)
        self.header_right.pack(side=tk.RIGHT)

        self.header_left = tk.Frame(self.header_bar)
        self.header_left.pack(side=tk.LEFT)

        logo_img = _load_asset_photo(self.root, "logo_header.png")
        if logo_img is not None:
            self.logo_badge = tk.Label(self.header_left, image=logo_img, bd=0)
        else:
            self.logo_badge = tk.Label(
                self.header_left,
                text=MIC_CHAR,
                font=self.font_mdl_small,
                bg="#1B873F",
                fg="#FFFFFF",
                padx=4,
                pady=2,
            )
        self.logo_badge.pack(side=tk.LEFT, padx=(0, 4))

        self.header_title_lbl = tk.Label(
            self.header_left,
            text="VoiceNote",
            font=self.font_header,
        )
        self.header_title_lbl.pack(side=tk.LEFT)

        self.shaded_badge_lbl = tk.Label(
            self.header_left,
            text="",
            font=self.font_status_bold,
            padx=5,
            pady=1,
        )

        for drag_w in (self.header_bar, self.header_left, self.logo_badge, self.header_title_lbl, self.shaded_badge_lbl):
            drag_w.bind("<ButtonPress-1>", self._on_drag_start)
            drag_w.bind("<B1-Motion>", self._on_drag_motion)
            drag_w.bind("<Button-3>", self._show_header_context_menu)
        for dbl_w in (self.header_bar, self.header_left, self.header_title_lbl, self.shaded_badge_lbl):
            dbl_w.bind("<Double-Button-1>", lambda _e: self.toggle_window_shade())

        self.btn_lang = LangSwitchPill(
            self.header_right,
            command=self.toggle_language,
            lang=self.lang,
            width=44,
            height=20,
            radius=6,
        )
        self.btn_lang.pack(side=tk.LEFT, padx=(0, 4))

        self.dots_canvas = tk.Canvas(
            self.header_right,
            width=80,
            height=20,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.dots_canvas.pack(side=tk.LEFT, padx=(0, 4))
        self.dots_canvas.bind("<Button-1>", self._on_dots_click)

        self.btn_pin = PillButton(
            self.header_right,
            text="",
            icon_asset="pin_red.png",
            icon_char=PIN_CHAR,
            command=self.toggle_topmost,
            width=28,
            height=22,
            radius=6,
        )
        self.btn_pin.pack(side=tk.LEFT, padx=(0, 2))

        self.btn_shade = tk.Label(
            self.header_right,
            text="▴",
            font=self.font_win_ctrl,
            width=2,
            pady=1,
            cursor="hand2",
        )
        self.btn_shade.pack(side=tk.LEFT, padx=(0, 1))
        self.btn_shade.bind("<ButtonRelease-1>", lambda _e: self.toggle_window_shade())
        self.btn_shade.bind("<Enter>", lambda _e: self._on_win_btn_hover(self.btn_shade, True, is_close=False))
        self.btn_shade.bind("<Leave>", lambda _e: self._on_win_btn_hover(self.btn_shade, False, is_close=False))

        self.btn_min = tk.Label(
            self.header_right,
            text="—",
            font=self.font_win_ctrl,
            width=2,
            pady=1,
            cursor="hand2",
        )
        self.btn_min.pack(side=tk.LEFT, padx=(0, 1))
        self.btn_min.bind("<ButtonRelease-1>", lambda _e: self.minimize_window())
        self.btn_min.bind("<Enter>", lambda _e: self._on_win_btn_hover(self.btn_min, True, is_close=False))
        self.btn_min.bind("<Leave>", lambda _e: self._on_win_btn_hover(self.btn_min, False, is_close=False))

        self.btn_close = tk.Label(
            self.header_right,
            text="✕",
            font=self.font_win_ctrl,
            width=2,
            pady=1,
            cursor="hand2",
        )
        self.btn_close.pack(side=tk.LEFT)
        self.btn_close.bind("<ButtonRelease-1>", lambda _e: self.on_close())
        self.btn_close.bind("<Enter>", lambda _e: self._on_win_btn_hover(self.btn_close, True, is_close=True))
        self.btn_close.bind("<Leave>", lambda _e: self._on_win_btn_hover(self.btn_close, False, is_close=True))

        # Khối thân tờ giấy (ẩn gọn tức thì khi cuộn 1 dòng kiểu macOS Stickies)
        self.main_body = tk.Frame(self.body_wrap, bd=0)
        self.main_body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.header_sep = tk.Frame(self.main_body, height=1)
        self.header_sep.pack(side=tk.TOP, fill=tk.X)

        # 1B. DẢI TAB KHU NHIỆM VỤ + NÚT '+' & VẠCH TIẾN ĐỘ MẢNH 2PX KIỂU MACOS THINGS 3
        self.tab_strip_frame = tk.Frame(self.main_body, padx=7, pady=2)
        self.tab_strip_frame.pack(side=tk.TOP, fill=tk.X)

        self.progress_label = tk.Label(
            self.tab_strip_frame,
            text="",
            font=self.font_status_bold,
            padx=3,
        )
        self.progress_label.pack(side=tk.RIGHT)

        self.tab_canvas = tk.Canvas(
            self.tab_strip_frame,
            height=22,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.tab_canvas.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.tab_canvas.bind("<Button-1>", self._on_tab_canvas_click)
        self.tab_canvas.bind("<Double-Button-1>", self._on_tab_canvas_double_click)
        self.tab_canvas.bind("<Button-3>", self._on_tab_canvas_right_click)
        self.tab_canvas.bind("<Configure>", lambda _e: self._redraw_tabs_and_progress())

        self.progress_canvas = tk.Canvas(
            self.main_body,
            height=2,
            highlightthickness=0,
            bd=0,
        )
        self.progress_canvas.pack(side=tk.TOP, fill=tk.X)

        # 2. THANH CÔNG CỤ BO GÓC KHỬ RĂNG CƯA + ICON ĐA SẮC (Nói/Speak | + Việc/Task | Dọn/Clean | Hẹn/Remind)
        self.toolbar = tk.Frame(self.main_body, padx=9, pady=5)
        self.toolbar.pack(side=tk.TOP, fill=tk.X)

        self.btn_mic = PillButton(
            self.toolbar,
            text=tr(self.lang, "btn_mic_idle"),
            icon_asset="mic_btn.png",
            icon_char=MIC_CHAR,
            command=self.on_mic_button_pressed,
            width=96,
            height=28,
            radius=8,
        )
        self.btn_mic.pack(side=tk.LEFT, padx=(0, 5))

        self.btn_add_box = PillButton(
            self.toolbar,
            text=tr(self.lang, "btn_task"),
            icon_asset="add_task.png",
            icon_char=None,
            command=self.insert_checkbox_at_cursor,
            width=62,
            height=28,
            radius=8,
        )
        self.btn_add_box.pack(side=tk.LEFT, padx=(0, 5))

        self.btn_clean = PillButton(
            self.toolbar,
            text=tr(self.lang, "btn_clean"),
            icon_asset="broom.png",
            icon_char=SWEEP_CHAR,
            command=self.sweep_completed,
            width=66,
            height=28,
            radius=8,
        )
        self.btn_clean.pack(side=tk.LEFT, padx=(0, 5))

        self.btn_cal = PillButton(
            self.toolbar,
            text=tr(self.lang, "btn_cal"),
            icon_asset="calendar.png",
            icon_char=CAL_CHAR,
            command=self.open_calendar_dialog,
            width=74,
            height=28,
            radius=8,
        )
        self.btn_cal.pack(side=tk.LEFT)

        self.toolbar_sep = tk.Frame(self.main_body, height=1)
        self.toolbar_sep.pack(side=tk.TOP, fill=tk.X)

        # 3. CHÂN TRANG ĐÁY: STATUS BAR & THẺ THÁNH NHÂN MACOS GÁY HỔ PHÁCH (VIẾT LIỀN DÒNG TIẾT KIỆM GIẤY)
        self.status_frame = tk.Frame(self.main_body, padx=11, pady=4)
        self.status_frame.pack(side=tk.BOTTOM, fill=tk.X)

        # Pack cụm góc kéo & bộ đếm lịch hẹn bên phải trước để câu trạng thái dài không bao giờ chèn cụt số lịch hẹn
        self.resize_grip = tk.Label(
            self.status_frame,
            text="◢",
            font=self.font_status,
            cursor="size_nw_se",
            padx=2,
        )
        self.resize_grip.pack(side=tk.RIGHT, padx=(4, 0))
        self.resize_grip.bind("<ButtonPress-1>", self._on_resize_start)
        self.resize_grip.bind("<B1-Motion>", self._on_resize_motion)

        self.reminder_right_box = tk.Frame(self.status_frame, cursor="hand2")
        self.reminder_right_box.pack(side=tk.RIGHT, padx=(6, 0))

        bell_gold_img = _load_asset_photo(self.root, "bell_gold.png")
        if bell_gold_img is not None:
            self.reminder_bell_icon = tk.Label(self.reminder_right_box, image=bell_gold_img, bd=0, cursor="hand2")
        else:
            self.reminder_bell_icon = tk.Label(
                self.reminder_right_box,
                text=BELL_CHAR,
                font=self.font_mdl_small,
                cursor="hand2",
            )
        self.reminder_bell_icon.pack(side=tk.LEFT, padx=(0, 4))

        self.reminder_count_label = tk.Label(
            self.reminder_right_box,
            text=format_reminder_count_text(0, self.lang),
            font=self.font_status_bold,
            anchor="e",
            cursor="hand2",
        )
        self.reminder_count_label.pack(side=tk.RIGHT)
        for w in (self.reminder_right_box, self.reminder_bell_icon, self.reminder_count_label):
            w.bind("<Button-1>", lambda _e: self.open_calendar_dialog())

        self.status_left_box = tk.Frame(self.status_frame, cursor="hand2")
        self.status_left_box.pack(side=tk.LEFT, fill=tk.X, expand=True)

        mic_mini_img = _load_asset_photo(self.root, "mic_mini.png")
        if mic_mini_img is not None:
            self.status_mic_icon = tk.Label(self.status_left_box, image=mic_mini_img, bd=0, cursor="hand2")
        else:
            self.status_mic_icon = tk.Label(
                self.status_left_box,
                text=MIC_CHAR,
                font=self.font_mdl_small,
                cursor="hand2",
            )
        self.status_mic_icon.pack(side=tk.LEFT, padx=(0, 4))

        self.status_bar = tk.Label(
            self.status_left_box,
            text=self._default_status_text(),
            font=self.font_status,
            anchor="w",
            cursor="hand2",
        )
        self.status_bar.pack(side=tk.LEFT, fill=tk.X, expand=True)
        for w in (self.status_left_box, self.status_mic_icon, self.status_bar):
            w.bind("<Button-1>", self._cycle_microphone)

        self.quote_bottom_sep = tk.Frame(self.main_body, height=1)
        self.quote_bottom_sep.pack(side=tk.BOTTOM, fill=tk.X)

        self.quote_outer = tk.Frame(self.main_body, padx=9, pady=5)
        self.quote_outer.pack(side=tk.BOTTOM, fill=tk.X)

        self.quote_card_border = tk.Frame(self.quote_outer, padx=1, pady=1, bd=0)
        self.quote_card_border.pack(fill=tk.X)

        self.quote_card_inner = tk.Frame(self.quote_card_border, padx=8, pady=5, cursor="hand2")
        self.quote_card_inner.pack(fill=tk.X)

        self.quote_spine = tk.Frame(self.quote_card_inner, width=3, cursor="hand2")
        self.quote_spine.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8), pady=1)

        self.quote_refresh_lbl = tk.Label(
            self.quote_card_inner,
            text=REFRESH_CHAR,
            font=self.font_mdl_small,
            cursor="hand2",
            padx=2,
            pady=0,
            bd=0,
        )
        self.quote_refresh_lbl.pack(side=tk.RIGHT, anchor="n")

        self.quote_text_holder = tk.Frame(self.quote_card_inner, height=36, bd=0, cursor="hand2")
        self.quote_text_holder.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.quote_text_holder.pack_propagate(False)

        self.quote_text = tk.Text(
            self.quote_text_holder,
            font=self.font_quote,
            wrap=tk.WORD,
            bd=0,
            highlightthickness=0,
            relief=tk.FLAT,
            height=1,
            padx=0,
            pady=0,
            spacing1=0,
            spacing2=2,
            spacing3=0,
            cursor="hand2",
            exportselection=False,
        )
        self.quote_text.pack(fill=tk.BOTH, expand=True)
        self.quote_text.configure(state=tk.DISABLED)
        self.quote_text.bind("<Configure>", lambda _e: self._update_quote_height())

        for w in (self.quote_card_inner, self.quote_spine, self.quote_refresh_lbl, self.quote_text):
            w.bind("<Button-1>", self._on_quote_clicked)
        self.quote_card_border.bind("<Enter>", lambda _e: self._set_quote_hover(True))
        self.quote_card_border.bind("<Leave>", lambda _e: self._set_quote_hover(False))

        # 4. VÙNG SOẠN THẢO GHI CHÚ TRUNG TÂM + THANH CUỘN MẢNH TỰ ẨN KHI CHƯA ĐẦY
        self.editor_frame = tk.Frame(self.main_body)
        self.editor_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.slim_scroll = tk.Canvas(
            self.editor_frame,
            width=6,
            highlightthickness=0,
            bd=0,
        )
        self._scroll_visible = False
        self._scroll_range = (0.0, 1.0)
        self.slim_scroll.bind("<Button-1>", self._on_slim_scroll_click)
        self.slim_scroll.bind("<B1-Motion>", self._on_slim_scroll_click)

        self.text = tk.Text(
            self.editor_frame,
            font=self.font_main,
            wrap=tk.WORD,
            undo=True,
            relief=tk.FLAT,
            bd=0,
            padx=13,
            pady=9,
            spacing1=4,
            spacing3=5,
            cursor="xterm",
            yscrollcommand=self._on_text_yscroll,
        )
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    def _bind_shortcuts(self):
        self.root.bind("<F2>", lambda _e: self.on_mic_button_pressed())
        self.root.bind("<Control-Return>", lambda _e: self.insert_checkbox_at_cursor())
        self.root.bind("<Control-d>", lambda _e: self.open_calendar_dialog())
        self.root.bind("<Control-l>", lambda _e: self.toggle_language())
        self.root.bind("<Control-L>", lambda _e: self.toggle_language())
        self.root.bind("<Control-s>", lambda _e: self.save_now())
        self.root.bind("<Control-q>", lambda _e: self.shutdown_cleanly())
        self.root.bind("<Configure>", self._on_window_configure)
        self.root.bind("<Map>", self._on_window_mapped)
        self.text.bind("<KeyRelease>", self._on_text_modified)
        self.text.bind("<Button-1>", self._on_text_click)
        self.text.bind("<Motion>", self._on_text_motion)
        self.text.bind("<Leave>", lambda _e: self.text.config(cursor="xterm"))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _on_window_configure(self, event):
        if event.widget is self.root and event.width > 120:
            if not self.is_shaded and event.height >= 260:
                self._expanded_height = event.height
            self._update_quote_height()
            self._redraw_tabs_and_progress()
            self._redraw_slim_scroll()
            if self._frameless_enabled and self.is_window_visible():
                self._sync_rounded_corners()

    def _sync_rounded_corners(self, force_topmost=None):
        if not self._frameless_enabled or sys.platform != "win32" or not self._root_alive():
            return
        if self._rounded_rim is None:
            self._rounded_rim = Win32RoundedRim()
        hwnd = self._get_win32_top_hwnd()
        if not hwnd:
            return
        self._top_hwnd = hwnd
        u32 = ctypes.windll.user32
        rc = wintypes.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return
        w = rc.right - rc.left
        h = rc.bottom - rc.top
        if w < 100 or h < 28:
            return
        pal = THEMES[self.theme_name]
        rim_col = pal.get("rim_border", pal["border"])
        eff_topmost = self.is_topmost if force_topmost is None else bool(force_topmost)
        eff_rad = min(CORNER_RADIUS, max(6, h // 2 - 2))
        self._rounded_rim.sync(
            owner_hwnd=hwnd,
            x=rc.left,
            y=rc.top,
            width=w,
            height=h,
            radius=eff_rad,
            border_hex=rim_col,
            topmost=eff_topmost,
        )

    def toggle_window_shade(self):
        """Cuộn gọn tờ giấy còn đúng 1 dòng tiêu đề mảnh bo tròn kiểu macOS Stickies (nhấp đúp hoặc bấm ▴/▾)."""
        if not self._root_alive() or self._live_active:
            return
        self._commit_inline_tab_rename()

        cur_w = max(335, self.root.winfo_width())
        cur_h = self.root.winfo_height()
        cur_x = self.root.winfo_x()
        cur_y = self.root.winfo_y()
        if sys.platform == "win32":
            hwnd = self._get_win32_top_hwnd()
            if hwnd:
                rc = wintypes.RECT()
                if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                    rw = rc.right - rc.left
                    rh = rc.bottom - rc.top
                    if rw >= 200 and rh >= 28:
                        cur_w, cur_h, cur_x, cur_y = rw, rh, rc.left, rc.top

        if not self.is_shaded:
            if cur_h >= 260:
                self._expanded_height = cur_h
            self.is_shaded = True
            self.main_body.pack_forget()
            self.header_title_lbl.pack_forget()
            self._refresh_shaded_badge_text()
            self.shaded_badge_lbl.pack(side=tk.LEFT, padx=(2, 0))
            self.btn_shade.config(text="▾")
            self.root.minsize(335, 34)
            self.root.geometry(f"{cur_w}x36+{cur_x}+{cur_y}")
        else:
            self.is_shaded = False
            self.shaded_badge_lbl.pack_forget()
            self.header_title_lbl.pack(side=tk.LEFT)
            self.main_body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
            self.btn_shade.config(text="▴")
            restore_h = max(310, self._expanded_height)
            self.root.minsize(335, 310)
            self.root.geometry(f"{cur_w}x{restore_h}+{cur_x}+{cur_y}")

        self.root.update_idletasks()
        if not self.is_shaded:
            self._redraw_tabs_and_progress()
            self._update_quote_height()
        if self._frameless_enabled and self.is_window_visible():
            self._sync_rounded_corners()
        self._schedule_save()

    def _get_win32_top_hwnd(self):
        if sys.platform != "win32":
            return None
        u32 = ctypes.windll.user32
        wid = self.root.winfo_id()
        parent = u32.GetParent(wid)
        return parent if parent else wid

    def _on_window_mapped(self, event):
        if event.widget is self.root and self._frameless_enabled:
            if not self.root.overrideredirect():
                self.root.after(10, self.enable_frameless_chrome)

    def enable_frameless_chrome(self):
        """Gỡ khung trắng Windows 10, giữ đổ bóng DWM và ẩn sạch icon khỏi thanh Taskbar ngang."""
        if sys.platform != "win32" or not self.root.winfo_exists():
            return
        self._frameless_enabled = True
        if not self.root.overrideredirect():
            geom_cur = self.root.geometry()
            self.root.overrideredirect(True)
            self.root.geometry(geom_cur)
        if self._hide_from_taskbar:
            try:
                self.root.attributes("-toolwindow", True)
            except tk.TclError:
                pass
        self.root.update_idletasks()

        hwnd = self._get_win32_top_hwnd()
        if not hwnd:
            return
        self._top_hwnd = hwnd

        u32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        GCL_STYLE = -26
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        CS_DROPSHADOW = 0x00020000
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_FRAMECHANGED = 0x0020
        SW_HIDE = 0
        SW_SHOW = 5

        try:
            cls_style = u32.GetClassLongW(hwnd, GCL_STYLE)
            if cls_style & CS_DROPSHADOW:
                u32.SetClassLongW(hwnd, GCL_STYLE, cls_style & ~CS_DROPSHADOW)
        except Exception as exc:
            logger.debug("Không chỉnh được GCL_STYLE: %s", exc)

        ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if self._hide_from_taskbar:
            target_ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW
            if (ex & WS_EX_APPWINDOW) != 0 or (ex & WS_EX_TOOLWINDOW) == 0:
                was_vis = bool(u32.IsWindowVisible(hwnd))
                if was_vis:
                    u32.ShowWindow(hwnd, SW_HIDE)
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, target_ex)
                u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
                if was_vis:
                    u32.ShowWindow(hwnd, SW_SHOW)
        else:
            target_ex = (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, target_ex)
            u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)

        if bool(u32.IsWindowVisible(hwnd)):
            self._update_quote_height()
            self._sync_rounded_corners()

    def _on_drag_start(self, event):
        self._drag_origin = (event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y())

    def _on_drag_motion(self, event):
        if not self._drag_origin:
            return
        sx, sy, wx, wy = self._drag_origin
        nx = wx + (event.x_root - sx)
        ny = wy + (event.y_root - sy)
        self.root.geometry(f"+{nx}+{ny}")
        if self._frameless_enabled:
            self._sync_rounded_corners()

    def _on_resize_start(self, event):
        self._resize_origin = (
            event.x_root,
            event.y_root,
            self.root.winfo_width(),
            self.root.winfo_height(),
            self.root.winfo_x(),
            self.root.winfo_y(),
        )

    def _on_resize_motion(self, event):
        if not self._resize_origin:
            return
        sx, sy, sw, sh, wx, wy = self._resize_origin
        nw = max(335, sw + (event.x_root - sx))
        nh = max(310, sh + (event.y_root - sy))
        self.root.geometry(f"{nw}x{nh}+{wx}+{wy}")
        if self._frameless_enabled:
            self._sync_rounded_corners()

    def minimize_window(self):
        """Thu gọn bảng ghi chú thẳng xuống icon khay hệ thống (cạnh Bluetooth), không hiện dưới Taskbar."""
        self.hide_to_tray()

    def _on_win_btn_hover(self, lbl, hovered, is_close=False):
        pal = THEMES[self.theme_name]
        if hovered:
            if is_close:
                lbl.config(bg="#EF4444", fg="#FFFFFF")
            else:
                lbl.config(bg=pal["btn_bg"], fg=pal["header_fg"])
        else:
            lbl.config(bg=pal["header"], fg=pal["header_fg"])

    def _on_text_yscroll(self, first_s, last_s):
        first_f = float(first_s)
        last_f = float(last_s)
        self._scroll_range = (first_f, last_f)
        need_scroll = not (first_f <= 0.001 and last_f >= 0.999)
        if need_scroll and not self._scroll_visible:
            self.slim_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 3), pady=6)
            self._scroll_visible = True
        elif not need_scroll and self._scroll_visible:
            self.slim_scroll.pack_forget()
            self._scroll_visible = False
        if self._scroll_visible:
            self._redraw_slim_scroll()

    def _redraw_slim_scroll(self):
        if not self._scroll_visible or not self.slim_scroll.winfo_exists():
            return
        pal = THEMES[self.theme_name]
        self.slim_scroll.config(bg=pal["text_bg"])
        self.slim_scroll.delete("all")
        h = max(24, self.slim_scroll.winfo_height())
        f0, f1 = self._scroll_range
        y1 = int(f0 * h)
        y2 = max(y1 + 22, int(f1 * h))
        thumb_col = "#52565E" if self.theme_name == "dark" else pal["border"]
        self.slim_scroll.create_rectangle(1, y1, 5, y2, fill=thumb_col, outline="")

    def _on_slim_scroll_click(self, event):
        h = max(1, self.slim_scroll.winfo_height())
        frac = min(1.0, max(0.0, (event.y / h) - 0.1))
        self.text.yview_moveto(frac)

    # ========================================================================
    # MACOS TASK TABS (+), 2PX PROGRESS BAR & INLINE SERIF SAGE QUOTES
    # ========================================================================
    def _sync_active_tab_buffer(self):
        if not self._content_loaded or self._live_active or not self._root_alive():
            return
        if 0 <= self.active_tab_index < len(self.tabs):
            self.tabs[self.active_tab_index]["content"] = self.get_note_text()

    def _refresh_shaded_badge_text(self):
        cur_w = self.root.winfo_width()
        if cur_w < 200:
            m_gw = re.match(r"^(\d+)x", str(self.root.geometry() or ""))
            cur_w = int(m_gw.group(1)) if m_gw else 385
        hr_req = max(224, self.header_right.winfo_reqwidth()) if hasattr(self, "header_right") else 224
        max_txt_px = max(32, cur_w - hr_req - 60)

        done_c, total_c = compute_task_progress(self.get_note_text())
        if total_c > 0:
            full_txt = tr(self.lang, "shaded_done", done=done_c, total=total_c)
            if self.font_status_bold.measure(full_txt) <= max_txt_px:
                disp = full_txt
            else:
                short_txt = f"{done_c}/{total_c} ✓"
                disp = short_txt if self.font_status_bold.measure(short_txt) <= max_txt_px else f"{done_c}/{total_c}"
        else:
            cur_title = self.tabs[self.active_tab_index]["title"] if self.tabs else tr(self.lang, "shaded_notes")
            if self.font_status_bold.measure(cur_title) <= max_txt_px:
                disp = cur_title
            else:
                stem = cur_title
                while len(stem) > 1 and self.font_status_bold.measure(stem.rstrip() + "…") > max_txt_px:
                    stem = stem[:-1]
                disp = stem.rstrip() + "…"
        self.shaded_badge_lbl.config(text=disp)

    def _redraw_tabs_and_progress(self):
        if not self._root_alive() or not hasattr(self, "tab_canvas"):
            return
        pal = THEMES[self.theme_name]
        done_c, total_c = compute_task_progress(self.get_note_text())
        self._refresh_shaded_badge_text()

        if total_c > 0:
            self.progress_label.config(text=f"{done_c}/{total_c} ✓", fg=pal["progress_fill"])
        else:
            self.progress_label.config(text="", fg=pal["tab_idle_fg"])

        # Vẽ vạch tiến độ mảnh 2px kiểu macOS Things 3
        self.progress_canvas.config(bg=pal["tool_border"])
        self.progress_canvas.delete("all")
        pw = max(1, self.progress_canvas.winfo_width())
        if total_c > 0 and done_c > 0:
            fill_w = max(4, int((pw * done_c) / total_c))
            self.progress_canvas.create_rectangle(0, 0, fill_w, 3, fill=pal["progress_fill"], outline="")

        # Vẽ dải Tab khu nhiệm vụ bo góc khử răng cưa SDF + nút '+'
        self.tab_canvas.config(bg=pal["tab_strip_bg"])
        self.tab_canvas.delete("tab_ui")
        cw = max(210, self.tab_canvas.winfo_width())
        n_tabs = max(1, len(self.tabs))
        plus_w = 22
        avail_w = max(120, cw - plus_w - 8)
        max_tab_w = min(118, max(54, avail_w // n_tabs - 4))

        x_cur = 1
        hitboxes = []
        for idx, tab_obj in enumerate(self.tabs):
            is_act = idx == self.active_tab_index
            fnt = self.font_tab_active if is_act else self.font_tab_idle
            raw_title = tab_obj.get("title") or tr(self.lang, "tab_new_prefix", n=idx + 1)
            t_done, t_total = compute_task_progress(tab_obj.get("content", ""))
            open_cnt = t_total - t_done
            badge_str = f" ({open_cnt})" if (is_act and t_total > 0) else ""
            disp = raw_title
            while len(disp) > 3 and (fnt.measure(disp + badge_str) + 16 > max_tab_w):
                disp = disp[:-1]
            if disp != raw_title:
                disp = disp.rstrip() + "…"
            full_lbl = disp + badge_str
            tw = min(max_tab_w, max(48, fnt.measure(full_lbl) + 16))
            th = 20

            if is_act:
                pill_img = _get_aa_pill_photo(
                    self.tab_canvas,
                    tw,
                    th,
                    6,
                    pal["tab_strip_bg"],
                    pal["toolbar"],
                    outline_hex=pal["border"],
                    border_w=1.0,
                )
                self.tab_canvas.create_image(x_cur, 1, anchor="nw", image=pill_img, tags=("tab_ui",))
                fg_c = pal["fg"]
            else:
                fg_c = pal["tab_idle_fg"]

            self.tab_canvas.create_text(
                x_cur + tw // 2,
                11,
                text=full_lbl,
                font=fnt,
                fill=fg_c,
                tags=("tab_ui",),
            )
            hitboxes.append((x_cur, x_cur + tw, idx))
            x_cur += tw + 3

        self._tab_hitboxes = hitboxes
        # Nút '+' thêm khu nhiệm vụ mới
        if len(self.tabs) < 8:
            plus_img = _get_aa_pill_photo(
                self.tab_canvas,
                plus_w,
                19,
                6,
                pal["tab_strip_bg"],
                pal["btn_bg"],
                outline_hex="",
                border_w=0.0,
            )
            self.tab_canvas.create_image(x_cur + 1, 2, anchor="nw", image=plus_img, tags=("tab_ui",))
            self.tab_canvas.create_text(
                x_cur + 1 + plus_w // 2,
                11,
                text="+",
                font=self.font_win_ctrl,
                fill=pal["fg"],
                tags=("tab_ui",),
            )
            self._plus_hitbox = (x_cur, x_cur + plus_w + 2)
        else:
            self._plus_hitbox = None

    def _hit_tab_index(self, x):
        for x1, x2, idx in self._tab_hitboxes:
            if x1 <= x <= x2:
                return idx
        return None

    def _on_tab_canvas_click(self, event):
        if self._live_active or self._voice_state != self.STATE_IDLE:
            return
        self._commit_inline_tab_rename()
        if self._plus_hitbox and self._plus_hitbox[0] <= event.x <= self._plus_hitbox[1]:
            self.add_new_tab()
            return
        hit_idx = self._hit_tab_index(event.x)
        if hit_idx is not None and hit_idx != self.active_tab_index:
            self.switch_tab(hit_idx)

    def _on_tab_canvas_double_click(self, event):
        if self._live_active or self._voice_state != self.STATE_IDLE:
            return
        hit_idx = self._hit_tab_index(event.x)
        if hit_idx is not None:
            self._begin_inline_tab_rename(hit_idx)

    def _on_tab_canvas_right_click(self, event):
        if self._live_active or self._voice_state != self.STATE_IDLE:
            return
        hit_idx = self._hit_tab_index(event.x)
        if hit_idx is None:
            return
        self._commit_inline_tab_rename()
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(
            label=tr(self.lang, "tab_menu_rename"),
            command=lambda i=hit_idx: self._begin_inline_tab_rename(i),
        )
        menu.add_separator()
        menu.add_command(
            label=tr(self.lang, "tab_menu_delete"),
            state=tk.NORMAL if len(self.tabs) > 1 else tk.DISABLED,
            command=lambda i=hit_idx: self.delete_tab(i, confirm=True),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _begin_inline_tab_rename(self, idx):
        if not (0 <= idx < len(self.tabs)):
            return
        self._commit_inline_tab_rename()
        box = next(((x1, x2) for x1, x2, i in self._tab_hitboxes if i == idx), None)
        if box is None:
            return
        x1, x2 = box
        pal = THEMES[self.theme_name]
        ent = tk.Entry(
            self.tab_canvas,
            font=self.font_tab_active,
            bg=pal["text_bg"],
            fg=pal["fg"],
            insertbackground=pal["insert_bg"],
            relief=tk.SOLID,
            bd=1,
            justify=tk.CENTER,
        )
        ent.insert(0, self.tabs[idx]["title"])
        ent.select_range(0, tk.END)
        win_id = self.tab_canvas.create_window(x1, 1, anchor="nw", width=max(56, x2 - x1), height=20, window=ent)
        self._rename_entry = (idx, ent, win_id)
        ent.bind("<Return>", lambda _e: self._commit_inline_tab_rename())
        ent.bind("<Escape>", lambda _e: self._cancel_inline_tab_rename())
        ent.bind("<FocusOut>", lambda _e: self._commit_inline_tab_rename())
        ent.focus_set()

    def _commit_inline_tab_rename(self):
        if self._rename_entry is None:
            return
        idx, ent, win_id = self._rename_entry
        self._rename_entry = None
        new_val = ""
        try:
            if ent.winfo_exists():
                new_val = ent.get().strip()
                ent.destroy()
            self.tab_canvas.delete(win_id)
        except tk.TclError:
            pass
        if new_val:
            self.rename_tab(idx, new_val)
        else:
            self._redraw_tabs_and_progress()

    def _cancel_inline_tab_rename(self):
        if self._rename_entry is None:
            return
        _idx, ent, win_id = self._rename_entry
        self._rename_entry = None
        try:
            if ent.winfo_exists():
                ent.destroy()
            self.tab_canvas.delete(win_id)
        except tk.TclError:
            pass
        self._redraw_tabs_and_progress()

    def switch_tab(self, idx):
        if self._live_active or self._voice_state != self.STATE_IDLE:
            return
        if not (0 <= idx < len(self.tabs)):
            return
        self._commit_inline_tab_rename()
        self._sync_active_tab_buffer()
        self.active_tab_index = idx
        self.text.delete("1.0", tk.END)
        body = self.tabs[idx].get("content", "")
        if body:
            self.text.insert("1.0", body)
        self.text.edit_reset()
        self._refresh_line_tags()
        self._schedule_save()

    def add_new_tab(self, title=None):
        if self._live_active or self._voice_state != self.STATE_IDLE:
            return self.active_tab_index
        if len(self.tabs) >= 8:
            self.set_status(tr(self.lang, "tab_max_limit"))
            return self.active_tab_index
        self._commit_inline_tab_rename()
        self._sync_active_tab_buffer()
        fb_name = tr(self.lang, "tab_new_prefix", n=len(self.tabs) + 1)
        clean_title = _sanitize_bmp_for_tk_text((title or "").strip())[:24] or fb_name
        self.tabs.append({"title": clean_title, "content": "☐ "})
        new_idx = len(self.tabs) - 1
        self.active_tab_index = new_idx
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", "☐ ")
        self.text.mark_set(tk.INSERT, "1.end")
        self.text.edit_reset()
        self.text.focus_set()
        self._refresh_line_tags()
        self.save_now()
        return new_idx

    def rename_tab(self, idx, new_title):
        if not (0 <= idx < len(self.tabs)):
            return False
        cleaned = _sanitize_bmp_for_tk_text((new_title or "").strip())[:24]
        if not cleaned:
            return False
        self.tabs[idx]["title"] = cleaned
        self._redraw_tabs_and_progress()
        self._schedule_save()
        return True

    def delete_tab(self, idx, confirm=True):
        if self._live_active or len(self.tabs) <= 1 or not (0 <= idx < len(self.tabs)):
            return False
        self._commit_inline_tab_rename()
        self._sync_active_tab_buffer()
        target = self.tabs[idx]
        raw_body = (target.get("content") or "").strip()
        has_tasks = bool(raw_body and raw_body != "☐")
        if confirm and has_tasks:
            if not messagebox.askyesno(
                tr(self.lang, "tab_del_title"),
                tr(self.lang, "tab_del_ask", title=target["title"]),
                parent=self.root,
            ):
                return False
        del self.tabs[idx]
        if self.active_tab_index >= len(self.tabs):
            self.active_tab_index = len(self.tabs) - 1
        elif self.active_tab_index > idx:
            self.active_tab_index -= 1
        self.text.delete("1.0", tk.END)
        cur_body = self.tabs[self.active_tab_index].get("content", "")
        if cur_body:
            self.text.insert("1.0", cur_body)
        self.text.edit_reset()
        self._refresh_line_tags()
        self.save_now()
        return True

    def _on_quote_clicked(self, _event=None):
        self.next_sage_quote()
        return "break"

    def _set_quote_hover(self, hovered):
        self._quote_hovered = bool(hovered)
        if not self._root_alive():
            return
        pal = THEMES[self.theme_name]
        self.quote_refresh_lbl.config(
            fg=pal["quote_author_fg"] if self._quote_hovered else pal["quote_card_bg"]
        )

    def _render_sage_quote(self):
        if not self._root_alive() or not hasattr(self, "quote_text"):
            return
        self.quote_text.configure(state=tk.NORMAL)
        self.quote_text.delete("1.0", tk.END)
        if self.quotes:
            item = self.quotes[self.quote_index % len(self.quotes)]
            q_body = (item.get("quote_en") or item["quote"]) if self.lang == "en" else item["quote"]
            q_auth = (item.get("author_en") or item["author"]) if self.lang == "en" else item["author"]
            self.quote_text.insert("1.0", "「", ("q_mark",))
            self.quote_text.insert(tk.END, q_body, ("q_body",))
            self.quote_text.insert(tk.END, "」", ("q_mark",))
            self.quote_text.insert(tk.END, f" — {q_auth}", ("q_author",))
        self.quote_text.configure(state=tk.DISABLED)
        self._update_quote_height()

    def _update_quote_height(self):
        if not self._root_alive() or not hasattr(self, "quote_text"):
            return
        holder_px = None
        try:
            if self.quote_text.winfo_width() > 60:
                yp = self.quote_text.count("1.0", "end", "update", "ypixels")
                yp_px = int(yp[0]) if isinstance(yp, (tuple, list)) else (int(yp) if yp is not None else 0)
                if yp_px > 0:
                    holder_px = yp_px + 1
                    self.quote_text.yview_moveto(0.0)
        except tk.TclError:
            holder_px = None
        if holder_px is None:
            geom_w = 365
            m_w = re.match(r"^(\d+)x", str(self.saved.get("geometry", "")))
            if m_w:
                geom_w = int(m_w.group(1))
            approx_w = max(240, max(self.root.winfo_width(), geom_w) - 60)
            chars_per_ln = max(28, int(approx_w / 6.8))
            full_len = max(1, len(self.get_current_quote_display_text()))
            disp_lines = max(1, min(6, int(math.ceil(full_len / chars_per_ln))))
            holder_px = disp_lines * (self.font_quote.metrics("linespace") + 2)
        if hasattr(self, "quote_text_holder") and int(self.quote_text_holder.cget("height")) != holder_px:
            self.quote_text_holder.config(height=holder_px)

    def get_current_quote_display_text(self):
        if not hasattr(self, "quote_text"):
            return ""
        return self.quote_text.get("1.0", "end-1c")

    def next_sage_quote(self):
        if not self.quotes:
            return
        self.quote_index = (self.quote_index + 1) % len(self.quotes)
        self.quote_day = date.today().isoformat()
        self._render_sage_quote()
        self._schedule_save()

    def _draw_theme_dots(self):
        pal = THEMES[self.theme_name]
        self.dots_canvas.config(bg=pal["header"])
        self.dots_canvas.delete("all")
        dots_photo = _get_aa_dots_strip_photo(self.dots_canvas, pal["header"], self.theme_name)
        self.dots_canvas.create_image(0, 0, anchor="nw", image=dots_photo)
        order = ["yellow", "mint", "sky", "dark"]
        self._dot_hitboxes = [(10 + i * 20 - 9, 10 + i * 20 + 9, k) for i, k in enumerate(order)]

    def _on_dots_click(self, event):
        for x1, x2, key in getattr(self, "_dot_hitboxes", []):
            if x1 <= event.x <= x2:
                self.set_paper_theme(key)
                break

    def set_paper_theme(self, theme_key):
        if theme_key not in THEMES:
            return
        self.theme_name = theme_key
        self._apply_theme()
        self._schedule_save()

    def switch_theme(self):
        order = ["yellow", "mint", "sky", "dark"]
        nxt = order[(order.index(self.theme_name) + 1) % len(order)]
        self.set_paper_theme(nxt)

    def _apply_theme(self):
        pal = THEMES[self.theme_name]
        self.root.config(bg=pal["border"])
        self.outer_border.config(bg=pal["border"])
        self.body_wrap.config(bg=pal["bg"])

        self.header_bar.config(bg=pal["header"])
        self.header_left.config(bg=pal["header"])
        if self.logo_badge.cget("image"):
            self.logo_badge.config(bg=pal["header"])
        self.header_right.config(bg=pal["header"])
        self.header_title_lbl.config(bg=pal["header"], fg=pal["header_fg"])
        self.shaded_badge_lbl.config(bg=pal["btn_bg"], fg=pal["header_fg"])
        self.btn_shade.config(bg=pal["header"], fg=pal["header_fg"])
        self.btn_min.config(bg=pal["header"], fg=pal["header_fg"])
        self.btn_close.config(bg=pal["header"], fg=pal["header_fg"])
        self.header_sep.config(bg=pal["border"])
        self.main_body.config(bg=pal["bg"])
        self.tab_strip_frame.config(bg=pal["tab_strip_bg"])
        self.progress_label.config(bg=pal["tab_strip_bg"], fg=pal["progress_fill"])
        self.btn_lang.set_style(
            parent_bg=pal["header"],
            track_fill=pal["btn_bg"],
            outline=pal.get("rim_border", pal["border"]),
            active_fill="#2563EB" if self.lang == "en" else pal["mic_idle_bg"],
            active_hover="#1D4ED8" if self.lang == "en" else pal["mic_idle_hover"],
            inactive_fg=pal["header_fg"],
            lang=self.lang,
        )
        self._draw_theme_dots()

        if self.is_topmost:
            self.btn_pin.set_style(
                parent_bg=pal["header"],
                fill="#FDE68A" if self.theme_name != "dark" else "#3F2E14",
                hover_fill="#FCD34D" if self.theme_name != "dark" else "#543D1B",
                fg=pal["header_fg"],
                outline="#F59E0B",
                text="",
                icon_asset="pin_red.png",
                icon_char=PIN_CHAR,
            )
        else:
            self.btn_pin.set_style(
                parent_bg=pal["header"],
                fill=pal["btn_bg"],
                hover_fill=pal["btn_hover"],
                fg=pal["btn_fg"],
                outline="",
                text="",
                icon_asset="pin_red.png",
                icon_char=PIN_CHAR,
            )

        self.toolbar.config(bg=pal["toolbar"])
        self.toolbar_sep.config(bg=pal["tool_border"])

        self.btn_add_box.set_style(
            parent_bg=pal["toolbar"],
            fill=pal["btn_bg"],
            hover_fill=pal["btn_hover"],
            fg=pal["btn_fg"],
            text=tr(self.lang, "btn_task"),
        )
        self.btn_clean.set_style(
            parent_bg=pal["toolbar"],
            fill=pal["btn_bg"],
            hover_fill=pal["btn_hover"],
            fg=pal["btn_fg"],
            text=tr(self.lang, "btn_clean"),
        )
        self.btn_cal.set_style(
            parent_bg=pal["toolbar"],
            fill=pal["cal_btn_bg"],
            hover_fill=pal["cal_btn_hover"],
            fg=pal["cal_btn_fg"],
            outline=pal["cal_btn_border"],
            text=tr(self.lang, "btn_cal"),
        )
        self._update_mic_button_style()

        self.editor_frame.config(bg=pal["text_bg"])
        self.slim_scroll.config(bg=pal["text_bg"])
        self.text.config(
            bg=pal["text_bg"],
            fg=pal["fg"],
            insertbackground=pal["insert_bg"],
            selectbackground="#4F8EF7",
            selectforeground="#FFFFFF",
        )

        self.quote_bottom_sep.config(bg=pal["border"])
        self.quote_outer.config(bg=pal["text_bg"])
        self.quote_card_border.config(bg=pal["quote_card_border"])
        self.quote_card_inner.config(bg=pal["quote_card_bg"])
        self.quote_text_holder.config(bg=pal["quote_card_bg"])
        self.quote_spine.config(bg=pal["quote_spine"])
        self.quote_text.config(bg=pal["quote_card_bg"], fg=pal["quote_fg"])
        self.quote_text.tag_configure("q_mark", font=self.font_quote_mark, foreground=pal["quote_spine"])
        self.quote_text.tag_configure("q_body", font=self.font_quote, foreground=pal["quote_fg"])
        self.quote_text.tag_configure("q_author", font=self.font_quote_author, foreground=pal["quote_author_fg"])
        self.quote_refresh_lbl.config(
            bg=pal["quote_card_bg"],
            fg=pal["quote_author_fg"] if self._quote_hovered else pal["quote_card_bg"],
        )
        self._render_sage_quote()

        self.status_frame.config(bg=pal["status_bg"])
        self.status_left_box.config(bg=pal["status_bg"])
        if self.status_mic_icon.cget("image"):
            self.status_mic_icon.config(bg=pal["status_bg"])
        else:
            self.status_mic_icon.config(bg=pal["status_bg"], fg=pal["status_fg"])
        self.status_bar.config(bg=pal["status_bg"], fg=pal["status_fg"])
        self.resize_grip.config(bg=pal["status_bg"], fg=pal["status_fg"])
        self.reminder_right_box.config(bg=pal["status_bg"])
        if self.reminder_bell_icon.cget("image"):
            self.reminder_bell_icon.config(bg=pal["status_bg"])
        else:
            self.reminder_bell_icon.config(bg=pal["status_bg"], fg=pal["badge_fg"])
        self.reminder_count_label.config(bg=pal["status_bg"], fg=pal["status_fg"])

        self.text.tag_configure("done_line", foreground=pal["done_fg"], font=self.font_strike)
        self.text.tag_configure("trash_tok", foreground=pal["trash_fg"], font=self.font_trash)
        self.text.tag_configure("checkbox_tok", font=self.font_main)
        self.text.tag_configure("live_line", foreground=pal["live_fg"], font=self.font_live)
        self.text.tag_configure(
            "bell_tok",
            background=pal["badge_bg"],
            foreground=pal["badge_fg"],
            font=self.font_bell_inline,
        )
        self.text.tag_configure(
            "reminder_badge",
            background=pal["badge_bg"],
            foreground=pal["badge_fg"],
            font=self.font_badge,
        )
        self.text.tag_configure(
            "bell_overdue",
            background=pal["overdue_bg"],
            foreground=pal["overdue_fg"],
            font=self.font_bell_inline,
        )
        self.text.tag_configure(
            "reminder_overdue",
            background=pal["overdue_bg"],
            foreground=pal["overdue_fg"],
            font=self.font_badge,
        )
        self._refresh_line_tags()
        if self._frameless_enabled and self.is_window_visible():
            self._sync_rounded_corners()

    def _update_mic_button_style(self):
        pal = THEMES[self.theme_name]
        if self._voice_state == self.STATE_RECORDING:
            self.btn_mic.set_style(
                parent_bg=pal["toolbar"],
                fill=pal["mic_rec_bg"],
                hover_fill="#B91C1C",
                fg="#FFFFFF",
                text=tr(self.lang, "btn_mic_rec"),
                icon_asset="stop_btn.png",
                icon_char=STOP_CHAR,
                enabled=True,
            )
        elif self._voice_state == self.STATE_TRANSCRIBING:
            self.btn_mic.set_style(
                parent_bg=pal["toolbar"],
                fill=pal["btn_bg"],
                hover_fill=pal["btn_bg"],
                fg=pal["btn_fg"],
                text=tr(self.lang, "btn_mic_saving"),
                icon_asset=None,
                icon_char=None,
                enabled=False,
            )
        else:
            self.btn_mic.set_style(
                parent_bg=pal["toolbar"],
                fill=pal["mic_idle_bg"],
                hover_fill=pal["mic_idle_hover"],
                fg=pal["mic_idle_fg"],
                text=tr(self.lang, "btn_mic_idle"),
                icon_asset="mic_btn.png",
                icon_char=MIC_CHAR,
                enabled=True,
            )

    def _current_mic_label(self):
        for mid, mname in self.mics:
            if mid == self.mic_id:
                return mname[:22] + ("…" if len(mname) > 22 else "")
        return tr(self.lang, "mic_default")

    def _default_status_text(self):
        return tr(self.lang, "status_idle", mic=self._current_mic_label())

    def set_status(self, msg):
        if self.root.winfo_exists():
            self.status_bar.config(text=_sanitize_bmp_for_tk_text(msg))

    def _cycle_microphone(self, _event=None):
        if self._voice_state != self.STATE_IDLE:
            return
        self.mics = list_microphones()
        if len(self.mics) <= 1:
            self.set_status(tr(self.lang, "status_mic_single", mic=self._current_mic_label()))
            return
        ids = [m[0] for m in self.mics]
        if self.mic_id in ids:
            self.mic_id = ids[(ids.index(self.mic_id) + 1) % len(ids)]
        else:
            self.mic_id = ids[0]
        self._schedule_save()
        self.set_status(tr(self.lang, "status_mic_switched", mic=self._current_mic_label()))

    # ========================================================================
    # EDITOR TAGS, INTERACTIVE TOKENS & WINDOWS CALENDAR REMINDERS
    # ========================================================================
    def _load_initial_content(self):
        self.text.delete("1.0", tk.END)
        initial = self.tabs[self.active_tab_index].get("content", "") if self.tabs else self.saved.get("content", "")
        if initial:
            self.text.insert("1.0", initial)
        self.text.edit_reset()
        self._content_loaded = True
        self._render_sage_quote()
        self._refresh_line_tags()

    def _refresh_line_tags(self):
        all_tags = (
            "done_line",
            "checkbox_tok",
            "trash_tok",
            "live_line",
            "bell_tok",
            "reminder_badge",
            "bell_overdue",
            "reminder_overdue",
        )
        for tag in all_tags:
            self.text.tag_remove(tag, "1.0", tk.END)

        now_dt = datetime.now()
        active_rem_count = 0
        total_lines = int(self.text.index("end-1c").split(".")[0])

        for line_no in range(1, total_lines + 1):
            line_str = self.text.get(f"{line_no}.0", f"{line_no}.end")
            stripped = line_str.lstrip(" ")
            lead = len(line_str) - len(stripped)

            if stripped.startswith(LIVE_PREFIX_CHAR):
                self.text.tag_add("live_line", f"{line_no}.0", f"{line_no}.end")
                continue

            if stripped.startswith("☐"):
                self.text.tag_add("checkbox_tok", f"{line_no}.{lead}", f"{line_no}.{lead + 1}")
                rem_info = parse_reminder_from_line(line_str)
                if rem_info is not None:
                    active_rem_count += 1
                    bell_idx = line_str.find(BELL_CHAR, lead + 1)
                    dash_idx = line_str.find("—", bell_idx)
                    if bell_idx != -1 and dash_idx != -1:
                        badge_end = dash_idx
                        while badge_end > bell_idx and line_str[badge_end - 1] == " ":
                            badge_end -= 1
                        is_overdue = rem_info["due_dt"] <= now_dt
                        b_tag = "bell_overdue" if is_overdue else "bell_tok"
                        r_tag = "reminder_overdue" if is_overdue else "reminder_badge"
                        self.text.tag_add(b_tag, f"{line_no}.{bell_idx}", f"{line_no}.{bell_idx + 1}")
                        self.text.tag_add(r_tag, f"{line_no}.{bell_idx + 1}", f"{line_no}.{badge_end}")

            elif stripped.startswith("☑"):
                self.text.tag_add("checkbox_tok", f"{line_no}.{lead}", f"{line_no}.{lead + 1}")
                rstripped = line_str.rstrip(" ")
                if rstripped.endswith(TRASH_CHAR):
                    trash_col = len(rstripped) - len(TRASH_CHAR)
                    strike_end = trash_col
                    while strike_end > lead + 1 and line_str[strike_end - 1] == " ":
                        strike_end -= 1
                    self.text.tag_add("done_line", f"{line_no}.0", f"{line_no}.{strike_end}")
                    self.text.tag_add("trash_tok", f"{line_no}.{trash_col}", f"{line_no}.{len(rstripped)}")
                else:
                    self.text.tag_add("done_line", f"{line_no}.0", f"{line_no}.end")

        if not self._live_active:
            self._sync_active_tab_buffer()
        total_rems = (
            sum(len(extract_active_reminders(t.get("content", ""))) for t in self.tabs)
            if not self._live_active
            else active_rem_count
        )
        if hasattr(self, "reminder_count_label") and self._root_alive():
            self.reminder_count_label.config(text=format_reminder_count_text(total_rems, self.lang))
        self._redraw_tabs_and_progress()

    def get_note_text(self):
        return self.text.get("1.0", "end-1c")

    def _hit_interactive_token(self, x, y):
        """Kiểm tra tọa độ chuột có nằm trên ☐, ☑, thùng rác hoặc thẻ ngày hẹn không."""
        idx = self.text.index(f"@{x},{y}")
        tags = self.text.tag_names(idx)
        target_tag = None
        if "trash_tok" in tags:
            target_tag = "trash_tok"
        elif "checkbox_tok" in tags:
            target_tag = "checkbox_tok"
        elif any(t in tags for t in ("bell_tok", "reminder_badge", "bell_overdue", "reminder_overdue")):
            target_tag = "reminder_tok"
        if target_tag is None:
            return None, None

        bbox = self.text.bbox(idx)
        if bbox is not None:
            bx, by, bw, bh = bbox
            if not (bx - 4 <= x <= bx + bw + 8 and by - 3 <= y <= by + bh + 3):
                return None, None
        line_no = int(idx.split(".")[0])
        return target_tag, line_no

    def _on_text_motion(self, event):
        tok, _line_no = self._hit_interactive_token(event.x, event.y)
        want_cursor = "hand2" if tok is not None else "xterm"
        if self.text.cget("cursor") != want_cursor:
            self.text.config(cursor=want_cursor)

    def _on_text_modified(self, _event=None):
        if self._live_active:
            return
        self._refresh_line_tags()
        self._schedule_save()

    def _on_text_click(self, event):
        if self._live_active:
            return "break"
        tok, line_no = self._hit_interactive_token(event.x, event.y)
        if tok == "checkbox_tok":
            self.toggle_line_at_index(line_no)
            self.root.after_idle(lambda ex=event.x, ey=event.y: self._refresh_cursor_xy(ex, ey))
            return "break"
        if tok == "trash_tok":
            self.delete_line_at_index(line_no)
            self.root.after_idle(lambda ex=event.x, ey=event.y: self._refresh_cursor_xy(ex, ey))
            return "break"
        if tok == "reminder_tok":
            self.open_calendar_dialog(edit_line_no=line_no)
            return "break"
        return None

    def _refresh_cursor_xy(self, x, y):
        if not self.root.winfo_exists():
            return
        tok, _ = self._hit_interactive_token(x, y)
        self.text.config(cursor="hand2" if tok is not None else "xterm")

    def open_calendar_dialog(self, edit_line_no=None):
        if self._live_active:
            return
        if self.is_shaded:
            self.toggle_window_shade()
        if self._cal_dialog is not None and self._cal_dialog.winfo_exists():
            self._cal_dialog.lift()
            self._cal_dialog.focus_force()
            return

        init_date = date.today()
        init_time = "08:30"
        init_task = ""
        target_line = edit_line_no

        if target_line is not None:
            ln_str = self.text.get(f"{target_line}.0", f"{target_line}.end")
            info = parse_reminder_from_line(ln_str)
            if info is not None:
                init_date = info["due_dt"].date()
                init_time = info["time_str"]
                init_task = info["task_text"]

        self._cal_dialog = WindowsCalendarDialog(
            parent_root=self.root,
            on_confirm=self._on_calendar_confirmed,
            initial_date=init_date,
            initial_time=init_time,
            initial_task=init_task,
            edit_line_no=target_line,
            topmost=self.is_topmost,
            lang=self.lang,
        )

    def _on_calendar_confirmed(self, date_str, time_str, task_text, edit_line_no):
        if edit_line_no is not None:
            new_line = format_reminder_todo_line(date_str, time_str, task_text, lang=self.lang)
            self.text.delete(f"{edit_line_no}.0", f"{edit_line_no}.end")
            self.text.insert(f"{edit_line_no}.0", new_line)
            self._refresh_line_tags()
            self.save_now()
            self.set_status(tr(self.lang, "ok_rem_updated", date=date_str, time=time_str))
        else:
            self.insert_reminder_task(date_str, time_str, task_text)

    def insert_reminder_task(self, date_str, time_str, task_text):
        rem_line = format_reminder_todo_line(date_str, time_str, task_text, lang=self.lang)
        existing = self.get_note_text()
        if not existing.strip():
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", rem_line)
        else:
            suffix = "" if existing.endswith("\n") else "\n"
            self.text.insert("end-1c", f"{suffix}{rem_line}")
        self.text.see(tk.END)
        self._refresh_line_tags()
        self.save_now()
        self.set_status(tr(self.lang, "ok_rem_set", date=date_str, time=normalize_time_str(time_str)))

    def _schedule_reminder_tick(self):
        if not self.root.winfo_exists():
            return
        self.check_due_reminders()
        # Kiểm tra nhẹ mỗi 20 giây (0.001ms CPU) để bắt đúng phút hẹn nhắc
        self._reminder_after_id = self.root.after(20000, self._schedule_reminder_tick)

    def check_due_reminders(self, now_dt=None, silent_sound=False):
        """Kiểm tra các lịch hẹn đã tới giờ và bắn thông báo Windows 10 (chống báo lặp)."""
        if self._live_active or not self.root.winfo_exists():
            return []
        if now_dt is None:
            now_dt = datetime.now()

        # Tự xoay câu Thánh Nhân nếu máy bật qua đêm sang ngày mới
        today_iso = now_dt.date().isoformat()
        if today_iso != self.quote_day and self.quotes:
            self.quote_day = today_iso
            self.quote_index = (self.quote_index + 1) % len(self.quotes)
            self._render_sage_quote()

        self._sync_active_tab_buffer()
        newly_fired = []
        fired_tab_idx = None
        for t_idx, tab_obj in enumerate(self.tabs):
            for rem in extract_active_reminders(tab_obj.get("content", "")):
                if rem["due_dt"] <= now_dt and rem["reminder_key"] not in self.fired_reminders:
                    self.fired_reminders.add(rem["reminder_key"])
                    rem["tab_title"] = tab_obj.get("title", "")
                    if fired_tab_idx is None:
                        fired_tab_idx = t_idx
                    newly_fired.append(rem)

        if newly_fired:
            if not silent_sound and fired_tab_idx is not None and fired_tab_idx != self.active_tab_index:
                self.switch_tab(fired_tab_idx)
            self._refresh_line_tags()
            self.save_now()
            first = newly_fired[0]
            tab_prefix = f"[{first['tab_title']}] " if len(self.tabs) > 1 and first.get("tab_title") else ""
            msg = f"{tab_prefix}{first['date_str']} • {first['time_str']} — {first['task_text']}"
            self.set_status(tr(self.lang, "alarm_due_status", body=f"{tab_prefix}{first['task_text']}"))
            if not silent_sound:
                if self.is_shaded:
                    self.toggle_window_shade()
                play_notification_chime()
                self.restore_window()
            if self._tray is not None:
                self._tray.show_balloon(tr(self.lang, "alarm_balloon_title"), msg)

        return newly_fired

    def toggle_line_at_index(self, line_no):
        line_str = self.text.get(f"{line_no}.0", f"{line_no}.end")
        updated = toggle_checkbox_in_line(line_str)
        if updated != line_str:
            self.text.delete(f"{line_no}.0", f"{line_no}.end")
            self.text.insert(f"{line_no}.0", updated)
            self._refresh_line_tags()
            self._schedule_save()

    def delete_line_at_index(self, line_no):
        total_lines = int(self.text.index("end-1c").split(".")[0])
        if line_no < 1 or line_no > total_lines:
            return
        if total_lines == 1:
            self.text.delete("1.0", "end-1c")
        elif line_no < total_lines:
            self.text.delete(f"{line_no}.0", f"{line_no + 1}.0")
        else:
            self.text.delete(f"{line_no - 1}.end", f"{line_no}.end")
        self._refresh_line_tags()
        self.save_now()
        self.set_status(tr(self.lang, "ok_deleted_item"))

    def insert_checkbox_at_cursor(self):
        if self._live_active:
            return "break"
        cur = self.text.index(tk.INSERT)
        line_no = int(cur.split(".")[0])
        line_str = self.text.get(f"{line_no}.0", f"{line_no}.end")
        if not line_str.strip():
            self.text.delete(f"{line_no}.0", f"{line_no}.end")
            self.text.insert(f"{line_no}.0", "☐ ")
            self.text.mark_set(tk.INSERT, f"{line_no}.end")
        else:
            self.text.insert(f"{line_no}.end", "\n☐ ")
            self.text.mark_set(tk.INSERT, f"{line_no + 1}.end")
        self.text.focus_set()
        self._refresh_line_tags()
        self._schedule_save()
        return "break"

    # ========================================================================
    # LIVE STREAMING VOICE PREVIEW IN NOTE EDITOR
    # ========================================================================
    def _set_editor_with_live_suffix(self, live_line_text):
        base = self._pre_live_content
        if not base.strip():
            combined = live_line_text
        else:
            sep = "" if base.endswith("\n") else "\n"
            combined = f"{base}{sep}{live_line_text}"
        self.text.delete("1.0", tk.END)
        if combined:
            self.text.insert("1.0", combined)
        self.text.see(tk.END)
        self._refresh_line_tags()

    def begin_live_voice_line(self):
        self._pre_live_content = self.get_note_text()
        self._live_active = True
        self._set_editor_with_live_suffix(f"{LIVE_PREFIX_CHAR} {tr(self.lang, 'live_listening')}")

    def update_live_voice_line(self, partial_spoken_text):
        if not self._live_active:
            return
        cap = _capitalize_clean(partial_spoken_text)
        if not cap:
            return
        self._set_editor_with_live_suffix(f"{LIVE_PREFIX_CHAR} {cap}…")

    def finalize_live_voice_line(self, final_spoken_text):
        todo_line = format_todo_line(final_spoken_text)
        base = self._pre_live_content
        self._live_active = False
        if not todo_line:
            self.text.delete("1.0", tk.END)
            if base:
                self.text.insert("1.0", base)
            self._refresh_line_tags()
            return
        if not base.strip():
            final_doc = todo_line
        else:
            sep = "" if base.endswith("\n") else "\n"
            final_doc = f"{base}{sep}{todo_line}"
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", final_doc)
        self.text.see(tk.END)
        self._refresh_line_tags()
        self.save_now()

    def cancel_live_voice_line(self):
        if not self._live_active:
            return
        base = self._pre_live_content
        self._live_active = False
        self.text.delete("1.0", tk.END)
        if base:
            self.text.insert("1.0", base)
        self._refresh_line_tags()

    def append_voice_text(self, raw_spoken_text):
        todo_line = format_todo_line(raw_spoken_text)
        if not todo_line:
            return
        existing = self.get_note_text()
        if not existing.strip():
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", todo_line)
        else:
            suffix = "" if existing.endswith("\n") else "\n"
            self.text.insert("end-1c", f"{suffix}{todo_line}")
        self.text.see(tk.END)
        self._refresh_line_tags()
        self.save_now()

    def sweep_completed(self):
        if self._live_active:
            return
        current = self.get_note_text()
        cleaned, removed = remove_completed_lines(current)
        if removed > 0:
            self.text.delete("1.0", tk.END)
            if cleaned:
                self.text.insert("1.0", cleaned)
            self._refresh_line_tags()
            self.save_now()
            if removed == 1:
                self.set_status(tr(self.lang, "ok_swept_one"))
            else:
                self.set_status(tr(self.lang, "ok_swept_many", n=removed))
        else:
            self.set_status(tr(self.lang, "status_none_to_sweep"))

    def toggle_topmost(self):
        self.is_topmost = not self.is_topmost
        self.root.attributes("-topmost", self.is_topmost)
        if self._frameless_enabled:
            self.enable_frameless_chrome()
        self._apply_theme()
        self._schedule_save()

    # ========================================================================
    # REAL-TIME STREAMING VOICE RECORDING & GOOGLE SPEECH ENGINE
    # ========================================================================
    def on_mic_button_pressed(self):
        if self.is_shaded and self._voice_state == self.STATE_IDLE:
            self.toggle_window_shade()
        with self._lock:
            if self._voice_state == self.STATE_IDLE:
                self._start_recording_locked()
            elif self._voice_state == self.STATE_RECORDING:
                self._stop_and_transcribe_locked()
        return "break"

    def _on_audio_peak(self, peak_val):
        self._last_peak = max(self._last_peak, peak_val)

    def _start_recording_locked(self):
        self._session_id += 1
        sid = self._session_id
        self._voice_state = self.STATE_RECORDING
        self._last_peak = 0
        self._rec_start_time = time.monotonic()
        self._active_rec_lang = self.lang
        rec_lang = self._active_rec_lang
        speech_locale = SPEECH_LOCALE_BY_LANG.get(rec_lang, "vi-VN")

        self.begin_live_voice_line()
        self._stream_state = {
            "seg_offset": 0,
            "committed": [],
            "last_seg_text": "",
            "last_sent_len": 0,
        }
        self._recorder = WinMMRecorder(
            device_id=self.mic_id,
            level_callback=self._on_audio_peak,
            lang=rec_lang,
        )
        self._recorder.start()

        self._live_thread = threading.Thread(
            target=self._live_stream_worker,
            args=(sid, self._recorder, self._stream_state, speech_locale),
            daemon=True,
        )
        self._live_thread.start()

        self._update_mic_button_style()
        self._tick_recording_timer()

    def _tick_recording_timer(self):
        if self._voice_state != self.STATE_RECORDING or not self.root.winfo_exists():
            return
        elapsed = int(time.monotonic() - self._rec_start_time)
        bars = min(5, int(self._last_peak / 1800))
        meter = "▮" * bars + "▯" * (5 - bars)
        self._last_peak = 0
        self.set_status(tr(self._active_rec_lang, "status_recording", sec=elapsed, meter=meter))
        if elapsed >= MAX_RECORD_SECONDS:
            self.on_mic_button_pressed()
            return
        self._timer_after_id = self.root.after(250, self._tick_recording_timer)

    def _live_stream_worker(self, sid, recorder, stream_state, speech_locale="vi-VN"):
        recognizer = sr.Recognizer()
        recognizer.operation_timeout = 6
        min_total_bytes = int(SAMPLE_RATE * SAMPLE_WIDTH * 0.55)
        min_step_bytes = int(SAMPLE_RATE * SAMPLE_WIDTH * 0.50)
        phrase_rotate_bytes = int(SAMPLE_RATE * SAMPLE_WIDTH * 13)

        while not recorder.is_stopping():
            time.sleep(0.32)
            if recorder.is_stopping():
                break
            pcm = recorder.get_pcm_snapshot()
            total_len = len(pcm) - (len(pcm) % 2)
            if total_len < min_total_bytes:
                continue

            with self._stream_lock:
                last_sent = stream_state["last_sent_len"]
                seg_offset = stream_state["seg_offset"]

            if total_len - last_sent < min_step_bytes:
                continue

            delta_pcm = pcm[last_sent:total_len]
            if is_pcm_silent(delta_pcm, threshold=140):
                with self._stream_lock:
                    stream_state["last_sent_len"] = total_len
                    if stream_state["last_seg_text"] and (total_len - seg_offset >= phrase_rotate_bytes):
                        stream_state["committed"].append(stream_state["last_seg_text"])
                        stream_state["last_seg_text"] = ""
                        preroll = 6400
                        stream_state["seg_offset"] = max(0, total_len - preroll)
                continue

            seg_pcm = pcm[seg_offset:total_len]
            if is_pcm_silent(seg_pcm, threshold=130):
                continue

            try:
                audio_data = sr.AudioData(seg_pcm, SAMPLE_RATE, SAMPLE_WIDTH)
                seg_text = recognizer.recognize_google(audio_data, language=speech_locale)
                if seg_text and not recorder.is_stopping():
                    with self._stream_lock:
                        stream_state["last_seg_text"] = seg_text
                        stream_state["last_sent_len"] = total_len
                        combined = " ".join(stream_state["committed"] + [seg_text]).strip()
                    if self.root.winfo_exists():
                        self.root.after(0, lambda s=sid, txt=combined: self._on_live_partial(s, txt))
            except sr.UnknownValueError:
                with self._stream_lock:
                    stream_state["last_sent_len"] = total_len
            except Exception as exc:
                logger.debug("Bỏ qua nhịp dịch tạm thời: %s", exc)

    def _on_live_partial(self, sid, partial_text):
        if not self.root.winfo_exists():
            return
        if sid != self._session_id or self._voice_state != self.STATE_RECORDING:
            return
        self.update_live_voice_line(partial_text)

    def _stop_and_transcribe_locked(self):
        if self._timer_after_id is not None:
            self.root.after_cancel(self._timer_after_id)
            self._timer_after_id = None
        self._voice_state = self.STATE_TRANSCRIBING
        self._update_mic_button_style()
        rec_lang = self._active_rec_lang
        speech_locale = SPEECH_LOCALE_BY_LANG.get(rec_lang, "vi-VN")
        self.set_status(tr(rec_lang, "status_transcribing"))

        sid = self._session_id
        recorder = self._recorder
        live_thread = self._live_thread
        stream_state = self._stream_state
        self._recorder = None
        self._live_thread = None
        if recorder is not None:
            recorder.request_stop()

        worker = threading.Thread(
            target=self._transcribe_worker,
            args=(sid, recorder, live_thread, stream_state, rec_lang, speech_locale),
            daemon=True,
        )
        worker.start()

    def _transcribe_worker(self, sid, recorder, live_thread, stream_state, rec_lang="vi", speech_locale="vi-VN"):
        try:
            pcm_bytes = recorder.stop() if recorder is not None else b""
            if live_thread is not None and live_thread.is_alive():
                live_thread.join(timeout=2.5)

            with self._stream_lock:
                committed = list(stream_state.get("committed", []))
                last_seg_text = stream_state.get("last_seg_text", "")
                seg_offset = stream_state.get("seg_offset", 0)
                last_sent_len = stream_state.get("last_sent_len", 0)

            cached_full = " ".join(committed + ([last_seg_text] if last_seg_text else [])).strip()

            if recorder is not None and recorder.error_message:
                self._finish_voice_turn(sid, cached_full or None, f"⚠️ {recorder.error_message}")
                return
            if len(pcm_bytes) < SAMPLE_RATE * SAMPLE_WIDTH // 5 and not cached_full:
                self._finish_voice_turn(sid, None, tr(rec_lang, "err_too_short"))
                return
            if is_pcm_silent(pcm_bytes) and not cached_full:
                self._finish_voice_turn(sid, None, tr(rec_lang, "err_silent"))
                return

            total_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
            tail_bytes = pcm_bytes[last_sent_len:total_len]
            if cached_full and (len(tail_bytes) < 4800 or is_pcm_silent(tail_bytes, threshold=140)):
                self._finish_voice_turn(sid, cached_full, tr(rec_lang, "ok_voice_saved"))
                return

            seg_pcm = pcm_bytes[seg_offset:total_len]
            audio_data = sr.AudioData(seg_pcm, SAMPLE_RATE, SAMPLE_WIDTH)
            recognizer = sr.Recognizer()
            recognizer.operation_timeout = 10
            tail_text = recognizer.recognize_google(audio_data, language=speech_locale)
            final_text = " ".join(committed + ([tail_text] if tail_text else [])).strip()
            self._finish_voice_turn(sid, final_text or cached_full, tr(rec_lang, "ok_voice_saved"))
        except sr.UnknownValueError:
            with self._stream_lock:
                fallback = " ".join(
                    stream_state.get("committed", [])
                    + ([stream_state["last_seg_text"]] if stream_state.get("last_seg_text") else [])
                ).strip()
            if fallback:
                self._finish_voice_turn(sid, fallback, tr(rec_lang, "ok_voice_saved"))
            else:
                self._finish_voice_turn(sid, None, tr(rec_lang, "err_unclear"))
        except sr.RequestError as exc:
            logger.warning("Lỗi kết nối Google Speech API: %s", exc)
            with self._stream_lock:
                fallback = " ".join(
                    stream_state.get("committed", [])
                    + ([stream_state["last_seg_text"]] if stream_state.get("last_seg_text") else [])
                ).strip()
            self._finish_voice_turn(sid, fallback or None, tr(rec_lang, "err_network"))
        except Exception as exc:
            logger.exception("Lỗi không xác định khi dịch giọng nói")
            self._finish_voice_turn(sid, None, tr(rec_lang, "err_generic", exc=exc))

    def _finish_voice_turn(self, sid, recognized_text, status_msg):
        def _apply_on_main():
            if not self.root.winfo_exists() or sid != self._session_id:
                return
            with self._lock:
                self._voice_state = self.STATE_IDLE
            self._update_mic_button_style()
            if recognized_text:
                self.finalize_live_voice_line(recognized_text)
            else:
                self.cancel_live_voice_line()
            self.set_status(status_msg)

        if self.root.winfo_exists():
            self.root.after(0, _apply_on_main)

    # ========================================================================
    # PERSISTENCE, SYSTEM TRAY RESIDENT MODE & CLEAN SHUTDOWN
    # ========================================================================
    def _root_alive(self):
        if self._destroyed:
            return False
        try:
            return bool(self.root.winfo_exists())
        except (tk.TclError, RuntimeError):
            return False

    def is_hwnd_visible_threadsafe(self):
        """Kiểm tra trạng thái hiển thị an toàn đa luồng 100% qua Win32 (không gọi Tcl từ luồng phụ)."""
        if self._destroyed:
            return False
        hwnd = self._top_hwnd
        if sys.platform == "win32" and hwnd:
            u32 = ctypes.windll.user32
            return bool(u32.IsWindow(hwnd) and u32.IsWindowVisible(hwnd) and not u32.IsIconic(hwnd))
        return False

    def is_window_visible(self):
        if not self._root_alive():
            return False
        if sys.platform == "win32":
            hwnd = self._get_win32_top_hwnd()
            if hwnd:
                self._top_hwnd = hwnd
                u32 = ctypes.windll.user32
                return bool(u32.IsWindowVisible(hwnd) and not u32.IsIconic(hwnd))
        return self.root.state() == "normal"

    def _is_window_occluded_by_other_app(self, hwnd):
        """Kiểm tra xem cửa sổ VoiceNote (khi không ghim Topmost) có đang bị app khác che khuất không."""
        if sys.platform != "win32" or not hwnd:
            return False
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u32.GetWindow.restype = wintypes.HWND
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.IsIconic.argtypes = [wintypes.HWND]
        u32.IsIconic.restype = wintypes.BOOL
        u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u32.GetWindowRect.restype = wintypes.BOOL
        u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u32.GetWindowThreadProcessId.restype = wintypes.DWORD
        u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u32.GetClassNameW.restype = ctypes.c_int

        my_rect = wintypes.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(my_rect)):
            return False

        GW_HWNDPREV = 3
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        IGNORED_SHELL_CLASSES = {
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "NotifyIconOverflowWindow",
            "SysShadow",
            "tooltips_class32",
            "UAC_InputIndicatorOverlayWnd",
            "UAC Input Indicator",
            "EdgeUiInputTopWndClass",
            "DummyDWMListenerWindow",
        }

        my_pid = os.getpid()
        cur = u32.GetWindow(hwnd, GW_HWNDPREV)
        guard = 0
        while cur and guard < 250:
            guard += 1
            if u32.IsWindowVisible(cur) and not u32.IsIconic(cur):
                wpid = wintypes.DWORD()
                u32.GetWindowThreadProcessId(cur, ctypes.byref(wpid))
                if wpid.value != my_pid:
                    ex = u32.GetWindowLongW(cur, GWL_EXSTYLE)
                    if not (ex & WS_EX_TRANSPARENT):
                        cls_buf = ctypes.create_unicode_buffer(64)
                        u32.GetClassNameW(cur, cls_buf, 64)
                        if cls_buf.value not in IGNORED_SHELL_CLASSES:
                            rc = wintypes.RECT()
                            if u32.GetWindowRect(cur, ctypes.byref(rc)):
                                ow = min(my_rect.right, rc.right) - max(my_rect.left, rc.left)
                                oh = min(my_rect.bottom, rc.bottom) - max(my_rect.top, rc.top)
                                if ow >= 24 and oh >= 24:
                                    return True
            cur = u32.GetWindow(cur, GW_HWNDPREV)
        return False

    def _abort_recording_before_hide(self):
        if self._cal_dialog is not None and self._cal_dialog.winfo_exists():
            self._cal_dialog.destroy()
            self._cal_dialog = None
        if self._recorder is not None:
            if self._timer_after_id is not None and self.root.winfo_exists():
                try:
                    self.root.after_cancel(self._timer_after_id)
                except tk.TclError:
                    pass
                self._timer_after_id = None
            rec = self._recorder
            self._recorder = None
            rec.stop()
            with self._lock:
                self._session_id += 1
                self._voice_state = self.STATE_IDLE
            if self.root.winfo_exists():
                self._update_mic_button_style()
                self.set_status(self._default_status_text())
        if self._live_active and self.root.winfo_exists():
            self.cancel_live_voice_line()

    def hide_to_tray(self):
        """Ẩn cửa sổ xuống khay hệ thống (cạnh Bluetooth & Malwarebytes), giữ 0 icon trên Taskbar ngang."""
        if not self._root_alive():
            return
        self._abort_recording_before_hide()
        self.save_now()
        if self._rounded_rim is not None:
            self._rounded_rim.hide()
        self.root.withdraw()

    def toggle_from_tray(self):
        """Nhấp chuột trái vào icon khay: đang ẩn/bị che -> bật lên; đang hiện rõ -> thu gọn xuống khay."""
        if not self.root.winfo_exists():
            return
        now = time.monotonic()
        if now - self._last_tray_toggle_ts < 0.45:
            return
        self._last_tray_toggle_ts = now

        if not self.is_window_visible():
            self.restore_window()
            return
        hwnd = self._get_win32_top_hwnd()
        if hwnd and not self.is_topmost and self._is_window_occluded_by_other_app(hwnd):
            self.restore_window()
            return
        self.hide_to_tray()

    def _tray_open_and_record(self):
        self.restore_window()
        if self._voice_state == self.STATE_IDLE:
            self.on_mic_button_pressed()

    def _tray_open_and_calendar(self):
        self.restore_window()
        self.open_calendar_dialog()

    def restore_window(self):
        if not self.root.winfo_exists():
            return
        if self._hide_from_taskbar:
            try:
                self.root.attributes("-toolwindow", True)
            except tk.TclError:
                pass
        self.root.deiconify()
        self.root.update_idletasks()
        if sys.platform == "win32":
            hwnd = self._get_win32_top_hwnd()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            if self._frameless_enabled:
                self.enable_frameless_chrome()
        self.root.attributes("-topmost", True)
        self.root.lift()
        self.root.focus_force()
        if self._frameless_enabled:
            self._sync_rounded_corners(force_topmost=True)
        if not self.is_topmost:
            def _drop_temp_topmost():
                if self._root_alive():
                    self.root.attributes("-topmost", False)
                    if self._frameless_enabled:
                        self.enable_frameless_chrome()

            self.root.after(150, _drop_temp_topmost)

    def _current_window_geometry_str(self):
        if sys.platform == "win32" and self._frameless_enabled:
            hwnd = self._top_hwnd or self._get_win32_top_hwnd()
            u32 = ctypes.windll.user32
            if hwnd and u32.IsWindowVisible(hwnd) and not u32.IsIconic(hwnd):
                rect = wintypes.RECT()
                if u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    save_h = max(310, self._expanded_height) if self.is_shaded else h
                    if w >= 200 and save_h >= 200:
                        return f"{w}x{save_h}+{rect.left}+{rect.top}"
        if self.root.state() == "normal":
            cur_g = self.root.geometry()
            if self.is_shaded:
                m_g = re.match(r"^(\d+)x\d+(.*)$", cur_g)
                if m_g:
                    return f"{m_g.group(1)}x{max(310, self._expanded_height)}{m_g.group(2)}"
            return cur_g
        return self.saved.get("geometry", "385x460+80+80")

    def _schedule_save(self):
        if self._live_active:
            return
        if self._save_after_id is not None:
            self.root.after_cancel(self._save_after_id)
        self._save_after_id = self.root.after(400, self.save_now)

    def save_now(self):
        if self._save_after_id is not None:
            self.root.after_cancel(self._save_after_id)
            self._save_after_id = None
        if not self._root_alive():
            return
        content_to_save = self._pre_live_content if self._live_active else self.get_note_text()
        if 0 <= self.active_tab_index < len(self.tabs):
            self.tabs[self.active_tab_index]["content"] = content_to_save

        active_keys = {
            r["reminder_key"]
            for t in self.tabs
            for r in extract_active_reminders(t.get("content", ""))
        }
        pruned_fired = sorted(k for k in self.fired_reminders if k in active_keys)
        self.fired_reminders = set(pruned_fired)

        geom_str = self._current_window_geometry_str()
        self.saved["geometry"] = geom_str

        state = {
            "content": content_to_save,
            "tabs": [dict(t) for t in self.tabs],
            "active_tab": self.active_tab_index,
            "lang": self.lang,
            "shaded": self.is_shaded,
            "topmost": self.is_topmost,
            "theme": self.theme_name,
            "geometry": geom_str,
            "mic_id": self.mic_id,
            "quote_index": self.quote_index,
            "quote_day": self.quote_day,
            "fired_reminders": pruned_fired,
        }
        try:
            save_state_atomic(self.storage_path, state)
        except Exception as exc:
            logger.error("Không thể lưu ghi chú: %s", exc)

    def on_close(self):
        """Thu gọn xuống khay hệ thống cạnh Bluetooth/Malwarebytes để luôn sẵn sàng 1 click (Ctrl+Q để thoát hẳn)."""
        if self._tray is not None:
            self.hide_to_tray()
            return
        self._abort_recording_before_hide()
        self.shutdown_cleanly()

    def shutdown_cleanly(self):
        if self._destroyed:
            return
        if self._timer_after_id is not None and self._root_alive():
            try:
                self.root.after_cancel(self._timer_after_id)
            except tk.TclError:
                pass
            self._timer_after_id = None

        if self._reminder_after_id is not None and self._root_alive():
            try:
                self.root.after_cancel(self._reminder_after_id)
            except tk.TclError:
                pass
            self._reminder_after_id = None

        if self._recorder is not None:
            self._recorder.stop()
            self._recorder = None

        if self._live_active and self._root_alive():
            self.cancel_live_voice_line()

        if self._root_alive():
            self.save_now()

        self._destroyed = True
        if self._rounded_rim is not None:
            self._rounded_rim.destroy()
            self._rounded_rim = None
        if self._tray is not None:
            self._tray.stop()
            self._tray = None

        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass


def _get_current_desktop_name():
    """Đọc tên Win32 Desktop hiện hành ('Default' trên màn hình thật, 'exebox-...' trong sandbox)."""
    if sys.platform != "win32":
        return "Default"
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentThreadId.argtypes = []
        k32.GetCurrentThreadId.restype = wintypes.DWORD
        u32.GetThreadDesktop.argtypes = [wintypes.DWORD]
        u32.GetThreadDesktop.restype = wintypes.HANDLE
        u32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        u32.GetUserObjectInformationW.restype = wintypes.BOOL

        hdesk = u32.GetThreadDesktop(k32.GetCurrentThreadId())
        if not hdesk:
            return "Default"
        buf = ctypes.create_unicode_buffer(128)
        needed = wintypes.DWORD()
        UOI_NAME = 2
        if u32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
            val = buf.value.strip()
            if val:
                return val
    except Exception as exc:
        logger.debug("Không đọc được tên Desktop: %s", exc)
    return "Default"


def _build_mutex_name_for_desktop(desk_name):
    safe = re.sub(r"[^A-Za-z0-9_]", "_", desk_name or "Default")
    return f"Local\\VoiceNoteStickySingleton_v2_{safe}"


def _acquire_single_instance_or_focus_existing():
    """Đảm bảo chỉ mở 1 tiến trình VoiceNote trên cùng 1 Desktop; nếu đang ẩn dưới khay thì gọi bật lên."""
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    desk_mutex_name = _build_mutex_name_for_desktop(_get_current_desktop_name())
    ctypes.set_last_error(0)
    mutex_handle = kernel32.CreateMutexW(None, False, desk_mutex_name)
    ERROR_ALREADY_EXISTS = 183
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        focused = False
        for _ in range(2):
            ipc_hwnd = user32.FindWindowW(None, TRAY_IPC_WINDOW_TITLE)
            if ipc_hwnd:
                user32.PostMessageW(ipc_hwnd, WM_APP_SHOW_MAIN, 0, 0)
                focused = True
                break
            hwnd = user32.FindWindowW(None, WINDOW_TITLE) or user32.FindWindowW(None, WINDOW_TITLE_EN)
            if hwnd:
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
                focused = True
                break
            time.sleep(0.15)
        if focused:
            if mutex_handle:
                kernel32.CloseHandle(mutex_handle)
            sys.exit(0)
        logger.warning("Mutex %s tồn tại nhưng không thấy cửa sổ trên Desktop này, tiếp tục khởi tạo.", desk_mutex_name)
    return (kernel32, mutex_handle)


def _enable_windows_shell_integration():
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception as exc:
            logger.debug("Không đặt được DPI awareness: %s", exc)
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception as exc:
            logger.debug("Không đặt được AppUserModelID: %s", exc)


def request_running_instance_quit(timeout_sec=4.0):
    """Gửi tín hiệu đóng êm (lưu ghi chú + gỡ icon khay) cho tiến trình VoiceNote đang chạy trước khi nâng cấp/gỡ cài đặt."""
    if sys.platform != "win32":
        return True
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u32.FindWindowW.restype = wintypes.HWND
    u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u32.PostMessageW.restype = wintypes.BOOL

    ipc_hwnd = u32.FindWindowW(None, TRAY_IPC_WINDOW_TITLE)
    if not ipc_hwnd:
        return True
    u32.PostMessageW(ipc_hwnd, WM_APP_SHUTDOWN_APP, 0, 0)
    deadline = time.monotonic() + max(0.2, float(timeout_sec))
    while time.monotonic() < deadline:
        if not u32.FindWindowW(None, TRAY_IPC_WINDOW_TITLE):
            return True
        time.sleep(0.1)
    return not bool(u32.FindWindowW(None, TRAY_IPC_WINDOW_TITLE))


def run_self_test(report_path=None):
    """Cổng tự kiểm định đầu-cuối cho bản biên dịch Nuitka/Inno Setup (Tkinter + Assets + Quotes + FLAC + Disk I/O)."""
    expected_assets = (
        "add_task.png",
        "bell_gold.png",
        "broom.png",
        "calendar.png",
        "logo_header.png",
        "mic_btn.png",
        "mic_mini.png",
        "pin_red.png",
        "stop_btn.png",
    )
    report = {
        "ok": False,
        "version": APP_VERSION,
        "compiled": is_compiled_binary(),
        "resource_dir": RESOURCE_DIR,
        "user_data_dir": USER_DATA_DIR,
        "quotes_count": 0,
        "assets_loaded": 0,
        "icon_exists": False,
        "flac_magic": "",
        "flac_bytes": 0,
        "notes_saved": False,
        "error": "",
    }
    app = None
    root = None
    try:
        quotes = load_sage_quotes(QUOTES_PATH)
        report["quotes_count"] = len(quotes)
        if len(quotes) < 40 or not all(q.get("quote_en") for q in quotes):
            raise RuntimeError(f"Invalid quotes payload at {QUOTES_PATH}: count={len(quotes)}")

        report["icon_exists"] = os.path.isfile(ICON_PATH)
        if not report["icon_exists"]:
            raise FileNotFoundError(f"Missing icon at {ICON_PATH}")

        with tempfile.TemporaryDirectory() as tmp_dir:
            test_storage = os.path.join(tmp_dir, "self_test_notes.json")
            root = tk.Tk()
            root.withdraw()

            loaded_count = 0
            for asset_name in expected_assets:
                photo = _load_asset_photo(root, asset_name)
                if photo is None or photo.width() <= 0 or photo.height() <= 0:
                    raise FileNotFoundError(f"Asset failed to load: {asset_name} in {ASSETS_DIR}")
                loaded_count += 1
            report["assets_loaded"] = loaded_count

            app = VoiceNoteApp(
                root,
                storage_path=test_storage,
                enable_tray=False,
                frameless=False,
                hide_from_taskbar=True,
            )
            root.update_idletasks()
            app.set_language("en", announce=False)
            if app.lang != "en" or app.get_speech_locale() != "en-US":
                raise RuntimeError("Failed to switch VoiceNoteApp to English in self-test")
            app.set_language("vi", announce=False)
            app.save_now()
            if not os.path.isfile(test_storage):
                raise RuntimeError("Failed to write notes JSON during self-test")
            with open(test_storage, "r", encoding="utf-8") as f:
                saved_obj = json.load(f)
            report["notes_saved"] = isinstance(saved_obj.get("tabs"), list) and len(saved_obj["tabs"]) >= 1
            if not report["notes_saved"]:
                raise RuntimeError("Saved notes JSON schema invalid during self-test")
            app.shutdown_cleanly()
            app = None
            root = None

        flac_data = sr.AudioData(b"\x00\x00" * 1600, SAMPLE_RATE, SAMPLE_WIDTH).get_flac_data()
        report["flac_bytes"] = len(flac_data or b"")
        report["flac_magic"] = (flac_data[:4].decode("ascii", errors="replace") if flac_data else "")
        if report["flac_magic"] != "fLaC" or report["flac_bytes"] <= 32:
            raise RuntimeError(f"FLAC encoder check failed: magic={report['flac_magic']!r}, size={report['flac_bytes']}")

        report["ok"] = True
        rc = 0
    except Exception as exc:
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        logger.exception("Self-test VoiceNote thất bại")
        rc = 1
    finally:
        if app is not None:
            try:
                app.shutdown_cleanly()
            except Exception:
                pass
        elif root is not None:
            try:
                if root.winfo_exists():
                    root.destroy()
            except Exception:
                pass

    if report_path:
        out_abs = os.path.abspath(report_path)
        out_dir = os.path.dirname(out_abs)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    elif sys.stdout is not None:
        try:
            sys.stdout.write(json.dumps(report, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception:
            pass
    return rc


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args:
        if sys.stdout is not None:
            try:
                sys.stdout.write(f"VoiceNote {APP_VERSION}\n")
                sys.stdout.flush()
            except Exception:
                pass
        return 0
    if "--quit" in args:
        return 0 if request_running_instance_quit() else 1
    if "--enable-autostart" in args:
        return 0 if set_autostart_enabled(True) else 1
    if "--disable-autostart" in args:
        return 0 if set_autostart_enabled(False) else 1
    if "--autostart-status" in args:
        enabled_now = is_autostart_enabled()
        if sys.stdout is not None:
            try:
                sys.stdout.write(("enabled\n" if enabled_now else "disabled\n"))
                sys.stdout.flush()
            except Exception:
                pass
        return 0 if enabled_now else 1
    if "--self-test" in args:
        out_path = None
        if "--self-test-out" in args:
            idx = args.index("--self-test-out")
            if idx + 1 < len(args):
                out_path = args[idx + 1]
        return run_self_test(report_path=out_path)

    start_minimized = "--minimized" in args
    singleton = None
    try:
        _enable_windows_shell_integration()
        singleton = _acquire_single_instance_or_focus_existing()
        root = tk.Tk()
        root.withdraw()
        app = VoiceNoteApp(root, enable_tray=True, frameless=True, hide_from_taskbar=True)
        root.update_idletasks()
        app.enable_frameless_chrome()
        if not start_minimized:
            root.deiconify()
            root.update()
            app.enable_frameless_chrome()
        root.mainloop()
        return 0
    except Exception:
        logger.exception("Lỗi nghiêm trọng khi khởi chạy VoiceNote")
        raise
    finally:
        if singleton and sys.platform == "win32":
            k32, m_handle = singleton
            if m_handle:
                k32.CloseHandle(m_handle)


if __name__ == "__main__":
    rc = main()
    if rc:
        sys.exit(rc)
