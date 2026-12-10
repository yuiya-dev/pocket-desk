"""The PC's sound as it plays, for phones and laptops: Windows' loopback recording of the
speakers or headphones in use (WASAPI, through ctypes: no extra packages).

Sound comes out as 24 kHz stereo 16-bit PCM, in pieces of about 40 ms. Windows converts it
to that format itself. While nothing plays, nothing comes out.
"""

import array
import ctypes
import threading
import time
import uuid
from ctypes import wintypes

ole32 = ctypes.WinDLL("ole32")
ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = (ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p))
ole32.CoCreateInstance.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)

RATE = 24_000
CHANNELS = 2
FRAME_BYTES = 2 * CHANNELS            # 16-bit samples
CHUNK_BYTES = RATE * FRAME_BYTES // 25        # 40 ms
SILENT_LEVEL = 3                      # quieter than this (-80 dB) counts as silence

COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 0x17
E_RENDER, E_CONSOLE = 0, 0
SHAREMODE_SHARED = 0
STREAMFLAGS_LOOPBACK = 0x00020000
STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_PCM = 1
E_NOTFOUND = 0x80070490 - (1 << 32)   # no speakers or headphones at all


def _guid(s):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


CLSID_MMDeviceEnumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioClient = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]


class SoundError(Exception):
    """Why there's no sound to share (said to the phone or laptop)."""


def _check(hr, what):
    if hr < 0:
        if hr == E_NOTFOUND:
            raise SoundError("The PC has no speakers or headphones turned on")
        raise SoundError(f"Couldn't listen to the PC's sound ({what}: 0x{hr & 0xFFFFFFFF:08X})")


class _Com:
    """A COM object: call its methods by number (their place in the interface)."""

    def __init__(self, ptr):
        self.ptr = ptr

    def call(self, index, *args, argtypes=()):
        vtbl = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
        return fn(self.ptr, *args)

    def release(self):
        if self.ptr:
            self.call(2)
            self.ptr = None


def _new(clsid, iid):
    p = ctypes.c_void_p()
    _check(ole32.CoCreateInstance(clsid, None, CLSCTX_ALL, iid, ctypes.byref(p)), "start")
    return _Com(p)


def _default_device(enum):
    """(device, its id) for the speakers or headphones Windows plays through."""
    p = ctypes.c_void_p()
    _check(enum.call(4, E_RENDER, E_CONSOLE, ctypes.byref(p),
                     argtypes=(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))), "device")
    dev = _Com(p)
    s = ctypes.c_void_p()
    dev.call(5, ctypes.byref(s), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
    did = ctypes.wstring_at(s.value) if s.value else ""
    ole32.CoTaskMemFree(s)
    return dev, did


class Capture:
    """Records the PC's sound on its own thread while started, handing each piece of it to
    on_sound(bytes). on_error(text) says why it stopped (it keeps trying again)."""

    def __init__(self, on_sound, on_error):
        self.on_sound, self.on_error = on_sound, on_error
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return                        # already recording
            self._thread.join(2)              # (still finishing a stop)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sound", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def _run(self):
        ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        try:
            enum = _new(CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator)
        except SoundError as e:
            self.on_error(str(e))
            return
        said = None
        try:
            while not self._stop.is_set():
                try:
                    self._record(enum)        # returns when the speakers change
                    said = None
                except SoundError as e:
                    if str(e) != said:        # (once, not every retry)
                        said = str(e)
                        self.on_error(said)
                    self._stop.wait(3)
        finally:
            enum.release()

    def _record(self, enum):
        dev, device_id = _default_device(enum)
        client = capture = None
        try:
            p = ctypes.c_void_p()
            _check(dev.call(3, IID_IAudioClient, CLSCTX_ALL, None, ctypes.byref(p),
                            argtypes=(ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                      ctypes.POINTER(ctypes.c_void_p))), "open")
            client = _Com(p)
            fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, CHANNELS, RATE, RATE * FRAME_BYTES, FRAME_BYTES, 16, 0)
            flags = STREAMFLAGS_LOOPBACK | STREAMFLAGS_AUTOCONVERTPCM | STREAMFLAGS_SRC_DEFAULT_QUALITY
            _check(client.call(3, SHAREMODE_SHARED, flags, 2_000_000, 0, ctypes.byref(fmt), None,
                               argtypes=(ctypes.c_int, wintypes.DWORD, ctypes.c_longlong,
                                         ctypes.c_longlong, ctypes.c_void_p, ctypes.c_void_p)),
                   "format")
            p = ctypes.c_void_p()
            _check(client.call(14, IID_IAudioCaptureClient, ctypes.byref(p),
                               argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))), "capture")
            capture = _Com(p)
            _check(client.call(10), "start")
            self._pump(enum, capture, device_id)
            client.call(11)
        finally:
            for obj in (capture, client, dev):
                if obj:
                    obj.release()

    def _pump(self, enum, capture, device_id):
        """Hand on what plays until told to stop or the speakers change."""
        size, data = wintypes.UINT(), ctypes.c_void_p()
        frames, flags = wintypes.UINT(), wintypes.DWORD()
        buf = bytearray()
        checked = time.monotonic()
        while not self._stop.is_set():
            self._stop.wait(0.02)
            got = False
            while True:
                _check(capture.call(5, ctypes.byref(size), argtypes=(ctypes.POINTER(wintypes.UINT),)),
                       "read")
                if not size.value:
                    break
                _check(capture.call(3, ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags),
                                    None, None,
                                    argtypes=(ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
                                              ctypes.c_void_p)), "read")
                n = frames.value * FRAME_BYTES
                if flags.value & BUFFERFLAGS_SILENT or not data.value:
                    buf += bytes(n)
                else:
                    buf += ctypes.string_at(data.value, n)
                capture.call(4, frames.value, argtypes=(wintypes.UINT,))
                got = True
            # Pieces of about 40 ms; the rest when the sound pauses. Silence isn't sent.
            while len(buf) >= CHUNK_BYTES or (buf and not got):
                piece, buf = bytes(buf[:CHUNK_BYTES]), buf[CHUNK_BYTES:]
                samples = array.array("h", piece[:len(piece) // 2 * 2])
                if samples and (max(samples) > SILENT_LEVEL or min(samples) < -SILENT_LEVEL):
                    self.on_sound(piece)
            if time.monotonic() - checked > 2:    # speakers swapped for headphones, say
                checked = time.monotonic()
                dev, now_id = _default_device(enum)
                dev.release()
                if now_id != device_id:
                    return
