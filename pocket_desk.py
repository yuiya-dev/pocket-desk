"""Pocket Desk - control this Windows PC from your phone over Tailscale.

Run:  python pocket_desk.py
First run opens a "Create password" page in this PC's browser. After that, open the
phone address shown there (this PC's Tailscale address) in the phone's browser.
"""

import argparse
import asyncio
import collections
import concurrent.futures
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import quote

import mss
from aiohttp import WSMsgType, web
from PIL import Image

import winput
import wsound

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
DEFAULT_CONFIG = APP_DIR / "config.json"

DEFAULTS = {
    "port": 8765,
    "bind": "tailscale",      # "tailscale" = this PC + its Tailscale address (100.x)
                              # "local" = this PC only (e.g. behind Tailscale Serve)
    "fps": 15,
    "jpeg_quality": 60,
    "max_width": 1280,        # frames are scaled down to this width for the phone
    "sharp": True,            # ...but sharper for a device zoomed in or with a big window
    "keep_awake": True,       # stop Windows sleeping while Pocket Desk runs
    "session_days": 30,       # how long a phone stays logged in
    "phone_url": None,        # address shown on the setup page; normally worked out from Tailscale
    "password": None,         # {"salt": hex, "iterations": n, "hash": hex}
    "secret": None,           # signs login cookies; changes with the password
}

MAX_FAILS = 5                 # wrong passwords before a lockout
LOCKOUT_SECONDS = 300
PBKDF2_ITERATIONS = 600_000
LOOPBACK = {"127.0.0.1", "::1"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
CLIP_MAX_CHARS = 500_000      # longest clipboard text shared with a phone or laptop
MAX_MESSAGE = 2_097_152       # biggest message a phone or laptop may send (2 MB: a long paste)
KEEP_FREE = 1 << 30           # files sent to the PC must leave at least 1 GB of disk free
OFFER_GRACE = 1800            # files copied on the PC stay downloadable 30 min after the next copy
SCAN_LIMIT = 20_000           # files counted (for the size shown) in a copied folder
PASTE_DIR = Path(tempfile.gettempdir()) / "Pocket Desk pastes"   # files pasted with Ctrl+V
BATCH_ID = re.compile(r"[A-Za-z0-9_-]{8,40}")
SOUND_HEADER = b"\x01\x00"     # starts each piece of sound sent (a screen frame starts 0xFF)
SOUND_QUEUE = 12                # pieces of sound (~0.5 s) waiting for a slow phone, at most

log = logging.getLogger("pocket-desk")


# --- config & password -------------------------------------------------------

def load_config(path):
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    return cfg


def save_config(path, cfg):
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def hash_password(password, salt=None, iterations=PBKDF2_ITERATIONS):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return {"salt": salt.hex(), "iterations": iterations, "hash": digest.hex()}


def check_password(password, stored):
    if not stored:
        return False
    got = hash_password(password, bytes.fromhex(stored["salt"]), stored["iterations"])
    return hmac.compare_digest(got["hash"], stored["hash"])


def make_token(secret_hex, days):
    exp = str(int(time.time() + days * 86400))
    sig = hmac.new(bytes.fromhex(secret_hex), exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def token_valid(secret_hex, token):
    try:
        exp, sig = token.split(".", 1)
        if int(exp) < time.time():
            return False
        good = hmac.new(bytes.fromhex(secret_hex), exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, good)
    except (ValueError, TypeError, AttributeError):
        return False


# --- network -----------------------------------------------------------------

# Tailscale's installer adds it to PATH, but a program started before that doesn't see it.
TAILSCALE = shutil.which("tailscale") or os.path.join(
    os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")


def _tailscale(*args):
    try:
        out = subprocess.run(
            [TAILSCALE, *args], capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def tailscale_ip():
    lines = _tailscale("ip", "-4").strip().splitlines()
    return lines[0] if lines and lines[0].startswith("100.") else None


def tailscale_dns_name():
    try:
        return json.loads(_tailscale("status", "--json"))["Self"]["DNSName"].rstrip(".") or None
    except (ValueError, KeyError, TypeError):
        return None


def fixed_hosts(bind):
    """Addresses to listen on, for any `bind` other than "tailscale"."""
    if bind == "local":
        return ["127.0.0.1"]
    return [h.strip() for h in str(bind).split(",") if h.strip()]


async def wait_for_tailscale_ip():
    while True:
        ip = await asyncio.to_thread(tailscale_ip)
        if ip:
            return ip
        log.warning("Tailscale is not connected yet; retrying in 15s")
        await asyncio.sleep(15)


def qr_svg(text):
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return ""
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    return img.to_string(encoding="unicode")


# --- files ----------------------------------------------------------------------
# Files copied in File Explorer can be downloaded by a logged-in phone or laptop (only those:
# nothing else on the PC can be browsed). Files sent from a phone or laptop are saved in the
# PC's Downloads folder, never over an existing file. File names are never logged.

def display_name(path):
    p = path.rstrip("\\/")
    return os.path.basename(p) or p.rstrip(":") or "files"     # "D:\\" -> "D"


def _is_link(entry):
    try:
        return entry.is_symlink() or entry.is_junction()
    except OSError:
        return True


def tree(top):
    """Everything inside a folder, without following links: ("file", path, size), and
    ("dir", path, 0) for each empty folder. Parts that can't be read are skipped."""
    stack = [top]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        if not entries:
            yield "dir", folder, 0
        for e in entries:
            if _is_link(e):
                continue
            try:
                if e.is_dir():
                    stack.append(e.path)
                elif e.is_file():
                    yield "file", e.path, e.stat().st_size
            except OSError:
                continue


def describe_files(paths):
    """What to tell phones and laptops about files copied on the PC: (paths that still
    exist, {items, more, count, size, over, name, zip})."""
    deadline = time.monotonic() + 1.5
    items, alive, count, size, over = [], [], 0, 0, False
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        alive.append(p)
        is_dir = stat.S_ISDIR(st.st_mode)
        if len(items) < 50:
            items.append({"n": display_name(p), "d": 1} if is_dir
                         else {"n": display_name(p), "s": st.st_size})
        if not is_dir:
            count, size = count + 1, size + st.st_size
        elif not over:
            for kind, _, n in tree(p):
                if kind == "file":
                    count, size = count + 1, size + n
                if count >= SCAN_LIMIT or time.monotonic() > deadline:
                    over = True           # a huge folder: "over N files"
                    break
    if not alive:
        return [], None
    zipped = len(alive) > 1 or "d" in items[0]
    first = display_name(alive[0])
    name = (first if not zipped else f"{first}.zip" if len(alive) == 1
            else f"{os.path.splitext(first)[0]} and {len(alive) - 1} more.zip")
    return alive, {"items": items, "more": len(alive) - len(items), "count": count,
                   "size": size, "over": over, "name": name, "zip": zipped}


def zip_entries(paths):
    """(kind, path, name in the zip) for everything copied, folders included."""
    used = set()
    for p in paths:
        top = display_name(p)
        stem, ext = os.path.splitext(top)
        n = 1
        while top.lower() in used:            # two copied things with the same name
            n += 1
            top = f"{stem} ({n}){ext}"
        used.add(top.lower())
        if os.path.isdir(p):
            for kind, full, _ in tree(p):
                rel = os.path.relpath(full, p).replace("\\", "/")
                arc = top if rel == "." else f"{top}/{rel}"
                yield kind, full, arc + "/" if kind == "dir" else arc
        elif os.path.isfile(p):
            yield "file", p, top


# Already-compressed files go into a zip as they are; squeezing them again only costs time.
STORED = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif", ".mp4", ".mov",
          ".m4v", ".mkv", ".webm", ".avi", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac",
          ".zip", ".7z", ".rar", ".gz", ".xz", ".bz2", ".zst", ".docx", ".xlsx", ".pptx", ".jar"}


class _Stopped(Exception):
    """The phone or laptop stopped downloading."""


class ZipPipe:
    """Where the zip is written (on a worker thread): hands it on to the event loop in
    pieces, waiting while the network catches up."""

    def __init__(self, loop, queue):
        self.loop, self.queue = loop, queue
        self.stop = threading.Event()
        self.buf = bytearray()

    def write(self, b):
        if self.stop.is_set():
            raise _Stopped
        self.buf += b
        if len(self.buf) >= 256 * 1024:
            self._hand_on(bytes(self.buf))
            self.buf.clear()
        return len(b)

    def flush(self):
        pass

    def _hand_on(self, item):
        fut = asyncio.run_coroutine_threadsafe(self.queue.put(item), self.loop)
        while True:
            try:
                return fut.result(timeout=0.5)
            except TimeoutError:
                if self.stop.is_set():
                    fut.cancel()
                    raise _Stopped from None

    def run(self, paths):
        """Write the zip of these files and folders (on a worker thread)."""
        skipped = 0
        try:
            with zipfile.ZipFile(self, "w", zipfile.ZIP_DEFLATED, compresslevel=1,
                                 strict_timestamps=False) as zf:
                for kind, full, arc in zip_entries(paths):
                    if kind == "dir":
                        zf.mkdir(arc)
                        continue
                    stored = os.path.splitext(arc)[1].lower() in STORED
                    try:
                        zf.write(full, arc, compress_type=zipfile.ZIP_STORED if stored else None)
                    except (PermissionError, FileNotFoundError):
                        skipped += 1          # in use or gone: nothing of it was written yet
            if self.buf:
                self._hand_on(bytes(self.buf))
            self._hand_on(None)
            if skipped:
                log.info("Zip download: %d file(s) couldn't be read and were left out", skipped)
        except _Stopped:
            pass
        except Exception as e:
            log.warning("Zip download failed: %s", type(e).__name__)
            try:
                self._hand_on(e)
            except _Stopped:
                pass


def attachment(name, how="attachment"):
    """Content-Disposition for a download called `name` (any language)."""
    plain = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;%' else "_" for c in name)
    return f"{how}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def thumbnail(im):
    """A small JPEG preview of a picture (for the "Copied on the PC" pop-up)."""
    small = im.copy()
    small.thumbnail((240, 240))
    if small.mode != "RGB":
        rgba = small.convert("RGBA")
        small = Image.new("RGB", rgba.size, "white")     # see-through parts become white
        small.paste(rgba, mask=rgba.getchannel("A"))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=75)
    return out.getvalue()


def download_type(name):
    """Pictures, video, sound and PDFs keep their type (phones can preview them); anything
    else is a plain download."""
    t = mimetypes.guess_type(name)[0] or ""
    if t.startswith(("image/", "video/", "audio/")) and t != "image/svg+xml" or t == "application/pdf":
        return t
    return "application/octet-stream"


BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10))}


def clean_name(part):
    """A file or folder name made safe for Windows, or None if nothing usable is left."""
    s = BAD_CHARS.sub("_", part).strip().rstrip(". ")
    if not s:
        return None
    if s.split(".")[0].strip().upper() in RESERVED:
        s = "_" + s
    if len(s) > 120:
        stem, ext = os.path.splitext(s)
        ext = ext[:20]
        s = stem[:120 - len(ext)].rstrip(". ") + ext
    return s


def clean_path(rel):
    """"Folder/sub/file.txt" from a phone or laptop -> safe parts, or None. ".." and the
    like are refused, so nothing can land outside the folder it's sent to."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or len(parts) > 32:
        return None
    clean = [clean_name(p) for p in parts]
    return None if None in clean else clean


def place(src, folder, name):
    """Move a finished file to folder/name, or "name (1)", "(2)"... if that's taken. An
    existing file is never replaced (Windows refuses to rename onto one)."""
    stem, ext = os.path.splitext(name)
    for i in range(10_000):
        dest = os.path.join(folder, name if i == 0 else f"{stem} ({i}){ext}")
        try:
            os.rename(src, dest)
            return dest
        except FileExistsError:
            continue
    raise FileExistsError


def new_folder(parent, name):
    """Make parent/name, or "name (1)"... if taken."""
    for i in range(10_000):
        path = os.path.join(parent, name if i == 0 else f"{name} ({i})")
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            continue
    raise FileExistsError


def clear_old_pastes():
    """Files pasted with Ctrl+V wait in a temp folder for a day, then go."""
    try:
        with os.scandir(PASTE_DIR) as it:
            old = [e.path for e in it if e.is_dir() and time.time() - e.stat().st_mtime > 86400]
    except OSError:
        return
    for path in old:
        shutil.rmtree(path, ignore_errors=True)


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


# --- screen capture ------------------------------------------------------------

def screen_label(mon, screens):
    """"Screen 2 of 2 (right, main)"."""
    i, n = screens.index(mon), len(screens)
    where = []
    if n == 2:
        side_by_side = screens[0]["left"] != screens[1]["left"]
        where.append(("left", "right")[i] if side_by_side else ("top", "bottom")[i])
    if mon["primary"]:
        where.append("main")
    return f"Screen {i + 1} of {n}" + (f" ({', '.join(where)})" if where else "")


class Screen:
    """Captures one of the PC's screens (the main one, unless a phone or laptop picked
    another) on one dedicated thread (mss is not thread-safe)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self._sct = None
        self.monitor = None
        self.screens = []         # the PC's screens, left to right, as last seen
        self.want = None          # device name of the screen picked to show (None = main)
        self._raw = None          # the last screenshot, and the picture made from it
        self._img = None
        self.frames = {}          # ...and the frames made of it so far, by width
        self.pic = 0              # which picture that is (counts up)

    @staticmethod
    def pick(screens, want):
        """The screen to show: the one picked, while it's still there; else the main one."""
        for mon in screens:
            if mon["device"] == want:
                return mon
        return next((m for m in screens if m["primary"]), screens[0] if screens else None)

    def show(self, mon, screens):
        """Show this screen from now on. The pointer comes along if it's on another one, so
        it's in sight (and the trackpad moves it from there)."""
        self.want = mon["device"]
        self.monitor, self.screens = mon, screens
        x, y = winput.cursor_pos()
        if not (mon["left"] <= x < mon["left"] + mon["width"]
                and mon["top"] <= y < mon["top"] + mon["height"]):
            winput.move(mon["left"] + mon["width"] // 2, mon["top"] + mon["height"] // 2)

    def state(self):
        """{"t": "screens"} for phones and laptops: how many screens, which one is shown."""
        mon, screens = self.monitor, self.screens
        i = screens.index(mon) if mon in screens else 0
        return {"t": "screens", "n": len(screens), "i": i,
                "label": screen_label(mon, screens) if mon in screens else ""}

    def _grab(self):
        if self._sct is None:
            self._sct = (getattr(mss, "MSS", None) or mss.mss)()
        want = self.want
        screens = winput.monitors()
        mon = self.pick(screens, want)
        if mon is None:               # (Windows listed no screens: shouldn't happen)
            mon = dict(self._sct.monitors[1 if len(self._sct.monitors) > 1 else 0],
                       primary=True, device="")
        if self.want == want:         # (not switched to another screen meanwhile)
            self.monitor, self.screens = mon, screens
        return self._sct.grab({k: mon[k] for k in ("left", "top", "width", "height")})

    def widths(self):
        """Widths frames are sent at: max_width normally, and sharper ones (up to the screen's
        own width) for a device that shows more pixels than that: a phone zoomed in, a
        laptop's big window."""
        native = (self.monitor or {}).get("width") or int(self.cfg["max_width"])
        sharp = (1920, 2560) if self.cfg["sharp"] else ()
        return sorted({min(w, native) for w in (int(self.cfg["max_width"]), *sharp)})

    def width_for(self, need):
        """The frame width for a device showing the whole screen `need` real pixels wide."""
        widths = self.widths()
        return next((w for w in widths if w >= need * 0.9), widths[-1]) if need else widths[0]

    def _grab_encoded(self, widths):
        """Look at the screen, and have a frame of it (self.frames, JPEG by width) at each
        width asked for. self.pic counts the pictures: it goes up when anything changed."""
        shot = self._grab()
        raw = shot.bgra                       # (a fresh copy every time)
        if raw != self._raw:
            self._raw = raw
            self._img = Image.frombuffer("RGB", shot.size, raw, "raw", "BGRX", 0, 1)
            self.frames = {}
            self.pic += 1
        for w in widths:
            if w in self.frames:              # (made already: nothing changed since)
                continue
            img = self._img
            if img.width > w:
                img = img.resize((w, round(img.height * w / img.width)), Image.BILINEAR)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=max(1, min(95, int(self.cfg["jpeg_quality"]))))
            self.frames = {**self.frames, w: buf.getvalue()}   # (read from the event loop)

    async def grab_encoded(self, widths):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.pool, self._grab_encoded, widths)

    def to_screen(self, nx, ny):
        """Phone sends 0..1 positions; turn them into real pixel coordinates."""
        mon = self.monitor or {"left": 0, "top": 0, "width": 1920, "height": 1080}
        nx = min(max(float(nx), 0.0), 1.0)
        ny = min(max(float(ny), 0.0), 1.0)
        x = mon["left"] + round(nx * (mon["width"] - 1))
        y = mon["top"] + round(ny * (mon["height"] - 1))
        return x, y

    def from_screen(self, x, y):
        mon = self.monitor
        if not mon:
            return None, None
        nx = (x - mon["left"]) / max(1, mon["width"] - 1)
        ny = (y - mon["top"]) / max(1, mon["height"] - 1)
        if not (0 <= nx <= 1 and 0 <= ny <= 1):
            return None, None
        return nx, ny

    _carry = (0.0, 0.0)

    def move_by(self, dx, dy):
        """Trackpad move by (dx, dy) screen pixels, keeping sub-pixel leftovers so slow,
        careful finger moves still add up."""
        mon = self.monitor or {"left": 0, "top": 0, "width": 1920, "height": 1080}
        dx = max(-4000.0, min(4000.0, dx))
        dy = max(-4000.0, min(4000.0, dy))
        x, y = winput.cursor_pos()
        if not (mon["left"] <= x < mon["left"] + mon["width"]
                and mon["top"] <= y < mon["top"] + mon["height"]):
            x, y = mon["left"] + mon["width"] // 2, mon["top"] + mon["height"] // 2
        fx = self._carry[0] + dx
        fy = self._carry[1] + dy
        ix, iy = int(fx), int(fy)
        self._carry = (fx - ix, fy - iy)
        nx = min(max(x + ix, mon["left"]), mon["left"] + mon["width"] - 1)
        ny = min(max(y + iy, mon["top"]), mon["top"] + mon["height"] - 1)
        winput.move(nx, ny)


# --- app -----------------------------------------------------------------------

class Outbox:
    """Per-phone mailbox holding only the newest frame and pointer position, so a slow
    connection skips stale frames instead of falling behind."""

    def __init__(self):
        self.frame = None
        self.cursor = None
        self.last_cursor = None
        self.seq = 0               # last pointer move from this phone that was applied
        self.need = 0              # how many real pixels across it shows the PC's screen at
        self.sent = None           # (picture, width) of the frame it was last sent
        self.notes = []
        self.sound = False         # plays the PC's sound
        self.audio = collections.deque()
        self.ready = asyncio.Event()

    def put_audio(self, piece):
        self.audio.append(piece)
        while len(self.audio) > SOUND_QUEUE:   # a slow connection: drop the oldest, stay live
            self.audio.popleft()
        self.ready.set()

    def put_frame(self, frame):
        self.frame = frame
        self.ready.set()

    def put_cursor(self, cursor):
        self.cursor = cursor
        self.ready.set()

    def put_note(self, text):
        self.put_message({"t": "note", "s": text})

    def put_message(self, msg):
        self.notes.append(json.dumps(msg))
        self.ready.set()


class PocketDesk:
    def __init__(self, cfg, config_path):
        self.cfg = cfg
        self.config_path = config_path
        self.screen = Screen(cfg)
        self.fails = {}               # client ip -> (count, first_fail_time)
        self.clients = {}             # ws -> Outbox
        self.broadcaster = None
        self._phone_url = None
        self._win_order = []          # Next app button: fixed cycling order
        self._win_used = 0.0
        self._held_mods = []          # Shift/Ctrl/Alt held down for a mouse press (Shift+drag)
        self._clip_seq = None         # PC clipboard change number last shared (None = not looked yet)
        self._clip_own = None         # ...and the one our own paste made (not news to anyone)
        self._clip_task = None        # a clipboard read in progress
        self._clip_pasting = 0        # pastes being put on the clipboard right now
        self._offer = None            # files copied on the PC that phones and laptops may download
        self._picture = None          # ...and the latest picture copied on it
        self._batches = {}            # files being sent from a phone or laptop, by batch id
        self._screens_msg = None      # the PC's screens as phones and laptops were last told
        self.sound = wsound.Capture(self._sound_arrived, self._sound_failed)
        self._loop = None
        self._tasks = set()           # background jobs, kept so they aren't garbage-collected

    # ---- who is asking ----
    @staticmethod
    def client_ip(request):
        fwd = request.headers.get("X-Forwarded-For")
        if request.remote in LOOPBACK and fwd:
            return fwd.split(",")[0].strip()   # real phone address from Tailscale Serve
        return request.remote or "?"

    @staticmethod
    def is_this_pc(request):
        """True only for a browser on this PC itself, never for forwarded phone traffic."""
        if request.app.get("dev_phone_view"):
            return False  # test copies only: lets a PC browser see the phone pages
        host = request.host.rsplit(":", 1)[0] if not request.host.startswith("[") \
            else request.host.split("]")[0] + "]"
        return (
            request.remote in LOOPBACK
            and host in LOCAL_HOSTS
            and "X-Forwarded-For" not in request.headers
            and not any(h.lower().startswith("tailscale-") for h in request.headers)
        )

    @staticmethod
    def same_origin(request):
        origin = request.headers.get("Origin")
        if origin is None:
            return True
        allowed = {request.host, request.headers.get("X-Forwarded-Host", "")}
        return origin.split("://", 1)[-1] in allowed

    def phone_url(self):
        if self.cfg.get("phone_url"):
            return self.cfg["phone_url"]
        if not self._phone_url:           # keep asking until Tailscale is up
            name = tailscale_dns_name()
            if self.cfg["bind"] == "tailscale":
                ip = tailscale_ip()
                self._phone_url = f"http://{ip}:{self.cfg['port']}" if ip else ""
            else:
                self._phone_url = f"http://{name}" if name else ""
        return self._phone_url

    # ---- auth ----
    def logged_in(self, request):
        secret = self.cfg.get("secret")
        return bool(secret) and token_valid(secret, request.cookies.get("pd_session", ""))

    def _locked_out(self, ip):
        count, since = self.fails.get(ip, (0, 0))
        if time.time() - since >= LOCKOUT_SECONDS:
            self.fails.pop(ip, None)
            return False
        return count >= MAX_FAILS

    # ---- pages ----
    async def index(self, request):
        if self.is_this_pc(request):
            page = "setup.html"
        elif not self.cfg.get("password"):
            return web.Response(text="Pocket Desk isn't set up yet. Finish setup on the PC.")
        else:
            page = "index.html" if self.logged_in(request) else "login.html"
        return web.FileResponse(STATIC_DIR / page, headers={"Cache-Control": "no-store"})

    async def state(self, request):
        if not self.is_this_pc(request):
            raise web.HTTPForbidden()
        url = await asyncio.to_thread(self.phone_url)
        return web.json_response({
            "has_password": bool(self.cfg.get("password")),
            "phone_url": url,
            "qr": qr_svg(url) if url else "",
            "phones_connected": len(self.clients),
        })

    async def setup(self, request):
        if not self.is_this_pc(request) or not self.same_origin(request):
            raise web.HTTPForbidden()
        data = await request.post()
        pw, again = str(data.get("password", "")), str(data.get("confirm", ""))
        if len(pw) < 8:
            return web.json_response({"ok": False, "error": "Use at least 8 characters."}, status=400)
        if len(pw) > 256:
            return web.json_response({"ok": False, "error": "That's too long."}, status=400)
        if pw != again:
            return web.json_response({"ok": False, "error": "The two passwords don't match."}, status=400)
        stored = await asyncio.to_thread(hash_password, pw)
        self.cfg["password"] = stored
        self.cfg["secret"] = secrets.token_hex(32)   # logs out every phone
        disk = load_config(self.config_path)
        disk.update(password=stored, secret=self.cfg["secret"])
        save_config(self.config_path, disk)
        for ws in list(self.clients):
            await ws.close()
        log.info("Password set from this PC")
        return web.json_response({"ok": True})

    async def login(self, request):
        ip = self.client_ip(request)
        if not self.same_origin(request):
            raise web.HTTPForbidden()
        if self._locked_out(ip):
            log.warning("Login blocked (lockout) from %s", ip)
            return web.json_response({"ok": False, "error": "Too many tries. Wait 5 minutes."}, status=429)
        data = await request.post()
        password = str(data.get("password", ""))[:256]
        ok = await asyncio.to_thread(check_password, password, self.cfg.get("password"))
        if not ok:
            count, since = self.fails.get(ip, (0, time.time()))
            self.fails[ip] = (count + 1, since)
            log.warning("Wrong password from %s (%d/%d)", ip, count + 1, MAX_FAILS)
            await asyncio.sleep(1)  # slow down guessing
            return web.json_response({"ok": False, "error": "Wrong password."}, status=401)
        self.fails.pop(ip, None)
        days = self.cfg["session_days"]
        log.info("Logged in from %s", ip)
        resp = web.json_response({"ok": True})
        secure = request.secure or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie("pd_session", make_token(self.cfg["secret"], days), httponly=True,
                        samesite="Strict", secure=secure, max_age=int(days * 86400))
        return resp

    async def logout(self, request):
        resp = web.Response(status=302, headers={"Location": "/"})
        resp.del_cookie("pd_session")
        return resp

    # ---- streaming ----
    def cursor_state(self):
        """Where the PC's mouse pointer is, as 0..1 of the screen shown (None if off it)."""
        nx, ny = self.screen.from_screen(*winput.cursor_pos())
        if nx is None:
            return None
        mon = self.screen.monitor
        return {"t": "cursor", "x": round(nx, 5), "y": round(ny, 5),
                "w": mon["width"], "h": mon["height"]}

    @staticmethod
    def send_cursor(box, state):
        # "q" = the last phone move applied, so the phone can tell a stale report
        # (sent before its latest moves arrived) from a real one and not jump back.
        msg = json.dumps({**state, "q": box.seq})
        if msg != box.last_cursor:
            box.last_cursor = msg
            box.put_cursor(msg)

    async def broadcast_loop(self):
        interval = 1.0 / max(1, min(int(self.cfg["fps"]), 30))
        while self.clients:
            started = time.perf_counter()
            boxes = list(self.clients.values())
            sizes = {box: self.screen.width_for(box.need) for box in boxes}
            try:
                await self.screen.grab_encoded(set(sizes.values()))
            except Exception:
                log.exception("Screen capture failed")
                await asyncio.sleep(1)
            self.check_clipboard()
            self.announce_screens()           # a screen plugged in or unplugged
            cursor = self.cursor_state()
            for box in boxes:
                self.send_frame(box, sizes[box])
                if cursor:
                    self.send_cursor(box, cursor)
            await asyncio.sleep(max(0, interval - (time.perf_counter() - started)))
        self.broadcaster = None
        self._clip_seq = None
        self._screens_msg = None
        self._update_awake()

    def send_frame(self, box, width):
        """The screen as it is now, at this width, unless this device has it already."""
        frame, sent = self.screen.frames.get(width), (self.screen.pic, width)
        if frame and box.sent != sent:
            box.sent = sent
            box.put_frame(frame)

    def announce_screens(self, boxes=None):
        """Tell phones and laptops how many screens the PC has and which one they see (the
        🖥 button), when that changes; or tell `boxes` (just connected) right away."""
        state = self.screen.state()
        if not state["n"]:
            return
        if boxes is None:
            if state == self._screens_msg:
                return
            self._screens_msg = state
            boxes = list(self.clients.values())
        for box in boxes:
            box.put_message(state)

    def next_screen(self, step):
        """🖥 button: show the PC's next screen."""
        screens = winput.monitors()
        if len(screens) < 2:
            self.announce_screens()
            return "This PC has one screen"
        cur = self.screen.monitor or {}
        i = next((k for k, m in enumerate(screens) if m["device"] == cur.get("device")), -1)
        mon = screens[(i + step) % len(screens)]
        self.screen.show(mon, screens)
        self.announce_screens()
        log.info("Showing screen %d of %d", screens.index(mon) + 1, len(screens))
        return screen_label(mon, screens)

    def _update_awake(self):
        winput.keep_awake(system=self.cfg["keep_awake"], display=bool(self.clients))

    async def _sender(self, ws, box):
        try:
            while not ws.closed:
                await box.ready.wait()
                box.ready.clear()
                cursor, box.cursor = box.cursor, None
                frame, box.frame = box.frame, None
                notes, box.notes = box.notes, []
                while box.audio:               # sound first: it can't wait for a frame
                    await ws.send_bytes(box.audio.popleft())
                for note in notes:
                    await ws.send_str(note)
                if cursor:
                    await ws.send_str(cursor)
                if frame:
                    await ws.send_bytes(frame)
        except (ConnectionError, RuntimeError):
            pass  # phone went away; the main handler cleans up

    async def websocket(self, request):
        if not self.logged_in(request) or not self.same_origin(request):
            raise web.HTTPForbidden()
        # No compression: the frames are JPEGs already (and it only costs CPU).
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=MAX_MESSAGE, compress=False)
        await ws.prepare(request)
        log.info("Phone connected from %s", self.client_ip(request))

        box = Outbox()
        self.send_frame(box, self.screen.width_for(0))    # what the screen looks like, right away
        cursor = self.cursor_state()
        if cursor:
            self.send_cursor(box, cursor)
        if self._screens_msg:
            self.announce_screens([box])
        self.clients[ws] = box
        self._update_awake()
        if self.broadcaster is None:
            self.broadcaster = asyncio.create_task(self.broadcast_loop())
        sender = asyncio.create_task(self._sender(ws, box))

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                if not self.logged_in(request):
                    break  # password changed or login expired mid-connection
                try:
                    m = json.loads(msg.data)
                    if m.get("t") == "paste":
                        await self.paste(m, box)
                    elif m.get("t") == "clipget":
                        self._spawn(self.share_clipboard([box], asked=True))
                    elif m.get("t") == "showfiles":
                        self._spawn(self.show_sent_files(m.get("batch"), box))
                    elif m.get("t") == "sound":
                        self.set_sound(box, m.get("on") is True)
                    else:
                        self.handle_input(m, box)
                    if "q" in m:
                        box.seq = int(m["q"])
                except Exception:
                    log.exception("Bad input message")
        finally:
            sender.cancel()
            self.release_mods()       # never leave Shift or Ctrl stuck down on the PC
            self.clients.pop(ws, None)
            self._update_awake()
            self._update_sound()
            log.info("Phone disconnected")
        return ws

    # ---- sound ----
    # The PC's sound plays on phones and laptops that turn it on (🔇 Sound): recorded only
    # while at least one wants it, sent only to those, and never written anywhere.
    def set_sound(self, box, on):
        self._loop = asyncio.get_running_loop()
        box.sound = on
        if not on:
            box.audio.clear()
        self._update_sound()
        if on:
            box.put_message({"t": "sound", "on": True, "rate": wsound.RATE, "ch": wsound.CHANNELS})

    def _update_sound(self):
        listeners = sum(b.sound for b in self.clients.values())
        if listeners and not self.sound.running:
            self.sound.start()
            log.info("Sound on")
        elif not listeners and self.sound.running:
            self.sound.stop()
            log.info("Sound off")

    def _from_sound_thread(self, fn, *args):
        try:
            self._loop.call_soon_threadsafe(fn, *args)
        except (AttributeError, RuntimeError):
            pass                              # (shutting down)

    def _sound_arrived(self, pcm):            # on the sound thread
        self._from_sound_thread(self._send_sound, SOUND_HEADER + pcm)

    def _sound_failed(self, text):            # on the sound thread
        log.warning("Sound: %s", text)
        self._from_sound_thread(self._tell_listeners, {"t": "sound", "error": text})

    def _send_sound(self, piece):
        for box in self.clients.values():
            if box.sound:
                box.put_audio(piece)

    def _tell_listeners(self, msg):
        for box in self.clients.values():
            if box.sound:
                box.put_message(msg)

    def switch_window(self, step):
        """Next app button: go through every open window in a fixed order (Alt+Tab only ever
        flips between the last two). The order restarts from most-recent-first after a
        minute without presses."""
        wins = winput.app_windows()
        if time.time() - self._win_used > 60:
            self._win_order = []
        self._win_used = time.time()
        order = [h for h in self._win_order if h in wins] + [h for h in wins if h not in self._win_order]
        self._win_order = order
        if not order:
            return "No open windows"
        fg = winput.foreground_window()
        i = order.index(fg) if fg in order else -1
        target = order[(i + step) % len(order)]
        ok = winput.activate_window(target)
        title = winput.window_title(target) or "window"
        pos = f"{order.index(target) + 1}/{len(order)}"
        # A window on the PC's other screen: show that screen (rather than move the window).
        where = ""
        device = winput.window_screen(target) if ok else None
        if device and device != (self.screen.monitor or {}).get("device"):
            screens = winput.monitors()
            mon = next((m for m in screens if m["device"] == device), None)
            if mon and len(screens) > 1:
                self.screen.show(mon, screens)
                self.announce_screens()
                where = f"  · screen {screens.index(mon) + 1}"
        log.info("Switched to window %s (%s)%s", pos, "ok" if ok else "blocked",
                 ", on the other screen" if where else "")
        return f"{pos}  {title}{where}" if ok else f"Couldn't switch to {title}"

    # ---- clipboard ----
    # Text copied on the PC goes to every connected phone and laptop, which offer it (or, on a
    # laptop, copy it right away); text from a phone or laptop is put on the PC's clipboard and
    # pasted. Files copied in File Explorer are offered for download. The text itself and file
    # names are never logged.
    def check_clipboard(self):
        """Called every frame: share anything newly copied on the PC."""
        seq = winput.clipboard_seq()
        if self._clip_seq is None:            # first look: what was copied before isn't news
            self._clip_seq = seq
        elif (seq != self._clip_seq and not self._clip_pasting
              and not (self._clip_task and not self._clip_task.done())):
            if seq == self._clip_own:         # our own paste: the device it came from has it
                self._clip_seq = seq
            else:
                self._clip_task = self._spawn(self.share_clipboard(None, seq=seq))

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _read_clipboard(self):
        """(kind, value, clipboard change number), on a worker thread."""
        seq = winput.clipboard_seq()
        kind, value = winput.get_clipboard(CLIP_MAX_CHARS)
        if kind == "files":
            paths, info = describe_files(value)
            return ("files", (paths, info), seq) if paths else ("none", None, seq)
        if kind == "picture":
            pic = self._picture
            if pic and pic["seq"] == seq:
                return "picture", pic, seq    # the same copy, asked about again
            got = winput.get_clipboard_picture()
            if winput.clipboard_seq() != seq:
                return "busy", None, seq      # copied over while reading: look again
            if not got:
                return "none", None, seq
            png, im = got
            return "picture", {"png": png, "thumb": thumbnail(im), "w": im.width,
                               "h": im.height}, seq
        return kind, value, seq

    async def share_clipboard(self, boxes, seq=None, asked=False):
        kind, value, now = await asyncio.to_thread(self._read_clipboard)
        if kind == "busy" and not asked:
            return                            # another app has it open: try again next frame
        if seq is not None:
            self._clip_seq = seq
        msg = {"t": "clip", "kind": kind}
        if kind == "text":
            msg["s"] = value
        elif kind == "files":
            paths, info = value
            offer = self._offer
            if not offer or offer["paths"] != paths:
                offer = self._offer = {"id": secrets.token_urlsafe(18), "paths": paths,
                                       "name": info["name"]}
            offer["seq"], offer["seen"] = now, time.time()
            msg.update(info, id=offer["id"])
        elif kind == "picture":
            pic = value
            if pic is not self._picture:
                pic.update(id=secrets.token_urlsafe(18),
                           name=time.strftime("Picture %Y-%m-%d %H%M%S.png"))
                self._picture = pic
            pic["seq"], pic["seen"] = now, time.time()
            msg.update(id=pic["id"], name=pic["name"], w=pic["w"], h=pic["h"],
                       size=len(pic["png"]))
        if asked:
            msg["ask"] = True                 # an answer to opening the clipboard card
        for box in (boxes if boxes is not None else list(self.clients.values())):
            box.put_message(msg)

    async def paste(self, m, box):
        """Text from a phone or laptop: onto the PC's clipboard, then pasted with `keys`
        (normally Ctrl+V; none = only copy it)."""
        text = m.get("s")
        if not isinstance(text, str) or len(text) > CLIP_MAX_CHARS:
            box.put_note("That's too much text to send at once")
            return
        keys = m.get("keys") if isinstance(m.get("keys"), list) else []
        seq = await self.set_own_clipboard(winput.set_clipboard_text, text)
        if seq is None:
            box.put_note("The PC's clipboard is busy (another app is using it). Try again.")
            return
        if keys:
            await asyncio.sleep(0.03)         # let clipboard watchers (Win+V history) finish
            winput.combo([str(k).lower() for k in keys][:5])

    async def set_own_clipboard(self, fn, *args):
        """Change the PC's clipboard for a phone or laptop. While it's being set, and after,
        the change is ours: not something to send back as "copied on the PC"."""
        self._clip_pasting += 1
        try:
            seq = await asyncio.to_thread(fn, *args)
            if seq is not None:
                self._clip_own = seq
        finally:
            self._clip_pasting -= 1
        return seq

    # ---- files ----
    @staticmethod
    def _offer_open(o, offer_id):
        """Files or a picture copied on the PC, if offer_id is theirs and they may still be
        downloaded: while they're still copied, and for a while after something else is."""
        if not o or not hmac.compare_digest(o["id"], offer_id):
            return None
        if winput.clipboard_seq() == o["seq"] or time.time() - o["seen"] < OFFER_GRACE:
            return o
        return None

    async def picture(self, request):
        """A picture copied on the PC, as a PNG (?thumb=1: a small JPEG preview of it)."""
        if not self.logged_in(request):
            raise web.HTTPForbidden(text="Log in to Pocket Desk first.")
        pic = self._offer_open(self._picture, request.match_info["id"])
        if not pic:
            raise web.HTTPNotFound(text="That picture isn't copied on the PC any more. Copy it again.")
        thumb = request.query.get("thumb") == "1"
        if not thumb and not pic.get("sent"):
            pic["sent"] = True
            log.info("Sending a copied picture")
        # Kept by the browser for a while (private to it), so the preview and the download
        # don't fetch it twice; the address changes with every picture copied.
        return web.Response(
            body=pic["thumb"] if thumb else pic["png"],
            content_type="image/jpeg" if thumb else "image/png",
            headers={"Cache-Control": "private, max-age=1800", "Content-Security-Policy": "sandbox",
                     "Content-Disposition": attachment(pic["name"], "inline")})

    async def download(self, request):
        """Files copied on the PC: one file as it is; several, or a folder, as one zip."""
        if not self.logged_in(request):
            raise web.HTTPForbidden(text="Log in to Pocket Desk first.")
        offer = self._offer_open(self._offer, request.match_info["id"])
        paths = [p for p in offer["paths"] if os.path.exists(p)] if offer else []
        if not paths:
            raise web.HTTPNotFound(text="Those files aren't copied on the PC any more. Copy them again.")
        headers = {"Content-Disposition": attachment(offer["name"]), "Cache-Control": "no-store",
                   "Content-Security-Policy": "sandbox"}
        if not offer["name"].endswith(".zip") and os.path.isfile(paths[0]):
            headers["Content-Type"] = download_type(offer["name"])
            log.info("Sending a copied file")
            return web.FileResponse(paths[0], headers=headers)
        resp = web.StreamResponse(headers={**headers, "Content-Type": "application/zip"})
        if request.method == "HEAD":
            return resp
        await resp.prepare(request)
        log.info("Sending copied files as a zip")
        queue = asyncio.Queue(maxsize=8)
        pipe = ZipPipe(asyncio.get_running_loop(), queue)
        threading.Thread(target=pipe.run, args=(paths,), daemon=True).start()
        try:
            while (item := await queue.get()) is not None:
                if isinstance(item, Exception):
                    # Cut the connection so the browser sees a failed download, not a broken zip.
                    raise RuntimeError("zip failed") from item
                await resp.write(item)
            await resp.write_eof()
        except ConnectionError:
            log.info("A download stopped partway (the phone or laptop went away)")
        finally:
            pipe.stop.set()
        return resp

    def _batch(self, batch_id, paste):
        now = time.time()
        for k in [k for k, b in self._batches.items() if now - b["used"] > 6 * 3600]:
            del self._batches[k]
        b = self._batches.get(batch_id)
        if b is None:
            if len(self._batches) >= 200:
                del self._batches[min(self._batches, key=lambda k: self._batches[k]["used"])]
            b = self._batches[batch_id] = {
                "paste": paste, "base": str(PASTE_DIR / batch_id) if paste else None,
                "tops": {}, "paths": [], "bytes": 0, "lock": asyncio.Lock()}
            if paste:
                self._spawn(asyncio.to_thread(clear_old_pastes))
        b["used"] = now
        return b

    @staticmethod
    def _open_target(b, parts, size):
        """Where an arriving file goes (on a worker thread): (open part-file, its path, the
        folder it ends up in). Folders sent along are made fresh: "Photos", "Photos (1)"..."""
        if b["base"] is None:
            b["base"] = winput.downloads_folder()
        base = b["base"]
        os.makedirs(base, exist_ok=True)
        if shutil.disk_usage(base).free < size + KEEP_FREE:
            raise Refused(507, "The PC is nearly out of disk space.")
        folder = base
        if len(parts) > 1:
            top = b["tops"].get(parts[0].lower())
            if top is None:
                top = b["tops"][parts[0].lower()] = new_folder(base, parts[0])
                b["paths"].append(top)
            folder = os.path.join(top, *parts[1:-1])
            os.makedirs(folder, exist_ok=True)
        part = os.path.join(folder, f".{secrets.token_hex(6)}.pocketdesk-part")
        f = open(part, "xb")
        winput.set_hidden(part, True)         # out of sight until it has all arrived
        return f, part, folder

    async def upload(self, request):
        """One file from a phone or laptop (the request body is the file). Saved in the PC's
        Downloads folder, or for a Ctrl+V paste, a temp folder. After the last file of a
        batch, everything sent in it is put on the PC's clipboard, so Ctrl+V pastes it."""
        if not self.logged_in(request) or not self.same_origin(request):
            return web.json_response({"ok": False, "error": "Log in to Pocket Desk again."}, status=403)
        q = request.query
        parts = clean_path(q.get("name", ""))
        size = int(q["size"]) if re.fullmatch(r"[0-9]{1,15}", q.get("size", "")) else -1
        if (not BATCH_ID.fullmatch(q.get("batch", "")) or parts is None or size < 0
                or request.content_length not in (None, size)):
            return web.json_response({"ok": False, "error": "That file's name or size didn't make sense."},
                                     status=400)
        b = self._batch(q["batch"], q.get("paste") == "1")
        f = part = None
        done = False
        try:
            async with b["lock"]:
                f, part, folder = await asyncio.to_thread(self._open_target, b, parts, size)
            got, buf = 0, bytearray()
            async for chunk in request.content.iter_chunked(1 << 20):
                got += len(chunk)
                if got > size:
                    raise Refused(400, "More arrived than the file's size.")
                buf += chunk
                if len(buf) >= 4 << 20:
                    await asyncio.to_thread(f.write, buf)
                    del buf[:]
            if buf:
                await asyncio.to_thread(f.write, buf)
            await asyncio.to_thread(f.close)
            if got != size:
                raise Refused(400, "The file didn't arrive in full. Try again.")
            winput.set_hidden(part, False)
            dest = await asyncio.to_thread(place, part, folder, parts[-1])
            done = True
        except Refused as e:
            return web.json_response({"ok": False, "error": str(e)}, status=e.status)
        except ConnectionError:
            log.info("A file stopped arriving partway (the phone or laptop went away)")
            return web.Response(status=400)   # nobody left to read this
        except Exception as e:
            log.warning("Receiving a file failed: %s", type(e).__name__)   # (not its name)
            return web.json_response({"ok": False, "error": "The PC couldn't save that file."}, status=500)
        finally:
            if not done:
                if f:
                    f.close()
                if part:
                    try:
                        os.remove(part)
                    except OSError:
                        pass
        if len(parts) == 1:
            b["paths"].append(dest)
        b["bytes"] += size
        copied = False
        if q.get("last") == "1" and b["paths"]:
            picture = dest if q.get("picture") == "1" and len(b["paths"]) == 1 else None
            copied = await self.set_own_clipboard(winput.set_clipboard_files, list(b["paths"]),
                                                  picture) is not None
            log.info("Received %d item(s), %.1f MB, from a phone or laptop%s", len(b["paths"]),
                     b["bytes"] / 1e6, " for pasting" if b["paste"] else "")
        return web.json_response({"ok": True, "name": os.path.basename(dest), "copied": copied})

    async def show_sent_files(self, batch_id, box):
        """Show on PC: File Explorer opens at the files just sent, with them selected."""
        b = self._batches.get(batch_id) if isinstance(batch_id, str) else None
        paths = [p for p in b["paths"] if os.path.exists(p)] if b and not b["paste"] else []
        if not paths:
            box.put_note("Those files aren't there any more")
            return
        try:
            await asyncio.to_thread(winput.show_files, paths)
        except Exception as e:
            log.warning("Showing files failed: %s", type(e).__name__)
            box.put_note("Couldn't open File Explorer on the PC")

    def release_mods(self):
        winput.hold(self._held_mods, False)
        self._held_mods = []

    def handle_input(self, m, box=None):
        t = m.get("t")
        # Touch mode sends a position with every action; trackpad mode leaves it out
        # and acts wherever the pointer already is.
        if t in ("move", "click", "down", "up", "wheel") and "x" in m:
            x, y = self.screen.to_screen(m.get("x", 0), m.get("y", 0))
            winput.move(x, y)
        b = m.get("b", "left")
        # A mouse on a laptop can click with Shift, Ctrl or Alt held (select a range, add to
        # a selection); the keys are held for the click, or from a press until its release.
        mods = m.get("mods") if isinstance(m.get("mods"), list) else []
        mods = [k for k in winput.MODIFIERS if k in mods]
        if t == "moveby":
            self.screen.move_by(float(m.get("dx", 0)), float(m.get("dy", 0)))  # pixels
        elif t == "click":
            winput.hold(mods, True)
            winput.click(b, m.get("n", 1))
            winput.hold(mods, False)
        elif t == "down":
            new = [k for k in mods if k not in self._held_mods]
            winput.hold(new, True)
            self._held_mods += new
            winput.button(b, True)
        elif t == "up":
            winput.button(b, False)
            self.release_mods()
        elif t == "wheel":
            winput.wheel(int(m.get("dy", 0)), int(m.get("dx", 0)))
        elif t == "text":
            winput.type_text(str(m.get("s", ""))[:2000])
        elif t == "key":
            winput.combo([str(k).lower() for k in m.get("keys", [])][:5])
        elif t == "hello":
            # Screen numbers from the phone (helps when a phone browser zooms the page).
            keys = ("sw", "sh", "iw", "ih", "cw", "vw", "vh", "vs", "dpr", "k")
            info = {k: m[k] for k in keys if isinstance(m.get(k), (int, float))}
            log.debug("Phone screen: %s", info)
        elif t == "window":
            note = self.switch_window(-1 if m.get("dir") == -1 else 1)
            if box:
                box.put_note(note)
        elif t == "screen":
            note = self.next_screen(-1 if m.get("dir") == -1 else 1)
            if box:
                box.put_note(note)
        elif t == "view" and box:
            # How big this device shows the screen: zoomed in, or a laptop's big window,
            # gets a sharper picture (see Screen.widths).
            box.need = max(0, min(20_000, int(m.get("need", 0))))


@web.middleware
async def security_headers(request, handler):
    resp = await handler(request)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


STATIC_FILES = {
    "app.js": None,
    "style.css": None,
    "manifest.webmanifest": "application/manifest+json",
    "icon-180.png": None,
    "icon-192.png": None,
    "icon-512.png": None,
}


def static_file(name, content_type):
    async def handler(request):
        resp = web.FileResponse(STATIC_DIR / name, headers={"Cache-Control": "no-cache"})
        if content_type:
            resp.content_type = content_type
        return resp
    return handler


async def run(cfg, config_path, open_browser):
    winput.make_dpi_aware()
    winput.keep_awake(system=cfg["keep_awake"], display=False)
    desk = PocketDesk(cfg, config_path)

    app = web.Application(middlewares=[security_headers], client_max_size=16 * 1024)
    if cfg.get("dev_phone_view"):     # testing only: a browser on this PC sees the phone pages
        app["dev_phone_view"] = True
    app.router.add_get("/", desk.index)
    app.router.add_get("/api/state", desk.state)
    app.router.add_post("/setup", desk.setup)
    app.router.add_post("/login", desk.login)
    app.router.add_get("/logout", desk.logout)
    app.router.add_get("/ws", desk.websocket)
    app.router.add_get("/files/{id}/{name}", desk.download)
    app.router.add_get("/picture/{id}/{name}", desk.picture)
    app.router.add_post("/upload", desk.upload)
    for name, ctype in STATIC_FILES.items():
        app.router.add_get("/" + name, static_file(name, ctype))

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    async def listen(host):
        await web.TCPSite(runner, host, cfg["port"]).start()
        log.info("Listening on http://%s:%d", host, cfg["port"])

    tailscale_task = None             # kept here so the task isn't garbage-collected
    if cfg["bind"] == "tailscale":
        # This PC right away, so the setup page works even before Tailscale is connected;
        # the Tailscale address (what phones use) as soon as it is.
        await listen("127.0.0.1")

        async def listen_on_tailscale():
            await listen(await wait_for_tailscale_ip())

        tailscale_task = asyncio.create_task(listen_on_tailscale())
    else:
        for host in fixed_hosts(cfg["bind"]):
            await listen(host)

    if open_browser or not cfg.get("password"):
        webbrowser.open(f"http://127.0.0.1:{cfg['port']}/")
    await asyncio.Event().wait()


def main():
    ap = argparse.ArgumentParser(description="Pocket Desk")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--open", action="store_true", help="open the setup page on this PC")
    args = ap.parse_args()

    handlers = [logging.FileHandler(APP_DIR / "pocket-desk.log", encoding="utf-8")]
    if sys.stdout is not None:  # pythonw has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config(args.config)
    try:
        asyncio.run(run(cfg, args.config, args.open))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
