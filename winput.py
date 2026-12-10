"""Windows mouse and keyboard control through SendInput (ctypes, no extra packages)."""

import ctypes
import io
import os
import struct
import subprocess
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)

# Named keys the phone can send. Values are Windows virtual-key codes.
VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11,
    "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "win": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "apps": 0x5D, "browserback": 0xA6, "browserforward": 0xA7,
    # Punctuation keys, named by their US-layout character (for shortcuts like Ctrl+/).
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK[_c] = ord(_c.upper())

# Modifiers a mouse click can be sent with (Shift+click, Ctrl+click).
MODIFIERS = ("ctrl", "shift", "alt")

# These need the "extended key" flag or Windows treats them as numpad keys.
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5D, 0xA6, 0xA7}

BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, 0)
    return inp


def _key(vk=0, scan=0, flags=0):
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return inp


def move(x, y):
    user32.SetCursorPos(int(x), int(y))


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def button(name, down):
    flags = BUTTONS.get(name)
    if flags is None:
        return
    _send(_mouse(flags[0] if down else flags[1]))


def click(name, count=1):
    flags = BUTTONS.get(name)
    if flags is None:
        return
    for _ in range(max(1, min(int(count), 3))):
        _send(_mouse(flags[0]), _mouse(flags[1]))


def wheel(dy=0, dx=0):
    # Positive dy scrolls up (Windows convention, 120 = one notch).
    if dy:
        _send(_mouse(MOUSEEVENTF_WHEEL, int(dy)))
    if dx:
        _send(_mouse(MOUSEEVENTF_HWHEEL, int(dx)))


def type_text(text):
    """Type any Unicode text (works for Chinese, emoji, etc.)."""
    events = []
    for ch in text:
        if ch == "\n":
            events += [_key(VK["enter"]), _key(VK["enter"], flags=KEYEVENTF_KEYUP)]
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            events.append(_key(scan=code, flags=KEYEVENTF_UNICODE))
            events.append(_key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    if events:
        _send(*events)


def _vk_event(code, up):
    flags = KEYEVENTF_EXTENDEDKEY if code in EXTENDED else 0
    return _key(code, flags=flags | (KEYEVENTF_KEYUP if up else 0))


def combo(names):
    """Press keys in order, release in reverse, e.g. ["ctrl", "c"]."""
    codes = [VK[n] for n in names if n in VK]
    if not codes:
        return
    _send(*[_vk_event(c, False) for c in codes], *[_vk_event(c, True) for c in reversed(codes)])


def hold(names, down):
    """Press (down=True) or release keys without the other half, e.g. Shift during a click."""
    codes = [VK[n] for n in names if n in VK]
    if codes:
        _send(*[_vk_event(c, not down) for c in (codes if down else reversed(codes))])


# --- process settings -------------------------------------------------------

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def make_dpi_aware():
    """So screen capture and cursor positions use real pixels on scaled displays."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()


def keep_awake(system, display):
    """Stop Windows sleeping (system) and turning the screen off (display)."""
    flags = ES_CONTINUOUS
    if system:
        flags |= ES_SYSTEM_REQUIRED
    if display:
        flags |= ES_DISPLAY_REQUIRED
    kernel32.SetThreadExecutionState(flags)


# --- switching between app windows ----------------------------------------------

dwmapi = ctypes.WinDLL("dwmapi")

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14
SW_RESTORE = 9
MONITOR_DEFAULTTONEAREST = 2
MOUSEEVENTF_MOVE = 0x0001
VK_MENU = 0x12
SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.IsIconic.argtypes = (wintypes.HWND,)
user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.BringWindowToTop.argtypes = (wintypes.HWND,)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.MonitorFromWindow.restype = wintypes.HMONITOR
dwmapi.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


MONITORINFOF_PRIMARY = 1
MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
user32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                       MONITORENUMPROC, wintypes.LPARAM)


def _monitor(hmon):
    info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
    if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        return None
    r = info.rcMonitor
    return {"left": r.left, "top": r.top, "width": r.right - r.left, "height": r.bottom - r.top,
            "primary": bool(info.dwFlags & MONITORINFOF_PRIMARY), "device": info.szDevice}


def monitors():
    """The PC's screens, left to right (then top to bottom), in real pixels: {left, top,
    width, height, primary, device}. Cheap enough to ask every frame, so a screen plugged
    in, unplugged or set to another resolution shows up right away."""
    found = []

    def visit(hmon, _hdc, _rect, _):
        m = _monitor(hmon)
        if m and m["width"] > 0 and m["height"] > 0:
            found.append(m)
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(visit), 0)
    return sorted(found, key=lambda m: (m["left"], m["top"]))


def window_screen(hwnd):
    """The device name of the screen a window is (mostly) on."""
    m = _monitor(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST))
    return m["device"] if m else None


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _cloaked(hwnd):
    # Hidden-but-"visible" windows: suspended Store apps, other virtual desktops.
    val = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return val.value != 0


def app_windows():
    """The windows Alt+Tab would show, most recently used first."""
    found = []

    def visit(hwnd, _):
        if (user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, GW_OWNER)
                and user32.GetWindowTextLengthW(hwnd) > 0):
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if (not ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) and not _cloaked(hwnd)
                    and _class_name(hwnd) not in SKIP_CLASSES):
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found


def foreground_window():
    return user32.GetForegroundWindow()


def activate_window(hwnd):
    """Bring a window to the front (where it is), restoring it if minimized."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows only lets the program that sent the latest input switch windows; a zero-size
    # mouse move makes that us without touching anything on screen.
    _send(_mouse(MOUSEEVENTF_MOVE))
    ok = user32.SetForegroundWindow(hwnd)
    if not ok:
        _send(_key(VK_MENU), _key(VK_MENU, flags=KEYEVENTF_KEYUP))
        ok = user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    return bool(ok)


# --- clipboard: text, and files copied in File Explorer --------------------------

CF_UNICODETEXT = 13
CF_BITMAP = 2                 # a picture (Windows also offers it as CF_DIB)
CF_DIB = 8                    # a picture, as a bitmap
CF_DIBV5 = 17
CF_HDROP = 15                 # files copied in File Explorer
GMEM_MOVEABLE = 0x0002
DROPEFFECT_COPY = 1

shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")
shell32.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
shell32.DragQueryFileW.restype = wintypes.UINT

user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = (wintypes.HWND,)
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.restype = wintypes.HGLOBAL

# Formats a program adds to say "don't sync or remember this copy" (password managers do,
# for passwords). Windows' own clipboard history and cloud sync respect them; so does this.
NO_SYNC_FORMAT = "ExcludeClipboardContentFromMonitorProcessing"
NO_SYNC_FLAGS = ("CanUploadToCloudClipboard", "CanIncludeInClipboardHistory")   # DWORD 0 = no


def clipboard_seq():
    """A number that changes every time anything is copied on this PC (cheap to ask)."""
    return user32.GetClipboardSequenceNumber()


def _open_clipboard(owner=None):
    for _ in range(25):
        if user32.OpenClipboard(owner):
            return True
        time.sleep(0.02)          # another program is using the clipboard right now
    return False


def _dword(fmt):
    h = user32.GetClipboardData(fmt)
    p = kernel32.GlobalLock(h) if h else None
    if not p:
        return None
    try:
        return ctypes.c_uint32.from_address(p).value if kernel32.GlobalSize(h) >= 4 else None
    finally:
        kernel32.GlobalUnlock(h)


def _marked_private():
    if user32.IsClipboardFormatAvailable(user32.RegisterClipboardFormatW(NO_SYNC_FORMAT)):
        return True
    for name in NO_SYNC_FLAGS:
        fmt = user32.RegisterClipboardFormatW(name)
        if user32.IsClipboardFormatAvailable(fmt) and _dword(fmt) == 0:
            return True
    return False


def _hdrop_files(h):
    """The paths in a CF_HDROP block (what File Explorer puts on the clipboard)."""
    files = []
    for i in range(shell32.DragQueryFileW(h, 0xFFFFFFFF, None, 0)):
        n = shell32.DragQueryFileW(h, i, None, 0) + 1
        buf = ctypes.create_unicode_buffer(n)
        shell32.DragQueryFileW(h, i, buf, n)
        files.append(buf.value)
    return files


def _has_picture():
    return any(user32.IsClipboardFormatAvailable(f)
               for f in (CF_DIB, CF_DIBV5, CF_BITMAP, user32.RegisterClipboardFormatW("PNG")))


def get_clipboard(max_chars):
    """What's copied on this PC, as (kind, value): ("text", s); ("files", [paths]) for files
    or folders copied in File Explorer; ("picture", None) for a picture alone (a screenshot,
    or Copy image in a browser), read with get_clipboard_picture; ("none", None) for nothing
    or something else; ("private", None) when the program that copied it marked it private;
    ("big", None) for text over max_chars; ("busy", None) if another program held the
    clipboard. Text wins over a picture copied with it (cells from a spreadsheet, say)."""
    if not _open_clipboard():
        return "busy", None
    try:
        if _marked_private():
            return "private", None
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            h = user32.GetClipboardData(CF_HDROP)
            files = _hdrop_files(h) if h else []
            if files:
                return "files", files
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ("picture", None) if _has_picture() else ("none", None)
        h = user32.GetClipboardData(CF_UNICODETEXT)
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return "none", None
        try:
            n = kernel32.GlobalSize(h) // 2
            if n > max_chars + 1:
                return "big", None
            return "text", ctypes.wstring_at(p, n).split("\0", 1)[0]
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def get_clipboard_picture(max_pixels=50_000_000):
    """The picture copied on this PC: (PNG bytes, the picture opened with PIL), or None
    (no picture, over max_pixels, or the clipboard stayed busy). A PNG copied as one (most
    apps add it) is passed on as it is; a plain bitmap is turned into a PNG."""
    from PIL import Image
    for _ in range(25):
        try:
            fmt, data = Image.core.grabclipboard_win32()   # (what ImageGrab.grabclipboard uses)
            break
        except OSError:
            time.sleep(0.02)          # another program is using the clipboard right now
    else:
        return None
    if fmt not in ("PNG", "DIB") or not data:
        return None
    try:
        im = Image.open(io.BytesIO(data), formats=[fmt])
        if im.width * im.height > max_pixels:
            return None
        im.load()
        if fmt == "PNG":
            return bytes(data), im
        if im.mode == "RGBA" and im.getextrema()[3] == (0, 0):
            im = im.convert("RGB")    # a bitmap that doesn't use its see-through channel
        out = io.BytesIO()
        im.save(out, "PNG", compress_level=1)
        return out.getvalue(), im
    except Exception:
        return None


def _set_clipboard(items):
    """Replace what's copied with [(format, bytes), ...]. Returns the new clipboard sequence
    number, or None if another program held the clipboard too long."""
    handles = []
    for fmt, data in items:
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            for _, other in handles:
                kernel32.GlobalFree(other)
            return None
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        handles.append((fmt, h))
    # Windows wants a window to own what's copied; a hidden one made just for this will do.
    owner = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
    try:
        if not _open_clipboard(owner):
            for _, h in handles:
                kernel32.GlobalFree(h)
            return None
        try:
            user32.EmptyClipboard()
            for i, (fmt, h) in enumerate(handles):
                if not user32.SetClipboardData(fmt, h):
                    for _, rest in handles[i:]:
                        kernel32.GlobalFree(rest)     # still ours: Windows didn't take them
                    return None
        finally:
            user32.CloseClipboard()
        return clipboard_seq()
    finally:
        if owner:
            user32.DestroyWindow(owner)


def set_clipboard_text(text):
    """Put text on this PC's clipboard (replacing what was there)."""
    text = text.replace("\0", "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    return _set_clipboard([(CF_UNICODETEXT, text.encode("utf-16-le") + b"\0\0")])


def _hdrop_bytes(paths):
    # A DROPFILES header (the list starts at byte 20 and is in wide characters), then each
    # path ending in a NUL, and one more NUL to end the list.
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(paths) + "\0\0").encode("utf-16-le")


def set_clipboard_files(paths, picture=None):
    """Put files on this PC's clipboard as if copied in File Explorer, so Ctrl+V pastes them
    into a folder, an email or a chat. With picture (the path of one of them, a picture),
    the picture itself is on the clipboard too, so pasting into a document or Paint gives
    the picture rather than a file."""
    items = [(CF_HDROP, _hdrop_bytes(paths)),
             (user32.RegisterClipboardFormatW("Preferred DropEffect"),
              struct.pack("<I", DROPEFFECT_COPY))]
    if picture:
        items += _picture_formats(picture)
    return _set_clipboard(items)


def _picture_formats(path):
    """A picture file as Windows apps expect it on the clipboard: PNG (keeps transparency)
    for apps that take it, and a plain bitmap for the rest. [] if it isn't a picture."""
    from PIL import Image
    try:
        if os.path.getsize(path) > 40_000_000:
            return []
        with Image.open(path) as im:
            if im.width * im.height > 50_000_000:
                return []
            im.load()
            if im.format == "PNG":
                with open(path, "rb") as f:
                    png = f.read()
            else:
                b = io.BytesIO()
                im.save(b, "PNG")
                png = b.getvalue()
            rgba = im.convert("RGBA")
            flat = Image.new("RGB", im.size, "white")     # see-through parts become white
            flat.paste(rgba, mask=rgba.getchannel("A"))
            bmp = io.BytesIO()
            flat.save(bmp, "BMP")
    except Exception:
        return []
    return [(user32.RegisterClipboardFormatW("PNG"), png),
            (CF_DIB, bmp.getvalue()[14:])]      # a bitmap file minus its 14-byte file header


kernel32.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
kernel32.GetFileAttributesW.restype = wintypes.DWORD
kernel32.SetFileAttributesW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
FILE_ATTRIBUTE_HIDDEN = 0x2


def set_hidden(path, hidden):
    """Hide a file in File Explorer (or show it again)."""
    a = kernel32.GetFileAttributesW(path)
    if a != 0xFFFFFFFF:
        kernel32.SetFileAttributesW(path, a | FILE_ATTRIBUTE_HIDDEN if hidden
                                    else a & ~FILE_ATTRIBUTE_HIDDEN)


# --- files: where they're saved, and showing them -----------------------------------

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


FOLDERID_DOWNLOADS = GUID(0x374DE290, 0x123F, 0x4565,
                          (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
shell32.SHGetKnownFolderPath.argtypes = (ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                         ctypes.POINTER(ctypes.c_void_p))
shell32.SHGetKnownFolderPath.restype = ctypes.c_long
shell32.ILCreateFromPathW.argtypes = (wintypes.LPCWSTR,)
shell32.ILCreateFromPathW.restype = ctypes.c_void_p
shell32.ILFree.argtypes = (ctypes.c_void_p,)
shell32.SHOpenFolderAndSelectItems.argtypes = (ctypes.c_void_p, wintypes.UINT,
                                               ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD)
shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
ole32.CoInitializeEx.restype = ctypes.c_long
user32.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
ASFW_ANY = 0xFFFFFFFF
COINIT_APARTMENTTHREADED = 0x2


def downloads_folder():
    """This PC's Downloads folder (wherever the user has moved it)."""
    p = ctypes.c_void_p()
    if shell32.SHGetKnownFolderPath(ctypes.byref(FOLDERID_DOWNLOADS), 0, None, ctypes.byref(p)) == 0:
        try:
            path = ctypes.wstring_at(p.value)
        finally:
            ole32.CoTaskMemFree(p)
        if path:
            return path
    return os.path.join(os.path.expanduser("~"), "Downloads")


def show_files(paths):
    """Open File Explorer on the PC at these files' folder, with them selected."""
    folder = os.path.dirname(paths[0])
    paths = [p for p in paths if os.path.dirname(p) == folder]
    # We sent the latest input, so we may let Explorer come to the front.
    _send(_mouse(MOUSEEVENTF_MOVE))
    user32.AllowSetForegroundWindow(ASFW_ANY)
    ok = False
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    try:
        where = shell32.ILCreateFromPathW(folder)
        items = [i for i in (shell32.ILCreateFromPathW(p) for p in paths) if i]
        try:
            if where and items:
                arr = (ctypes.c_void_p * len(items))(*items)
                ok = shell32.SHOpenFolderAndSelectItems(where, len(items), arr, 0) == 0
        finally:
            for i in items + ([where] if where else []):
                shell32.ILFree(i)
    finally:
        if hr >= 0:
            ole32.CoUninitialize()
    if not ok:
        subprocess.Popen(f'explorer /select,"{paths[0]}"')
