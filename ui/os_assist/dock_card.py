"""
ui/os_assist/dock_card.py
-------------------------
The docked, no-focus base window every OS Assist card is built on (blueprint §4.4).

- Frameless, translucent, a tool window (no taskbar entry) that never takes focus
  (Qt.WindowDoesNotAcceptFocus, WA_ShowWithoutActivating and WS_EX_NOACTIVATE), so a button click
  leaves the browser focused.
- `attach(browser_hwnd, service)` makes the browser window its owner (GWLP_HWNDPARENT): above that
  browser only, minimises with it.
- While presented, the card follows the browser's GetWindowRect and docks top-right of the page
  area (top 18 px, right 24 px, as the in-page card); a card with DOCK_CORNER "bottom-right" (SCK)
  docks DOCK_BOTTOM px above the page area's bottom instead. The page rect and the address-bar host come
  from the UIA worker (locate.page_rect / host_matches_service), never on the Qt thread. Hidden
  while the browser is minimised or the host stops matching the service (shown again when it
  matches; the timer keeps running); dismissed when it closes.
- Event-driven (core/os_assist/win_events.WindowWatch): the browser's move / resize / minimise /
  close events re-dock at once, every frame of a drag; a title change (tab switch, navigation) asks
  the worker for the host straight away, and its answer is applied the moment it is in. The tick
  (250 ms with events, 100 ms without) and the 500 ms probe stay as the safety net.
- Shared pieces: slide-in from the right, `TimerBar`, header with badge + ✎ + ✕, and `dismissed`,
  emitted after every secret the card holds has been dropped; `wire_sck_edit` points ✎ at the SCK
  widget (D3).

No card content here; smti_card / mecp_card / sca_card fill `self.body`.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from typing import Callable, Optional, Tuple

from PySide6.QtCore import (Qt, QTimer, QPoint, QPointF, QRectF, QAbstractAnimation,
                            QPropertyAnimation, QEasingCurve, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QGuiApplication
from PySide6.QtWidgets import QWidget, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QPushButton

from ui.utils.ui_scale import running_scale

Rect = Tuple[int, int, int, int]                 # (left, top, right, bottom), physical pixels

TICK_MS = 100                                    # no window events (hooks unavailable)
TICK_EVENTS_MS = 250                             # safety net when the window events are on
PROBE_EVERY_S = 0.5
TOP_PX, RIGHT_PX = 18, 24                        # the in-page card's `top: 18px; right: 24px`
SLIDE_MS, FADE_MS = 380, 320
CARD_MIN_PX, CARD_MAX_PX = 320, 420
RESUME_DISMISS_MS = 500                          # resuming with this little left dismisses (as the extension)
BAR_MIN_MS, BAR_MAX_MS = 16, 250                 # timer-bar repaint check: one device pixel, in these bounds
SPI_GETCLIENTAREAANIMATION = 0x1042

ANIMATIONS: Optional[bool] = None                # None: follow Windows; tests may force True / False


def animations_enabled() -> bool:
    """Windows' "Show animations in Windows" (off under "Adjust for best performance", the usual
    setting on weak PCs). Off: the cards appear and go at once, no slide or fade."""
    if ANIMATIONS is not None:
        return ANIMATIONS
    if sys.platform != "win32":
        return True
    try:
        on = wintypes.BOOL(True)
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0):
            return bool(on.value)
    except Exception:
        pass
    return True

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080


def css_px(v: float) -> int:
    """A CSS pixel of the in-page card in Qt logical pixels. Qt already applies the monitor DPI;
    the app's own UI scale (QT_SCALE_FACTOR, ui_scale) is undone so the card matches the browser."""
    return max(1, round(v / (running_scale() or 1.0)))


WARM_TEXT = "⚡✎✕✓✗✔⚠●•×📋👉👤🔑"                     # the cards' glyphs that Segoe UI lacks (fallback fonts)


def warm_up() -> None:
    """Resolve the cards' fallback glyphs (⚡ etc.) now, at idle, so the first card of a session
    lays out in ~5 ms instead of ~300 ms (Qt searches the system fonts once per glyph script;
    the answer is cached for the process). Call on the Qt thread; shows nothing."""
    try:
        from PySide6.QtGui import QFontMetrics
        for family, weight in (("Segoe UI", QFont.Normal), ("Segoe UI", QFont.Bold), ("Segoe UI Symbol", QFont.Normal)):
            f = QFont(family)
            f.setWeight(weight)
            QFontMetrics(f).horizontalAdvance(WARM_TEXT)
    except Exception:
        pass


def slide_curve() -> QEasingCurve:
    """cubic-bezier(0.16, 1, 0.3, 1), the extension's slide-in."""
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(0.16, 1.0), QPointF(0.3, 1.0), QPointF(1.0, 1.0))
    return curve


def to_logical(x: int, y: int) -> QPoint:
    """A physical screen point (Win32 / UIA) in Qt logical coordinates, per monitor."""
    for screen in QGuiApplication.screens():
        g = screen.geometry()
        dpr = screen.devicePixelRatio() or 1.0
        # inclusive: a page's right / bottom edge is the screen's own edge (1920 on a 1920 screen)
        if g.x() <= x <= g.x() + g.width() * dpr and g.y() <= y <= g.y() + g.height() * dpr:
            return QPoint(round(g.x() + (x - g.x()) / dpr), round(g.y() + (y - g.y()) / dpr))
    screen = QGuiApplication.primaryScreen()
    dpr = (screen.devicePixelRatio() if screen else 1.0) or 1.0
    return QPoint(round(x / dpr), round(y / dpr))


PAGE_SLACK_PX = 16                               # a maximised window overhangs the screen by its frame


def page_fits_window(page: Rect, wr: Rect, slack: int = PAGE_SLACK_PX) -> bool:
    """The probed page rect lies inside the browser window (as locate.rect_inside; not imported
    here to keep the UIA stack out of the Qt module). Chrome's UIA bounds can be stale."""
    return (page[2] > page[0] and page[3] > page[1]
            and page[0] >= wr[0] - slack and page[1] >= wr[1] - slack
            and page[2] <= wr[2] + slack and page[3] <= wr[3] + slack)


class Win32:
    """The few window calls the card makes on the Qt thread (no UIA). Tests pass a fake."""

    def __init__(self) -> None:
        self._u = None
        if sys.platform == "win32":
            u = ctypes.windll.user32
            ptr = getattr(u, "SetWindowLongPtrW", None) is not None
            self._get = u.GetWindowLongPtrW if ptr else u.GetWindowLongW
            self._set = u.SetWindowLongPtrW if ptr else u.SetWindowLongW
            self._get.restype = ctypes.c_ssize_t
            self._get.argtypes = [wintypes.HWND, ctypes.c_int]
            self._set.restype = ctypes.c_ssize_t
            self._set.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            self._u = u

    def is_window(self, hwnd: int) -> bool:
        return bool(self._u and hwnd and self._u.IsWindow(wintypes.HWND(hwnd)))

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self._u and hwnd and self._u.IsIconic(wintypes.HWND(hwnd)))

    def window_rect(self, hwnd: int) -> Optional[Rect]:
        if not (self._u and hwnd):
            return None
        r = wintypes.RECT()
        if not self._u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
            return None
        return (r.left, r.top, r.right, r.bottom)

    def add_ex_style(self, hwnd: int, bits: int) -> None:
        if self._u and hwnd:
            self._set(hwnd, GWL_EXSTYLE, int(self._get(hwnd, GWL_EXSTYLE)) | bits)

    def set_owner(self, hwnd: int, owner: int) -> None:
        if self._u and hwnd:
            self._set(hwnd, GWLP_HWNDPARENT, int(owner or 0))


def _probe(hwnd: int, service) -> Tuple[bool, Optional[Rect]]:
    from core.os_assist import locate
    return locate.host_matches_service(hwnd, service), locate.page_rect(hwnd)


class WorkerLocator:
    """Asks the UIA worker for (host matches the service, page rect). Returns a Future."""

    def probe(self, hwnd: int, service):
        from core.os_assist import worker
        return worker.submit(_probe, hwnd, service)


_sck_edit_handler: Optional[Callable[[dict], None]] = None


def set_sck_edit_handler(handler: Optional[Callable[[dict], None]]) -> None:
    """The app registers main.py `_handle_sck_edit_requested` here, the same handler the
    extension's ✎ message reaches (D3); the OS cards call it in-process, no socket."""
    global _sck_edit_handler
    _sck_edit_handler = handler


def wire_sck_edit(card: "DockCard", client_id, service_id, portal: str = "",
                  handler: Optional[Callable[[dict], None]] = None) -> None:
    """✎ on an OS card opens the SCK widget for this client and service, as the in-page ✎ does.
    Shared by the SMTI, MECP and SCA cards."""
    msg = {"client_id": client_id, "service_id": service_id, "portal": portal or ""}

    def _open():
        fn = handler or _sck_edit_handler
        if fn is not None:
            fn(dict(msg, hwnd=int(getattr(card, "browser_hwnd", 0) or 0)))

    card.edit_requested.connect(_open)


class TimerBar(QWidget):
    """The countdown bar: shrinks from the left (scaleX) over the card's life. Pauses on hover
    (the card calls pause/resume), resets on click, emits `expired` when it runs out."""

    expired = Signal()

    TRACK = QColor(255, 255, 255, 20)            # rgba(255, 255, 255, 0.08)
    BAR = QColor("#2E9B5F")

    def __init__(self, duration_ms: int, parent=None, clock: Callable[[], float] = time.monotonic,
                 height_px: float = 3.5):
        super().__init__(parent)
        self.duration_ms = int(duration_ms)
        self._clock = clock
        self._remaining = float(self.duration_ms)
        self._started_at: Optional[float] = None     # set while running
        self._paused = False
        self._done = False
        self.setFixedHeight(max(2, css_px(height_px)))
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self._expire)
        # Repaints only when the bar has lost a whole device pixel (4-13 a second for a 30-90 s
        # card), not every animation frame: each repaint also repaints the card under the bar.
        self._paint = QTimer(self)
        self._paint.timeout.connect(self._repaint_if_moved)
        self._drawn_px = -1

    # -- state ---------------------------------------------------------------------------------
    def remaining_ms(self) -> float:
        if self._started_at is None:
            return max(0.0, self._remaining)
        return max(0.0, self._remaining - (self._clock() - self._started_at) * 1000.0)

    def fraction(self) -> float:
        return self.remaining_ms() / self.duration_ms if self.duration_ms > 0 else 0.0

    @property
    def running(self) -> bool:
        return self._started_at is not None

    @property
    def paused(self) -> bool:
        return self._paused

    # -- control -------------------------------------------------------------------------------
    def start(self) -> None:
        if self._done:
            return
        self._paused = False
        self._started_at = self._clock()
        ms = max(0, round(self._remaining))
        self._expiry.start(ms)
        self._paint.start(self._pixel_ms())
        self.update()

    def _bar_px(self) -> int:
        return round(self.width() * (self.devicePixelRatioF() or 1.0) * self.fraction())

    def _pixel_ms(self) -> int:
        """How long the bar takes to lose one device pixel, within 16-250 ms."""
        px = self.width() * (self.devicePixelRatioF() or 1.0)
        if px < 1 or self.duration_ms <= 0:
            return 50
        return int(min(max(self.duration_ms / px, BAR_MIN_MS), BAR_MAX_MS))

    def _repaint_if_moved(self) -> None:
        if self._bar_px() != self._drawn_px:
            self.update()

    def pause(self) -> None:
        if self._paused or not self.running or self._done:
            return
        self._remaining = self.remaining_ms()
        self._started_at = None
        self._paused = True
        self._expiry.stop()
        self._paint.stop()
        self.update()

    def resume(self) -> None:
        if not self._paused or self._done:
            return
        if self._remaining <= RESUME_DISMISS_MS:
            self._expire()
            return
        self.start()

    def reset(self) -> None:
        if self._done:
            return
        self._remaining = float(self.duration_ms)
        self.start()

    def stop(self) -> None:
        self._done = True
        self._started_at = None
        self._expiry.stop()
        self._paint.stop()

    def _expire(self) -> None:
        if self._done:
            return
        self._remaining = 0.0
        self.stop()
        self.update()
        self.expired.emit()

    # -- Qt ------------------------------------------------------------------------------------
    def mousePressEvent(self, event):
        self.reset()
        event.accept()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        self._drawn_px = self._bar_px()
        r = QRectF(self.rect())
        radius = min(2.0, r.height() / 2)
        p.setBrush(self.TRACK)
        p.drawRoundedRect(r, radius, radius)
        w = r.width() * self.fraction()
        if w > 0:
            p.setBrush(self.BAR)
            p.drawRect(QRectF(r.left(), r.top(), w, r.height()))
        p.end()


class DockCard(QWidget):
    """Base for the OS Assist cards. Subclasses add their content to `self.body`, keep any secret
    with hold_secret(), call `self.timer.reset()` on their button clicks, and end with dismiss()."""

    dismissed = Signal(str)           # reason: "close" | "timeout" | "browser_closed" | the caller's
    edit_requested = Signal()         # ✎ -> the SCK widget for this client and service (D3)
    _window_event = Signal()          # from the WinEvent hub thread (queued): re-dock now

    BADGE = "⚡ Sera Assist"
    ACCENT = "#2E9B5F"
    # Geometry of the extension's card, in CSS px; the MECP and SCA cards override what differs.
    DOCK_TOP, DOCK_RIGHT = TOP_PX, RIGHT_PX      # `top` / `right` of the in-page card
    DOCK_CORNER = "top-right"                    # or "bottom-right" (SCK: top-right is SCA's corner)
    DOCK_BOTTOM = 24                             # `bottom` when DOCK_CORNER is "bottom-right"
    PADDING = (16, 18)                           # vertical, horizontal
    HEADER_GAP = 8                               # .header margin-bottom
    TIMER_GAP, TIMER_HEIGHT = 12, 3.5            # .timer-container margin-top, height
    BADGE_SPACING = 0.7                          # .badge letter-spacing
    CLOSE_TEXT = "✕"
    SLIDE_IN_MS, FADE_IN_MS = SLIDE_MS, FADE_MS  # 0 = shown at once (MECP has no slide-in)
    TIMER_INTERACTIVE = True                     # pause on hover, reset on click (the SCA card's doesn't)
    ACCEPTS_FOCUS = False                        # True: a card with a text box (SCK) takes focus on click

    def __init__(self, badge: Optional[str] = None, timeout_ms: Optional[int] = None,
                 locator=None, win: Optional[Win32] = None,
                 clock: Callable[[], float] = time.monotonic, parent=None, events=None):
        super().__init__(parent)
        flags = Qt.Tool | Qt.FramelessWindowHint
        if not self.ACCEPTS_FOCUS:
            flags |= Qt.WindowDoesNotAcceptFocus
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)

        self._locator = locator if locator is not None else WorkerLocator()
        self._win = win if win is not None else Win32()
        self._clock = clock
        self._secrets: dict = {}
        self._dismissed = False
        self._presented = False
        self._slid_in = False
        self.browser_hwnd = 0
        self.service = None
        self._host_ok = True          # the launcher found the window on this host; the first probe confirms
        self._page_inset: Optional[Rect] = None   # page rect relative to the window rect
        self._probe_job = None
        self._last_probe = float("-inf")
        self.hidden_reason = ""       # "" | "minimised" | "host"
        self._events = events         # the WinEvent hub (None: win_events.default())
        self._watch = None            # win_events.WindowWatch while presented
        self._event_pending = False   # a queued _window_event not run yet (coalesces a drag's events)
        self._probe_now = False       # a title changed: probe at the next follow, whatever the gap
        self._anchor: Optional["DockCard"] = None   # dock_below(): follow that card, not the page corner
        self._anchor_gap = 10

        self._build(badge or self.BADGE, timeout_ms)

        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self._follow)
        self._window_event.connect(self._on_window_event, Qt.QueuedConnection)

        self._slide = QPropertyAnimation(self.card, b"pos", self)
        self._slide.setDuration(self.SLIDE_IN_MS or SLIDE_MS)
        self._slide.setEasingCurve(slide_curve())
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(self.FADE_IN_MS or FADE_MS)
        self._fade.setEasingCurve(QEasingCurve.InOutQuad)
        self._slide_out_done = False

    # -- look ----------------------------------------------------------------------------------
    def _build(self, badge: str, timeout_ms: Optional[int]) -> None:
        self.card = QFrame(self)
        self.card.setObjectName("card")
        self.card.setStyleSheet(self.card_qss())
        lay = QVBoxLayout(self.card)
        pv, ph = css_px(self.PADDING[0]), css_px(self.PADDING[1])
        lay.setContentsMargins(ph, pv, ph, pv)
        lay.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(css_px(2))
        self.badge = QLabel(badge.upper(), self.card)          # QSS has no text-transform / letter-spacing
        self.badge.setObjectName("badge")
        f = self.badge.font()
        f.setLetterSpacing(QFont.AbsoluteSpacing, self.BADGE_SPACING)
        self.badge.setFont(f)
        self.edit_btn = self._head_button("✎", "Enter a new password")
        self.close_btn = self._head_button(self.CLOSE_TEXT, "Dismiss")
        self.edit_btn.clicked.connect(self.edit_requested.emit)
        self.close_btn.clicked.connect(lambda: self.dismiss("close"))
        header.addWidget(self.badge)
        header.addStretch(1)
        header.addWidget(self.edit_btn)
        header.addWidget(self.close_btn)
        lay.addLayout(header)
        lay.addSpacing(css_px(self.HEADER_GAP))

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(css_px(9))
        lay.addLayout(self.body)

        self.timer: Optional[TimerBar] = None
        if timeout_ms:
            lay.addSpacing(css_px(self.TIMER_GAP))
            self.timer = TimerBar(timeout_ms, self.card, clock=self._clock, height_px=self.TIMER_HEIGHT)
            self.timer.BAR = QColor(self.ACCENT)
            self.timer.setAttribute(Qt.WA_TransparentForMouseEvents, not self.TIMER_INTERACTIVE)
            self.timer.expired.connect(lambda: self.dismiss("timeout"))
            lay.addWidget(self.timer)

    def _head_button(self, text: str, tip: str) -> QPushButton:
        b = QPushButton(text, self.card)
        b.setObjectName("head")
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.NoFocus)
        b.setCursor(Qt.PointingHandCursor)
        return b

    def card_qss(self) -> str:
        """The extension's `.card`, `.badge`, `.close-btn`/`.edit-btn` CSS. Cards may override."""
        px = css_px
        return f"""
            QWidget {{ font-family: 'Segoe UI'; }}
            QFrame#card {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #121815, stop:1 #0B120E);
                border: {max(1, px(1.5))}px solid {self.ACCENT};
                border-radius: {px(14)}px;
                color: #FFFFFF;
                font-family: 'Segoe UI';
            }}
            QLabel#badge {{
                font-size: {px(11)}px; font-weight: 700;
                color: #4CF9B7; background: rgba(46, 155, 95, 0.22);
                border: 1px solid rgba(76, 249, 183, 0.35);
                padding: {px(3.5)}px {px(9)}px; border-radius: {px(6)}px;
            }}
            QPushButton#head {{
                font-family: 'Segoe UI Symbol';          /* ✎ ✕: the browser's fallback font for them */
                background: transparent; border: none; color: #7E9388;
                font-size: {px(16)}px; padding: {px(2)}px {px(6)}px; border-radius: {px(4)}px;
            }}
            QPushButton#head:hover {{ color: #FFFFFF; background: rgba(255, 255, 255, 0.1); }}
        """

    def refit(self) -> None:
        """Size the window to the card (320-420 CSS px wide). Call after adding content."""
        self.card.adjustSize()
        hint = self.card.sizeHint()
        if self.card.minimumWidth() == self.card.maximumWidth():          # a card with a fixed width
            w = self.card.minimumWidth()
        else:
            w = min(max(self._max_content_width(), css_px(CARD_MIN_PX)), css_px(CARD_MAX_PX))
        lay = self.card.layout()
        h = lay.totalHeightForWidth(w) if lay.hasHeightForWidth() else -1
        self.card.resize(w, h if h > 0 else hint.height())    # the hint's height is for its own (narrower) width
        self.resize(self.card.size())
        if self._slide.state() != QAbstractAnimation.Running:
            self.card.move(0 if self._slid_in else self._off_x(), 0)

    def _max_content_width(self) -> int:
        """The CSS shrink-to-fit width: the card's width with no text wrapped (a wrapping QLabel's
        own hint is a guess, much narrower)."""
        wrapped = [l for l in self.card.findChildren(QLabel) if l.wordWrap() and l.isVisibleTo(self.card)]

        def _invalidate(layout) -> None:             # every nested layout caches its hint
            layout.invalidate()
            for i in range(layout.count()):
                sub = layout.itemAt(i).layout()
                if sub is not None:
                    _invalidate(sub)

        def _set(on: bool) -> None:
            for label in wrapped:
                label.setWordWrap(on)
            for w in [self.card, *self.card.findChildren(QWidget)]:
                w.updateGeometry()                   # drops the size its parent's layout item cached
                if w.layout() is not None:
                    _invalidate(w.layout())

        _set(False)
        width = self.card.sizeHint().width()
        _set(True)
        return width

    def _off_x(self) -> int:
        return round(self.card.width() * 1.2)       # translateX(120%)

    # -- secrets -------------------------------------------------------------------------------
    def hold_secret(self, key: str, value) -> None:
        """Memory only, for the card's life (rule 4)."""
        if not self._dismissed:
            self._secrets[key] = value

    def secret(self, key: str):
        return self._secrets.get(key)

    def has_secrets(self) -> bool:
        return bool(self._secrets)

    def clear_secrets(self) -> None:
        for key in list(self._secrets):
            self._secrets[key] = None
        self._secrets.clear()

    # -- docking -------------------------------------------------------------------------------
    def attach(self, browser_hwnd: int, service) -> None:
        """Dock to that browser window for that service (a dict or object with login_page_link)."""
        self.browser_hwnd = int(browser_hwnd or 0)
        self.service = service
        self._apply_native()

    def dock_below(self, anchor: "DockCard", gap_css: int = 10) -> None:
        """Dock directly under `anchor` (another card) instead of a page corner: same browser window,
        right edges aligned, `gap_css` CSS px below it. Hidden while the anchor is hidden; dismissed
        with it. Used by the Insights card under the autofill card it belongs to."""
        self._anchor = anchor
        self._anchor_gap = gap_css
        self.attach(anchor.browser_hwnd, anchor.service)
        anchor.dismissed.connect(lambda _reason: self.dismiss("anchor"))

    def _follow_anchor(self) -> None:
        a = self._anchor
        if a.is_dismissed:
            self.dismiss("anchor")
            return
        if a.hidden_reason or not a.isVisible():
            self._set_hidden(a.hidden_reason or "anchor")
            return
        pos = QPoint(a.x() + a.width() - self.width(), a.y() + a.height() + css_px(self._anchor_gap))
        wr = self._win.window_rect(self.browser_hwnd) if self.browser_hwnd else None
        if wr is not None:
            pos = self._clamp(pos, wr)
        if pos != self.pos():
            self.move(pos)
        self._set_hidden("")

    def _native_hwnd(self) -> int:
        if QGuiApplication.platformName() != "windows":
            return 0
        return int(self.winId())                     # creates the native window if needed

    def _apply_native(self) -> None:
        hwnd = self._native_hwnd()
        if not hwnd:
            return
        self._win.add_ex_style(hwnd, WS_EX_TOOLWINDOW if self.ACCEPTS_FOCUS
                               else WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        if self.browser_hwnd:
            self._win.set_owner(hwnd, self.browser_hwnd)

    def present(self) -> None:
        """Start following the browser and slide in. attach() first."""
        if self._dismissed or self._presented:
            return
        self._presented = True
        self.refit()
        if self.timer is not None:
            self.timer.start()
        self._start_watch()
        self._tick.start()
        self._follow()

    # -- window events (hub thread -> Qt thread) ------------------------------------------------
    def _start_watch(self) -> None:
        if not self.browser_hwnd:
            return
        try:
            from core.os_assist import win_events
            self._watch = win_events.WindowWatch(self.browser_hwnd, on_move=self._hub_move,
                                                 on_title=self._hub_title, on_focus=self._focus_handler(),
                                                 hub=self._events)
        except Exception:
            self._watch = None
        if self._watch is not None and self._watch.active:
            self._tick.setInterval(TICK_EVENTS_MS)
        else:
            self._watch = None

    @property
    def events_active(self) -> bool:
        return self._watch is not None

    def _focus_handler(self) -> Optional[Callable[[], None]]:
        """A subclass returns a hub-thread callable to hear focus moves inside the browser."""
        return None

    def _hub_move(self) -> None:
        if not self._event_pending:
            self._event_pending = True
            self._window_event.emit()

    def _hub_title(self) -> None:
        self._probe_now = True
        self._hub_move()

    def _on_window_event(self) -> None:
        self._event_pending = False
        if self._presented and not self._dismissed:
            self._follow()

    def _stop_watch(self) -> None:
        watch, self._watch = self._watch, None
        if watch is not None:
            try:
                watch.close()
            except Exception:
                pass

    def _follow(self) -> None:
        if self._dismissed:
            return
        if self._anchor is not None:
            self._follow_anchor()
            return
        h = self.browser_hwnd
        if not self._win.is_window(h):
            self.dismiss("browser_closed")
            return
        if self._win.is_iconic(h):
            self._set_hidden("minimised")
            return
        wr = self._win.window_rect(h)
        self._ask_probe()
        self._collect_probe(wr)
        if not self._host_ok:
            self._set_hidden("host")
            return
        if wr is not None:
            self._dock_to(wr)
        self._set_hidden("")

    def _ask_probe(self) -> None:
        now = self._clock()
        if self._probe_job is not None:
            return                                   # a title change during it: asked again after
        if not self._probe_now and now - self._last_probe < PROBE_EVERY_S:
            return
        self._probe_now = False
        self._last_probe = now
        try:
            self._probe_job = self._locator.probe(self.browser_hwnd, self.service)
        except Exception:
            self._probe_job = None
            self._host_ok = False
            return
        job = self._probe_job
        if self.events_active and hasattr(job, "add_done_callback"):
            job.add_done_callback(lambda _f: self._hub_move())     # apply the answer the moment it is in

    def _collect_probe(self, wr: Optional[Rect]) -> None:
        job = self._probe_job
        if job is None:
            return
        if hasattr(job, "done"):
            if not job.done():
                return
            try:
                host_ok, page = job.result()
            except Exception:
                host_ok, page = False, None
        else:
            host_ok, page = job
        self._probe_job = None
        self._host_ok = bool(host_ok)
        if page is not None and wr is not None:
            if page_fits_window(page, wr):
                self._page_inset = (page[0] - wr[0], page[1] - wr[1], page[2] - wr[2], page[3] - wr[3])
            else:
                self._page_inset = None              # stale UIA bounds: dock on the window itself

    def _dock_to(self, wr: Rect) -> None:
        """DOCK_CORNER of the page area: the page rect's last known place inside the window,
        moved with the window, so a drag is followed every tick, not every probe."""
        if self._page_inset is not None:
            top, right = wr[1] + self._page_inset[1], wr[2] + self._page_inset[2]
            bottom = wr[3] + self._page_inset[3]
        else:
            top, right, bottom = wr[1], wr[2], wr[3]
        if self.DOCK_CORNER == "bottom-right":
            br = to_logical(right, bottom)
            pos = QPoint(br.x() - css_px(self.DOCK_RIGHT) - self.width(),
                         br.y() - css_px(self.DOCK_BOTTOM) - self.height())
        else:
            tr = to_logical(right, top)
            pos = QPoint(tr.x() - css_px(self.DOCK_RIGHT) - self.width(), tr.y() + css_px(self.DOCK_TOP))
        pos = self._clamp(pos, wr)
        if pos != self.pos():
            self.move(pos)

    def _clamp(self, pos: QPoint, wr: Rect) -> QPoint:
        """Keep the card inside the browser window and inside that screen's work area, whatever
        the page rect said (a bad one once put the cards off the left edge, 2026-11-15)."""
        tl, br = to_logical(wr[0], wr[1]), to_logical(wr[2], wr[3])
        left, top, right, bottom = tl.x(), tl.y(), br.x(), br.y()
        g = self._work_area(QPoint((left + right) // 2, (top + bottom) // 2))
        if g is not None:
            left, top = max(left, g.left()), max(top, g.top())
            right, bottom = min(right, g.x() + g.width()), min(bottom, g.y() + g.height())

        def _fit(v: int, lo: int, hi: int) -> int:
            return lo if hi < lo else max(lo, min(hi, v))   # too big to fit: keep its left / top edge

        return QPoint(_fit(pos.x(), left, right - self.width()), _fit(pos.y(), top, bottom - self.height()))

    @staticmethod
    def _work_area(center: QPoint):
        """The work area (logical) of the screen under the window's centre; tests stub it."""
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _set_hidden(self, reason: str) -> None:
        self.hidden_reason = reason
        if reason:
            if self.isVisible():
                self.hide()
            return
        if not self.isVisible():
            self.show()
            self._apply_native()
            if not self._slid_in:
                self._slide_in()

    # -- in and out ----------------------------------------------------------------------------
    def _slide_in(self) -> None:
        self._slid_in = True
        if not self.SLIDE_IN_MS or not animations_enabled():
            self.card.move(0, 0)
            self.setWindowOpacity(1.0)
            return
        self._slide.stop()
        self._slide.setStartValue(QPoint(self._off_x(), 0))
        self._slide.setEndValue(QPoint(0, 0))
        self._slide.start()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def dismiss(self, reason: str = "close") -> None:
        """Drop every secret at once, emit `dismissed`, slide out and hide. Safe to call twice."""
        if self._dismissed:
            return
        self._dismissed = True
        self.clear_secrets()
        self._stop_watch()
        self._tick.stop()
        if self.timer is not None:
            self.timer.stop()
        self._probe_job = None
        self.dismissed.emit(reason)
        if not self.isVisible():
            return
        if not self.SLIDE_IN_MS or not animations_enabled():
            self._after_slide_out()
            return
        self._slide.stop()
        self._slide.setStartValue(self.card.pos())
        self._slide.setEndValue(QPoint(self._off_x(), 0))
        self._slide.finished.connect(self._after_slide_out)
        self._slide.start()
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _after_slide_out(self) -> None:
        if self._slide_out_done:
            return
        self._slide_out_done = True
        self.hide()

    @property
    def is_dismissed(self) -> bool:
        return self._dismissed

    # -- Qt ------------------------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self._apply_native()

    def enterEvent(self, event):
        if self.timer is not None and self.TIMER_INTERACTIVE:
            self.timer.pause()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.timer is not None and self.TIMER_INTERACTIVE:
            self.timer.resume()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.timer is not None and self.TIMER_INTERACTIVE:
            self.timer.reset()
        event.accept()
