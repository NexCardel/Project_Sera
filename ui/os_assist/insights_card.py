"""
ui/os_assist/insights_card.py
-----------------------------
Sera Insights' card (blueprint Part G): the few OTHER clients on the same portal that need attention
now, each with its reasons. Informational only (rule 2): no button but ✕, it never fills, opens or
launches anything, and it holds no secret (names, forms, periods and reasons; no PAN, GSTIN or
password).

It docks directly under the autofill card it belongs to and follows it (DockCard.dock_below), slides
in after it and is dismissed with it. After an SCA fill, whose confirmation chip lives only a couple
of seconds, it docks to the browser window on its own with a short timer instead.

`show_under(card, client_id, service_id)` / `show_for_window(hwnd, service, client_id, service_id)`
are the only entry points; both read the ready list (core/insights/hook.take) and show nothing when
it is empty.
"""
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

from ui.os_assist.dock_card import DockCard, css_px

ALONE_TIMEOUT_MS = 20000           # docked on its own (after an SCA fill): gone after 20 s
_live: dict = {}                   # anchor id / hwnd -> InsightsCard (one per anchor)


class InsightsCard(DockCard):
    BADGE = "Sera Insights"
    ACCENT = "#C9A227"
    SLIDE_IN_MS, FADE_IN_MS = 420, 340

    def __init__(self, entries: list, portal_name: str = "", timeout_ms: Optional[int] = None, **kw):
        super().__init__(badge=self.BADGE, timeout_ms=timeout_ms, **kw)
        self.entries = list(entries)
        self.edit_btn.hide()                               # nothing to edit: informational only
        title = QLabel(f"Also needs attention{' on ' + portal_name if portal_name else ''}", self.card)
        title.setObjectName("ititle")
        title.setWordWrap(True)
        self.body.addWidget(title)
        self.rows = []
        for e in self.entries:
            row = QFrame(self.card)
            row.setObjectName("irow")
            lay = QVBoxLayout(row)
            lay.setContentsMargins(css_px(10), css_px(7), css_px(10), css_px(7))
            lay.setSpacing(css_px(2))
            name = QLabel(e.get("name") or "Client", row)
            name.setObjectName("iname")
            name.setWordWrap(True)
            lay.addWidget(name)
            for reason in (e.get("reasons") or [])[:2]:
                r = QLabel(reason, row)
                r.setObjectName("ireason")
                r.setWordWrap(True)
                lay.addWidget(r)
            row.setToolTip(" · ".join([e.get("form", ""), e.get("period", "")]).strip(" ·"))
            self.body.addWidget(row)
            self.rows.append(row)
        self.refit()

    def card_qss(self) -> str:
        px = css_px
        return super().card_qss() + f"""
            QLabel#ititle {{ font-size: {px(13)}px; font-weight: 700; color: #FFFFFF; background: transparent; }}
            QFrame#irow {{ background: rgba(201, 162, 39, 0.10); border: 1px solid rgba(201, 162, 39, 0.35);
                           border-radius: {px(8)}px; }}
            QFrame#irow QLabel {{ background: transparent; border: none; }}
            QLabel#iname {{ font-size: {px(13)}px; font-weight: 700; color: #FFFFFF; }}
            QLabel#ireason {{ font-size: {px(11.5)}px; color: #D9C98C; }}
        """

    def mousePressEvent(self, event):
        event.accept()                                     # informational: a click does nothing


def _portal_name(service) -> str:
    if isinstance(service, dict):
        return str(service.get("name") or "")
    return str(getattr(service, "name", "") or "")


def _replace(key, card: InsightsCard) -> None:
    old = _live.pop(key, None)
    if old is not None and not old.is_dismissed:
        old.dismiss("replaced")
    _live[key] = card
    card.dismissed.connect(lambda _r, k=key, c=card: _live.pop(k, None) if _live.get(k) is c else None)


def show_under(anchor: DockCard, client_id, service_id, entries: Optional[list] = None) -> Optional[InsightsCard]:
    """Qt thread. The Insights card under `anchor` (an SMTI / MECP / SCA card). None: nothing to show."""
    try:
        if entries is None:
            from core.insights import hook
            entries = hook.take(client_id, service_id)
        if not entries or anchor is None or anchor.is_dismissed:
            return None
        card = InsightsCard(entries, _portal_name(anchor.service))
        card.dock_below(anchor)
        _replace(id(anchor), card)
        card.present()
        return card
    except Exception as e:
        print(f"[insights] card not shown: {type(e).__name__}")
        return None


def show_for_window(hwnd: int, service, client_id, service_id, entries: Optional[list] = None) -> Optional[InsightsCard]:
    """Qt thread. The card on its own, top-right of the browser window, after an SCA fill."""
    try:
        if entries is None:
            from core.insights import hook
            entries = hook.take(client_id, service_id)
        if not entries or not hwnd:
            return None
        card = InsightsCard(entries, _portal_name(service), timeout_ms=ALONE_TIMEOUT_MS)
        card.DOCK_TOP = 64                                  # below where the SCA chip shows
        card.attach(hwnd, service)
        _replace(("hwnd", int(hwnd)), card)
        card.present()
        return card
    except Exception as e:
        print(f"[insights] card not shown: {type(e).__name__}")
        return None
