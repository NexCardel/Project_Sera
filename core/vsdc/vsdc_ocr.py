"""
core/vsdc/vsdc_ocr.py — DPI-Aware Screen Snapper & Windows Native OCR Pipeline
==============================================================================
Captures target portal window frames via Windows GDI and runs hardware-accelerated
OCR via Windows.Media.Ocr (winrt). Supports targeted regional cropping to minimize
CPU and memory usage down to ~10ms–25ms.
"""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import io
import queue
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from typing import Dict, List, Optional, Tuple, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

# winrt and PIL are loaded lazily on first capture/OCR check so starting the app
# without active OCR does not pull their native DLLs and projections into memory.
ocr = None
imaging = None
streams = None
WINRT_IMPORT_ERROR: Optional[str] = None
_winrt_loaded = False


def _ensure_winrt() -> bool:
    """Loads winrt OCR bindings once on demand. Returns True when available."""
    global ocr, imaging, streams, WINRT_IMPORT_ERROR, _winrt_loaded
    if _winrt_loaded:
        return ocr is not None
    _winrt_loaded = True
    try:
        import winrt.windows.media.ocr as _ocr
        import winrt.windows.graphics.imaging as _imaging
        import winrt.windows.storage.streams as _streams
        ocr, imaging, streams = _ocr, _imaging, _streams
        WINRT_IMPORT_ERROR = None
    except Exception as _winrt_exc:  # ImportError, or OSError from a blocked DLL
        ocr = imaging = streams = None
        WINRT_IMPORT_ERROR = f"{type(_winrt_exc).__name__}: {_winrt_exc}"
    return ocr is not None

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

# One OCR engine, its event loop and its thread live for the whole process. Creating them
# per call was the largest fixed cost of a scan (more than the OCR itself on office PCs),
# and a call could wait forever on a WinRT promise. A scan now gives up after this long.
_OCR_TIMEOUT_SEC = 8.0
_AVAILABILITY_RECHECK_SEC = 30.0
_OCR_MAX_PENDING = 4


def _create_ocr_engine():
    """The Windows OCR engine, or None when the profile has no OCR language
    or winrt could not be loaded."""
    if not _ensure_winrt():
        return None
    try:
        return ocr.OcrEngine.try_create_from_user_profile_languages()
    except Exception:
        return None


def _empty_scan() -> Dict[str, Any]:
    return {"text": "", "lines": [], "words": [], "latency_ms": 0.0}


class _OcrRunner:
    """A daemon thread owning one asyncio loop and one OcrEngine.

    WinRT promises need a thread with a running loop and COM affinity, so the engine is
    created (once) and used entirely on this thread. Callers submit a picture and wait at
    most `_OCR_TIMEOUT_SEC`; a stuck recognise_async therefore never freezes the capture
    tick. The thread is not killed on timeout - if it is wedged, at most
    `_OCR_MAX_PENDING` further scans queue behind it, then submissions fail fast.
    """

    def __init__(self, owner: "VSDCOcrEngine") -> None:
        self._owner = owner
        self._queue: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._pending = 0

    def _ensure_started(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="vsdc-ocr", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        engine = None
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    return
                img, fut = item
                try:
                    if engine is None:
                        engine = _create_ocr_engine()
                    result = loop.run_until_complete(self._owner._run_ocr_async(img, engine))
                    if not fut.cancelled():
                        fut.set_result(result)
                except BaseException as e:
                    engine = None
                    if not fut.cancelled():
                        fut.set_exception(e)
                finally:
                    with self._pending_lock:
                        self._pending = max(0, self._pending - 1)
        finally:
            try:
                loop.close()
            except Exception:
                pass
            with self._pending_lock:
                self._pending = 0

    def submit(self, img: Image.Image) -> Dict[str, Any]:
        with self._pending_lock:
            if self._pending >= _OCR_MAX_PENDING:
                return _empty_scan()
            self._pending += 1
        try:
            self._ensure_started()
            fut: Future = Future()
            self._queue.put((img, fut))
            return fut.result(timeout=_OCR_TIMEOUT_SEC)
        except FutureTimeoutError:
            print("[VSDC OCR] scan timed out - the capture tick continues without it")
            return _empty_scan()
        except Exception as e:
            print(f"[VSDC OCR Error] {e}")
            return _empty_scan()


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class VSDCOcrEngine:
    """
    Manages the Windows.Media.Ocr runtime and window capture pipeline.
    """

    def __init__(self):
        # Built once, eagerly: `scan_image` can be reached from the capture worker, the
        # verifier and the UI thread, and a lazy check there could build two runners (two
        # engines) under a race. The runner's own thread only starts on the first scan.
        self._runner: _OcrRunner = _OcrRunner(self)
        self._available: Optional[bool] = None
        self._available_checked_at: Optional[float] = None

    @property
    def is_available(self) -> bool:
        """Whether Windows OCR can run at all. Cached: building an engine is not free, and
        the old code built one for every single scan just to answer this."""
        now = time.monotonic()
        if (self._available is not None and self._available_checked_at is not None
                and now - self._available_checked_at < _AVAILABILITY_RECHECK_SEC):
            return self._available
        self._available = _create_ocr_engine() is not None
        self._available_checked_at = now
        return self._available

    def capture_window_image(self, hwnd: int) -> Optional[Image.Image]:
        """
        Captures the client area of a specific window HWND into a PIL Image.
        Optimized for high-speed Chromium rendering: uses direct screen BitBlt
        for foreground windows (< 2ms) with seamless GDI fallbacks.
        """
        if not hwnd or not user32.IsWindow(hwnd):
            return None
        from PIL import Image

        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top

        if w <= 0 or h <= 0:
            return None

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        buf = ctypes.create_string_buffer(w * h * 4)

        # 1. Fast Path: If window is foreground, Screen DC BitBlt directly captures
        # hardware-accelerated Chromium pixels in < 2ms without PrintWindow blanks.
        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd == hwnd or user32.IsChild(hwnd, fg_hwnd) or user32.IsChild(fg_hwnd, hwnd):
            try:
                pt = wintypes.POINT(0, 0)
                user32.ClientToScreen(hwnd, ctypes.byref(pt))
                screen_hdc = user32.GetDC(0)
                if screen_hdc:
                    memdc = gdi32.CreateCompatibleDC(screen_hdc)
                    hbmp = gdi32.CreateCompatibleBitmap(screen_hdc, w, h)
                    gdi32.SelectObject(memdc, hbmp)
                    gdi32.BitBlt(memdc, 0, 0, w, h, screen_hdc, pt.x, pt.y, 0x00CC0020)
                    gdi32.GetDIBits(screen_hdc, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
                    gdi32.DeleteObject(hbmp)
                    gdi32.DeleteDC(memdc)
                    user32.ReleaseDC(0, screen_hdc)
                    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
                    if img and img.getextrema() != ((0, 0), (0, 0), (0, 0)):
                        return img
            except Exception:
                pass

        # 2. Fallback: Window DC PrintWindow / BitBlt
        hdc = user32.GetDC(hwnd)
        if not hdc:
            return None

        memdc = gdi32.CreateCompatibleDC(hdc)
        hbmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
        gdi32.SelectObject(memdc, hbmp)

        success = user32.PrintWindow(hwnd, memdc, 2)
        if not success:
            gdi32.BitBlt(memdc, 0, 0, w, h, hdc, 0, 0, 0x00CC0020)

        gdi32.GetDIBits(hdc, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(hwnd, hdc)

        try:
            img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
            if img and img.getextrema() != ((0, 0), (0, 0), (0, 0)):
                return img
        except Exception:
            pass

        return None

    def capture_window_full(self, hwnd: int) -> Optional[Image.Image]:
        """
        Captures the WHOLE browser window - title bar, tabs, address bar and page - for
        evidence. Used by VSDC247 when it saves the frame it read: a screenshot of the
        confirmation plus the page that carried it is worth more than the page alone.

        A window in front is read straight off the screen (Chromium's real pixels); otherwise
        PrintWindow is tried. Returns None when neither gives a picture.
        """
        if not hwnd or not user32.IsWindow(hwnd):
            return None
        from PIL import Image

        from core.capture.windows import window_rect
        try:
            left, top, right, bottom = window_rect(hwnd)
        except Exception:
            return None
        w, h = right - left, bottom - top
        if w <= 0 or h <= 0:
            return None

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        buf = ctypes.create_string_buffer(w * h * 4)

        # 1. Screen pixels while the window is in front - exactly what the user sees.
        try:
            screen_hdc = user32.GetDC(0)
            if screen_hdc:
                memdc = gdi32.CreateCompatibleDC(screen_hdc)
                hbmp = gdi32.CreateCompatibleBitmap(screen_hdc, w, h)
                gdi32.SelectObject(memdc, hbmp)
                gdi32.BitBlt(memdc, 0, 0, w, h, screen_hdc, left, top, 0x00CC0020)
                gdi32.GetDIBits(screen_hdc, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
                gdi32.DeleteObject(hbmp)
                gdi32.DeleteDC(memdc)
                user32.ReleaseDC(0, screen_hdc)
                img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
                if img and img.getextrema() != ((0, 0), (0, 0), (0, 0)):
                    return img
        except Exception:
            pass

        # 2. PrintWindow fallback for a window that is covered or otherwise not on screen.
        hdc = user32.GetWindowDC(hwnd)
        if not hdc:
            return None
        try:
            memdc = gdi32.CreateCompatibleDC(hdc)
            hbmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
            gdi32.SelectObject(memdc, hbmp)
            if not user32.PrintWindow(hwnd, memdc, 2):
                gdi32.BitBlt(memdc, 0, 0, w, h, hdc, 0, 0, 0x00CC0020)
            gdi32.GetDIBits(hdc, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(memdc)
            img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
            if img and img.getextrema() != ((0, 0), (0, 0), (0, 0)):
                return img
        except Exception:
            pass
        finally:
            user32.ReleaseDC(hwnd, hdc)
        return None

    @staticmethod
    def crop_region(img: Image.Image, region_type: str) -> Image.Image:
        """
        Extracts a targeted region of interest from the browser window image.
        - 'header': Top portion including taxpayer profile pill and portal navigation
        - 'center_card': Center card area (form & period select)
        - 'receipt_card': Center receipt area (Ack receipt, ARN)
        - 'full': Untouched window image
        """
        w, h = img.size
        if region_type == "header":
            top_h = max(180, min(int(h * 0.28), 320))
            return img.crop((0, 0, w, min(top_h, h)))
        elif region_type == "top_right_profile":
            # Captures exactly the top right 35% of width and top 25% of height
            # This perfectly isolates the user profile pill on both ITR and GST portals
            # ensuring no stray names or noise are captured from other header elements.
            left = int(w * 0.65)
            bottom = min(250, int(h * 0.25))
            return img.crop((left, 0, w, bottom))
        elif region_type == "center_card":
            left = int(w * 0.02)
            right = int(w * 0.98)
            top = int(h * 0.10)
            bottom = int(h * 0.90)
            return img.crop((left, top, right, bottom))
        elif region_type == "receipt_card":
            left = int(w * 0.02)
            right = int(w * 0.98)
            top = int(h * 0.08)
            bottom = int(h * 0.92)
            return img.crop((left, top, right, bottom))
        elif region_type == "welcome_dashboard":
            # Captures header, center welcome greeting, preference, and right profile card
            return img.crop((0, 0, w, min(int(h * 0.65), h)))
        elif region_type == "form_details":
            # Captures header, breadcrumb, form banner, and 4-column metadata table precisely
            return img.crop((0, 0, w, min(int(h * 0.52), h)))
        return img

    async def _run_ocr_async(self, img: Image.Image, engine=None) -> Dict[str, Any]:
        """
        Executes asynchronous OCR via Windows.Media.Ocr on the caller's own loop.
        The engine is built once by _OcrRunner on the same thread (COM apartment affinity);
        `engine=None` means OCR is unavailable.
        """
        if engine is None:
            engine = _create_ocr_engine()
        if not engine or not _ensure_winrt():
            return {"text": "", "lines": [], "words": [], "latency_ms": 0.0}

        # Save PIL image to uncompressed BMP in memory (instant memcpy, 0.2ms vs 50ms PNG)
        buf = io.BytesIO()
        img.save(buf, format="BMP")
        raw_bytes = buf.getvalue()

        # Load into WinRT stream
        stream = streams.InMemoryRandomAccessStream()
        writer = streams.DataWriter(stream)
        writer.write_bytes(raw_bytes)
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)

        # Decode software bitmap
        decoder = await imaging.BitmapDecoder.create_async(stream)
        bmp = await decoder.get_software_bitmap_async()

        # Run OCR
        t0 = time.perf_counter()
        ocr_result = await engine.recognize_async(bmp)
        latency_ms = (time.perf_counter() - t0) * 1000.0

        full_text = ocr_result.text
        lines = [line.text for line in ocr_result.lines]
        words = []
        for line in ocr_result.lines:
            for w in line.words:
                rect = w.bounding_rect
                words.append({
                    "text": w.text,
                    "x": rect.x,
                    "y": rect.y,
                    "width": rect.width,
                    "height": rect.height,
                })

        return {
            "text": full_text,
            "lines": lines,
            "words": words,
            "latency_ms": latency_ms,
        }

    def scan_image(self, img: Image.Image, region_type: str = "full") -> Dict[str, Any]:
        """
        Synchronously crops and scans an image using the Windows.Media.Ocr pipeline.
        Thread-safe: scans run on one persistent worker thread/loop/engine, and a call
        gives up after `_OCR_TIMEOUT_SEC` instead of blocking the capture tick forever.
        """
        if not img or not self.is_available:
            return {"text": "", "lines": [], "words": [], "latency_ms": 0.0}

        cropped = self.crop_region(img, region_type)
        return self._runner.submit(cropped)
