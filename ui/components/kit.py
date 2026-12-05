"""
ui/components/kit.py — the shared UI kit of the fleet redesign
================================================================
The one document a screen package reads. Plain Qt widgets drawn from ui/utils/tokens.py only (no
colour, radius or size literal here). A screen imports from here and from tokens, composes, and
never restyles (no setStyleSheet with a literal), subclasses a kit widget to change its look, or
adds a widget class of its own: if the kit lacks something, add it here first with a gallery state
and a test. The API is frozen after K-R except for additive changes (a new variant or an optional
argument). Look at tools/ui_gallery.py output (docs/mockups/built/kit/*.png, 100 % and 125 %) before
guessing how a component looks; tests/test_ui_kit*.py show how each one is driven.

Conventions every component follows:
  - Tone / variant names are fixed strings; an unknown one raises ValueError.
  - set_disabled_reason(reason): disabled at 40 % with the reason as tooltip, None restores both.
    Use it instead of a bare setEnabled(False) so the user sees why.
  - Icon-only controls need a tooltip (required argument); long text elides and the full text is
    the tooltip; COMPACT is set with set_compact(on) or apply_width_mode(mode) ("wide" / "compact").
  - Keyboard: Tab / Shift+Tab visit each control once, in layout order; disabled ones are skipped.
    Space activates buttons, chips, tiles, switches and checkboxes; Enter also activates Chip, Tile
    and Switch (a Chip with a menu opens it); Segmented and Stepper take Left / Right / Up / Down
    (Stepper also Home / End) on one focus stop; Esc closes DialogFrame and Scrim. Focus is the mint
    edge. Hover and pressed states are drawn by the widget, never by a timer.
  - Checkable widgets report through toggled(bool) and clicked(); value widgets through
    currentChanged(int) / valueChanged(int), emitted only on a real change.

Leaves (K-1):

LabelledAction(text, parent=None, *, variant="secondary", icon=None, sm=False, tooltip="")
    Icon + text button. variant: primary (one per screen), soft, secondary, ghost, danger, info (blue), warn (amber)
    (destructive only). icon: an "mdi.*" name or a QIcon.
    set_disabled_reason(reason)  disable with the reason as tooltip; None re-enables and puts the
                                 old tooltip back. set_icon_only(on)  hides the text (COMPACT bars),
                                 the text moves to the tooltip. set_swatch(colour)  Fill / Text colour
                                 square after the icon; None removes it. set_variant(variant).
SyncPill(text="", parent=None, *, tooltip="")
    The sidebar's Auto-sync pill: a small soft / primary LabelledAction with ten state-tied motion
    effects. set_state(state, text=None), state idle / syncing / sent / received. Follows
    motion_enabled() (the per-PC "Sync pill animations" switch, read_motion_pref / write_motion_pref,
    and Windows "Show animations"; kit.MOTION overrides for tests).
IconButton(icon, tooltip, parent=None, *, variant="plain", sm=False)
    Square icon button; variant plain, bordered, primary. tooltip is required (ValueError).
    set_disabled_reason(reason) as above.
Segmented(options, parent=None, current=0)
    One-of-n switch; one focus stop, Left / Right move. current_index(), set_current(i),
    signal currentChanged(int) (also on set_current when the index changes).
Key(text, parent=None, *, light=False)
    Keyboard hint ("Ctrl+B"); light=True for white grid footers.
Pill(text, tone="neutral", parent=None, *, dot=False)
    Tones: neutral, emerald, amber, red, blue, purple, orange. dot=True adds a StatusDot in the
    matching tone. Long text elides; the full text is the tooltip and property "full_text".
Tag(text, tone="neutral", parent=None)
    Small mono label; tones neutral, emerald, amber, red, blue. Elides like Pill.
StatusDot(tone="ok", parent=None)
    8 px dot with a soft halo; tones ok, warn, bad, info, off.

Inputs (K-2):
FieldLabel(text, parent=None, *, required=False, for_widget=None)
    Upper-case label above a field; required adds a red *; for_widget becomes the buddy.
Input(parent=None, *, placeholder="", icon=None)
    QLineEdit, 34 px high. icon: leading "mdi.*" name. add_trailing(widget) puts a small
    IconButton (eye, copy) inside the right edge and moves the text clear of it.
Select(parent=None, items=())
    QComboBox with a drawn chevron; wheel changes it only while focused. set_disabled_reason.
TextArea(parent=None, *, rows=3, placeholder="")
    QPlainTextEdit; Tab leaves the field. set_rows(n).
Stepper(parent=None, *, value=0, minimum=0, maximum=100, step=1, unit="")
    One focus stop; Up/Right +step, Down/Left -step, Home/End. value(), setValue(), text(),
    signal valueChanged(int) only on a change. unit is appended as given ("s", " min").
Checkbox(text="", parent=None, *, checked=False)
    Lists and tables only; an immediate setting is a Switch. Elides, text becomes the tooltip.
Switch(parent=None, *, checked=False, tooltip="")
    38 x 22 on / off (sidebar ToggleSwitch promoted, no animation). toggled(bool); Space or
    Enter flips. No text: tooltip doubles as the accessible name.
Input, Select, Stepper, Checkbox and Switch all accept set_disabled_reason (Input and TextArea
only setEnabled). Focus is the mint edge, disabled is 40 %.

Containers (K-3):
Card(title="", parent=None, *, edge=None)
    Panel surface with an upper-case title and a right-hand slot. edge: None, "danger" (red edge and
    title; destructive group only) or "em" (mint). add_widget(w) puts w in the padded body;
    add_row(w) puts a SettingRow / EmptyState flush (full width, hairline between rows).
    add_action(w) adds to the title row's right slot. set_title(), title(), set_edge(). A Card never
    holds a Card: add_widget / add_row raise ValueError (group with a SectionLabel instead).
SettingRow(title, sub="", control=None, parent=None, *, width="fixed", danger=False)
    Title + muted sub-label left, control column right. width: "fixed" (230 px), "wide" (360),
    "auto" (as wide as the control). control is a widget or a list; add_control(w) adds more; Input,
    Select, TextArea and Stepper fill the column, everything else sits at its right edge.
    set_title(), set_sub(), set_compact(on) stacks the control under the text (COMPACT width).
SectionLabel(text, parent=None)
    The theme's existing SectionLabel (QSS class "SectionLabel"), upper-cased.
Banner(text, tone="i", parent=None, *, icon=None)
    Inline notice; tone w (warning), r (error), g (success), i (info). Wraps. add_action(w) on the
    right. set_text(), set_tone().
Toast(parent)
    The shell's alert, promoted: same API as SeraAlert (show_alert(message, level, duration_ms),
    show_message, hide_alert, hide_toast; level success / info / warning / error), centred at the
    bottom of its parent, no fade. duration_ms <= 0 stays until hide_alert.
EmptyState(title, text="", parent=None, *, icon="mdi.inbox-outline")
    Ring icon, one sentence, optional action: add_action(w). set_title(), set_text().

Bars (K-4):
Chip(text, parent=None, *, count=None, checked=False, menu=None, value_when_on=None, tooltip="", has_menu=False)
    Checkable button / filter pill (28 px high, promotes FilterChip). count: integer badge.
    value_when_on: text shown when checked ("Client: Unregistered"). menu: QMenu opened on click.
    set_count(), set_value_when_on(), set_value(), set_menu(), set_disabled_reason().
FilterChip = Chip
    Alias promoting Manage Clients' FilterChip.
ChipBar(parent=None, *, single_select=False, chips=())
    Horizontal row of chips; single_select enforces one checked chip (currentChanged, selectionChanged).
    add_chip(), chips(), chip(id), selected_chip(), selected_id(), set_selected().
    add_overflow_chip(menu) adds "More ▾" menu chip; set_compact(on) / apply_width_mode(mode).
StatusStrip(parent=None)
    One-line status panel (min 44 px). add_pill(), add_fact(bold, sub), add_text(), add_separator(),
    add_widget(), add_stretch().
SelectionBar(parent=None, *, hint=...)
    Fixed 44 px action bar above data grids. hint_label shown when empty; active container with
    who_label, client group, vertical dividers (add_divider), group labels (add_group_label),
    and NoFocus action buttons (add_action, add_danger_action). set_compact(on) makes buttons icon-only
    (Open keeps its label). set_who(), set_has_selection(), set_empty().
UnsavedBar(parent=None, *, reserved_space=False)
    Fixed 44 px amber warning bar: "N unsaved changes", Discard, Save changes.
    set_count(n): hides when 0 (or collapses/transparents in reserved_space mode).
    signals discard_clicked, save_clicked. count(), is_dirty().

Data grid (K-5):
DataGrid(rows=0, columns=0, parent=None, *, tone="white", list_mode=False)
    A QTableWidget (drop-in for today's grids: items, BackgroundRole / ForegroundRole cell formats and
    the search grid's highlight engine work unchanged) drawn by GridDelegate, never by widgets per
    row. tone: "white" (every data grid) or "dark" (Tracker Dump). Sticky caps header (sort arrow,
    elided names get a tooltip), zebra, hover row, mint selection with the emerald edge on the first
    selected cell of a run, mint cursor on the current cell in cell-selection grids. A cell's
    BackgroundRole fill always wins (highlight). list_mode: no header, 52 px two-line rows, row
    selection (Manage Clients list). set_tone(tone). Row height 40 (tokens); set_tall_rows(True)
    gives 52 px rows for two-line cells.
    Cell content by item role (set with item.setData(role, value)):
      ROLE_SERVICES [(name, colour), ...]  service dots; "+N" when they do not fit, names in the tooltip
      ROLE_PILL     (text, tone[, dot])    status pill; tones neutral emerald green amber red blue
                                           (dark / list also purple orange)
      ROLE_TAG      (text, tone)           mono tag (Tag tones)
      ROLE_ACTIONS  [CellAction, ...]      buttons drawn in the cell; a click emits
                                           actionTriggered(row, column, key); hover tooltip per button
      ROLE_SUB      "second line"          two-line cell: bold first line, muted mono second line
      ROLE_FILINGS  [(text, fill, ink, tip[, optional])] filing-status chips, left to right; optional
                                           chips only fill leftover room (never "+N"); fill None draws a
                                           muted "not captured" chip (ink ignored); "+N" when they do not fit;
                                           hover shows the chip's tip
      Checkable items with a check state (item.setCheckState) draw a kit checkbox; a click on it or
      Space toggles CheckStateRole.
      Any other cell: DisplayRole text, elided, full text as tooltip when cut (ToolTipRole wins).
    set_column(col, *, kind="text", width=None, minimum=None, stretch=1, max_share=None,
               priority=0, compact_hidden=False)
        kind: text, num (muted), mono (PAN, GSTIN), strong (bold). width: fixed preferred px, None
        shares the rest by stretch (capped at max_share of the width). priority > 0: hides when even
        the minimums do not fit, highest first. compact_hidden: hidden in COMPACT.
    fit_columns(available=None) -> hidden columns  (runs on every viewport resize once a column has
        a spec; columns hidden by the screen stay hidden; widths the user dragged win until
        reset_manual_widths()). signal columnsFitted(list). hidden_by_fit(), manual_widths().
    content_width(col) -> px the column needs to show its header (sort arrow included) and every
        DisplayRole text whole, in the heavier selected weight, plus the cell padding.
    set_compact(on) / apply_width_mode(mode) refit. fit_column_widths(...) is the pure function.
CellAction(key, icon, tooltip, *, primary=False, colour=None, enabled=True)
    One drawn 26 px button; primary is emerald (or `colour`, e.g. the service colour). tooltip required.
DarkListTable(rows=0, columns=0, parent=None)
    DataGrid in the "list" tone for dialogs and settings: muted caps header, hairline rows, row
    selection dark-mint with the emerald edge, tags / pills / checkboxes in cells.
GridFooter(parent=None, *, tone="white")
    30 px strip under a grid. set_count(text) (count_label), add_hint(keys, text="", *,
    compact_hide=False) key caps + sentence, add_widget(w) (pager), set_compact / apply_width_mode.
GridFrame(grid, footer=None, parent=None)
    The rounded surface around a grid and its footer; set_tone(tone) recolours all three;
    apply_width_mode passes on to both.

Frames (K-6):
IconTile(icon, tone="emerald", parent=None, *, large=False)
    The 34 px (40 large) rounded icon square of a dialog header; tones emerald, amber, blue.
DialogFrame(title, purpose="", parent=None, *, icon="mdi.cog", tone="emerald", full=False, scroll=False)
    Header (IconTile, title, one-line purpose, right slot) / body / footer. add_widget(w, stretch=0)
    fills the body (scroll=True wraps the body in a scroll area). The footer appears with its first
    add_action(text_or_widget, *, variant="secondary", icon=None, tooltip=""); a second primary raises
    ValueError. add_footer_spacer() splits left items (e.g. a danger action) from the right group.
    add_header_widget(w) fills the right slot of the header; add_close_button() adds the bordered
    "Close (Esc)" icon button. Esc anywhere inside emits closeRequested (a QDialog host connects it to
    reject). full=True: no border, no radius, fills its parent (set_full). set_title(), set_purpose().
Scrim(parent, dialog=None, *, desk=False)
    Dimmed layer over `parent` that centres a DialogFrame (a full one fills it). desk=True is the
    opaque desktop colour of the first-run screens. open() / dismiss(); a click outside the dialog
    and the dialog's own Esc both emit closeRequested. Follows the parent's size.
PageHeader(title="", parent=None, *, count="", lead="")
    Title row of a page: add_leading(w) (sidebar toggle, Back) before the title, a count pill
    ("16 clients"), a muted lead line under the title, add_action(w) on the right. set_title(),
    set_count(), set_lead(). set_compact(on) / apply_width_mode(mode): 17 px title, lead hidden.
Tile(value, label, parent=None, *, tone=None, checked=False, tooltip="")
    Summary tile (big number over a muted label), clickable and checkable (emerald edge when on);
    tone colours the number: None, emerald, amber, red, blue. Space / Enter click; put tiles in an
    exclusive QButtonGroup for one-of-n. set_value(), set_label(), set_tone(), set_compact(on).
LogView(parent=None, *, max_lines=500)
    Read-only monospace activity log. add_line(message, tag="", *, tone=None, ts=""): tags guard
    (amber), sync (emerald), err (red), peer (blue), net (purple), any other neutral; sticks to the
    bottom unless the user scrolled up. lines(), line_count(), clear_log().
SlidePanel (ui/shell/slide_panel.py) is restyled from the same tokens: 540 px, the whole width in
COMPACT (apply_width_mode / set_compact; derived from the parent's width until one is set).

Messages (S-14, S-R): every prompt is a DialogFrame in a modal QDialog; screens never use QMessageBox.
MessageBox.information / warning / critical / question(parent, title, text, buttons=..., defaultButton=...,
    *, danger=False)
    Same arguments and QMessageBox.StandardButton result as the QMessageBox statics they replace
    (compare with QMessageBox.Yes etc.). The default button is the one primary (danger=True paints it
    red for delete / purge / restore); Esc gives Cancel, else No, else the only button.
MessageBox.choose(parent, title, text, choices, *, level="question", escape=None) -> index or None
    Custom buttons: choices = [(label, variant), ...] left to right; Esc returns `escape`.
show_message(parent, title, text, level="info") / ask_confirm(parent, title, text, *, yes, no, level,
    danger) -> bool: the short forms.

Shell sidebar (R-2):
NavItem(text, parent=None, *, icon=None, hint=None, tooltip="")
    Sidebar entry drawn by the widget: 16 px icon, text, optional Key hint at the right. set_active(on)
    / is_active() mark the page showing (mint wash + left bar); Tab focus shows the mint edge.
NavLabel(text, parent=None)
    Upper-case group label (Clients / Tools / Admin).
sidebar_qss()
    Style sheet for the frame named "Sidebar" (surface, brand, admin row, staff row, version), keyed by
    object names SidebarBrand / SidebarTitle / SidebarSub / SidebarAdminRow / SidebarSection /
    SidebarDivider / SidebarLogo / SidebarProfile / SidebarProfileName / SidebarProfileRow / SidebarVersion.

Every clickable piece: hover, mint focus edge, disabled at 40 % (a disabled widget still shows
its tooltip). No timers, no animation. qtawesome is imported only when an icon is drawn.
"""

import math
from functools import lru_cache

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap,
    QPolygonF, QRegion, QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QStyle, QStyledItemDelegate, QTableWidget, QToolButton, QToolTip, QVBoxLayout,
    QWidget,
)

from ui.utils.tokens import KIT, TOKENS

T = TOKENS
K = KIT
_DISABLED_ALPHA = 0.4
_MONO = T["mono"].split(",")[0].strip("'\"")


def _rgba(colour, alpha):
    if colour == "transparent":
        return colour
    c = QColor(colour)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def _qcolor(colour, alpha=1.0):
    c = QColor(colour)
    c.setAlphaF(alpha)
    return c


def _icon(icon, colour):
    """An "mdi.*" name drawn in `colour` (dimmed when disabled), or a QIcon passed through."""
    if icon is None or isinstance(icon, QIcon):
        return icon
    try:
        import qtawesome as qta
        # scale_factor undoes qtawesome's 0.875 glyph factor: the mockup's svg.i fills its box
        return qta.icon(icon, color=_qcolor(colour), color_disabled=_qcolor(colour, _DISABLED_ALPHA),
                        scale_factor=K["icon_scale"])
    except Exception:
        return QIcon()


class _ReasonMixin:
    """Disabled-with-reason: the reason replaces the tooltip until the widget is enabled again."""

    _enabled_tip = None
    disabled_reason = None

    def set_disabled_reason(self, reason):
        if reason:
            if self.disabled_reason is None:
                self._enabled_tip = self.toolTip()
            self.disabled_reason = reason
            self.setEnabled(False)
            self.setToolTip(reason)
        else:
            if self.disabled_reason is not None:
                self.setToolTip(self._enabled_tip or "")
            self.disabled_reason = None
            self.setEnabled(True)


# ---------------------------------------------------------------- LabelledAction

# variant: (background, border, text, hover background, hover border)
_ACTION_TONES = {
    "primary": (T["em"], T["em2"], K["white"], T["em2"], T["em2"]),
    "soft": (T["emdeep"], T["emline"], T["mint"], K["soft_hover"], T["emline"]),
    "secondary": (K["btn_bg"], T["line2"], T["text"], K["btn_hover"], T["line3"]),
    "ghost": ("transparent", "transparent", T["text2"], K["ghost_hover"], "transparent"),
    "danger": ("transparent", T["dangerline"], T["dangertx"], T["dangerdim"], T["dangerline"]),
    # additive colour variants: tinted fill, coloured border and text (blue = info, amber = warn)
    "info": (T["infodim"], T["info"], K["blue_tx"], T["infoline"], T["info"]),
    "warn": (T["warndim"], T["warn"], T["warn"], T["warnline"], T["warn"]),
}


@lru_cache(maxsize=None)
def _action_qss(variant, sm, icon_only, chevron=False):
    bg, bd, tx, hbg, hbd = _ACTION_TONES[variant]
    pad = 0 if icon_only else (10 if sm else 13)
    # room on the right for the menu chevron (paint in LabelledAction.paintEvent)
    pad_r = pad + K["gap_chip"] + K["d_icon_s"] if chevron else pad
    size = T["f_s"] if sm else K["f_btn"]
    # The theme guard: the dialog sheet's min-height 30 must not leak in, but "min-height: 0" is
    # applied at polish time and undid setFixedHeight; pin the real height here instead.
    h = K["h_sm"] if sm else T["h_ctl"]
    return (
        f"QPushButton {{ background: {bg}; border: 1px solid {bd}; border-radius: {T['r_m']}px;"
        f" color: {tx}; font-size: {size}px; font-weight: 600; padding: 0 {pad_r}px 0 {pad}px;"
        f" min-height: {h}px; max-height: {h}px; }}"
        f"QPushButton::menu-indicator {{ image: none; width: 0px; }}"
        f"QPushButton:hover, QPushButton:pressed {{ background: {hbg}; border-color: {hbd}; }}"
        f"QPushButton:focus {{ border: 2px solid {T['mint']}; padding: 0 {max(pad_r - 1, 0)}px 0 {max(pad - 1, 0)}px; }}"
        f"QPushButton:disabled {{ background: {_rgba(bg, _DISABLED_ALPHA)};"
        f" border-color: {_rgba(bd, _DISABLED_ALPHA)}; color: {_rgba(tx, _DISABLED_ALPHA)}; }}"
    )


class LabelledAction(_ReasonMixin, QPushButton):
    VARIANTS = tuple(_ACTION_TONES)

    def __init__(self, text="", parent=None, *, variant="secondary", icon=None, sm=False, tooltip="",
                 chevron=False):
        super().__init__(text, parent)
        if variant not in _ACTION_TONES:
            raise ValueError(f"unknown LabelledAction variant: {variant}")
        self._text = text
        self._icon_spec = icon
        self._swatch = None
        self._sm = sm
        self._icon_only = False
        self._chevron = bool(chevron)
        self.variant = variant
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(K["h_sm"] if sm else T["h_ctl"])
        # focus-visible: a click does not leave the mint ring behind, Tab still reaches the button
        self.setFocusPolicy(Qt.TabFocus)
        self.setIconSize(QSize(K["d_icon_s"], K["d_icon_s"]))
        if tooltip:
            self.setToolTip(tooltip)
        self._restyle()

    def set_variant(self, variant):
        if variant not in _ACTION_TONES:
            raise ValueError(f"unknown LabelledAction variant: {variant}")
        self.variant = variant
        self._restyle()

    def set_icon_only(self, on):
        if on == self._icon_only:
            return
        self._icon_only = on
        if on:
            self._text = self.text()
            if not self.toolTip():
                self.setToolTip(self._text)
            self.setText("")
            # a swatch makes the icon wider than the button is high (Fill / Text in COMPACT)
            self.setFixedWidth(max(self.height(), self.iconSize().width() + 12))
        else:
            if self.toolTip() == self._text:
                self.setToolTip("")
            self.setText(self._text)
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)
        self._restyle()

    def is_icon_only(self):
        return self._icon_only

    def set_swatch(self, colour):
        if colour is not None and self._swatch is not None and colour == self._swatch:
            return          # same colour: keep the icon (rebuilding it on every grid click is wasted work)
        self._swatch = colour
        self._apply_icon()

    def _restyle(self):
        self.setStyleSheet(_action_qss(self.variant, self._sm, self._icon_only, self._chevron))
        self._apply_icon()

    def is_chevron(self):
        return self._chevron

    # A chevron button opens its menu itself: QPushButton.setMenu shifts the label right by the
    # (hidden) indicator's width, which ran the text into the painted chevron ("More˅").
    def setMenu(self, menu):
        if not self._chevron:
            return super().setMenu(menu)
        self._chevron_menu = menu
        if not getattr(self, "_chevron_menu_wired", False):
            self._chevron_menu_wired = True
            self.clicked.connect(self._popup_chevron_menu)

    def menu(self):
        if not self._chevron:
            return super().menu()
        return getattr(self, "_chevron_menu", None)

    def showMenu(self):
        if not self._chevron:
            return super().showMenu()
        self._popup_chevron_menu()

    def _popup_chevron_menu(self):
        menu = getattr(self, "_chevron_menu", None)
        if menu is not None:
            menu.popup(self.mapToGlobal(QPoint(0, self.height())))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._chevron or self._icon_only:
            return
        # the mockup's "Columns ▾": a stroked chevron after the text, in the button's text colour
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tx = _ACTION_TONES[self.variant][2]
        if not self.isEnabled():
            tx = _rgba(tx, _DISABLED_ALPHA)
        side = K["d_icon_s"]
        cx = self.width() - T["s_3"] - side / 2.0
        cy = self.height() / 2.0
        p.setPen(QPen(QColor(tx), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(cx - 3, cy - 1.5), QPointF(cx, cy + 1.5),
                                  QPointF(cx + 3, cy - 1.5)]))
        p.end()

    def _apply_icon(self):
        icon = _icon(self._icon_spec, _ACTION_TONES[self.variant][2])
        if icon is not None and icon.isNull():
            icon = None
        if self._swatch is None:
            side, gap = K["d_icon_s"], K["gap_btn_icon"]
            if icon is None:
                self.setIcon(QIcon())
                self.setIconSize(QSize(side, side))
                return
            # Qt puts ~4 px between icon and text; the transparent right margin makes it the mockup's 7 px
            ratio = self.devicePixelRatioF() or 1.0
            pm = QPixmap(int((side + gap) * ratio), int(side * ratio))
            pm.setDevicePixelRatio(ratio)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            icon.paint(p, 0, 0, side, side)
            p.end()
            self.setIcon(QIcon(pm))
            self.setIconSize(QSize(side + gap, side))
            return
        side, sw, gap = K["d_icon_s"], 12, 4
        width = (side + gap if icon is not None else 0) + sw
        ratio = self.devicePixelRatioF() or 1.0
        pm = QPixmap(int(width * ratio), int(side * ratio))
        pm.setDevicePixelRatio(ratio)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if icon is not None:
            icon.paint(p, 0, 0, side, side)
        p.setPen(_qcolor("black", 0.3))
        p.setBrush(QColor(self._swatch))
        p.drawRoundedRect(QRectF(width - sw + 0.5, (side - sw) / 2 + 0.5, sw - 1, sw - 1),
                          K["r_swatch"], K["r_swatch"])
        p.end()
        self.setIcon(QIcon(pm))
        self.setIconSize(QSize(width, side))


# ---------------------------------------------------------------- IconButton

# variant: (background, border, icon colour, hover background, hover border)
_ICON_TONES = {
    "plain": ("transparent", "transparent", T["text2"], T["hover"], "transparent"),
    "bordered": (K["btn_bg"], T["line2"], T["text2"], K["btn_hover"], T["line3"]),
    "primary": (T["em"], T["em2"], K["white"], T["em2"], T["em2"]),
}


@lru_cache(maxsize=None)
def _icon_qss(variant, sm=False):
    bg, bd, _ic, hbg, hbd = _ICON_TONES[variant]
    side = K["h_ibtn_sm"] if sm else T["h_ctl"]
    return (
        f"QToolButton {{ background: {bg}; border: 1px solid {bd}; border-radius: {T['r_m']}px;"
        f" padding: 0; min-height: {side}px; max-height: {side}px; }}"
        f"QToolButton:hover, QToolButton:pressed {{ background: {hbg}; border-color: {hbd}; }}"
        f"QToolButton:focus {{ border: 2px solid {T['mint']}; }}"
        f"QToolButton:disabled {{ background: {_rgba(bg, _DISABLED_ALPHA)};"
        f" border-color: {_rgba(bd, _DISABLED_ALPHA)}; }}"
    )


class IconButton(_ReasonMixin, QToolButton):
    VARIANTS = tuple(_ICON_TONES)

    def __init__(self, icon, tooltip, parent=None, *, variant="plain", sm=False):
        super().__init__(parent)
        if not tooltip:
            raise ValueError("IconButton needs a tooltip")
        if variant not in _ICON_TONES:
            raise ValueError(f"unknown IconButton variant: {variant}")
        self.variant = variant
        side = K["h_ibtn_sm"] if sm else T["h_ctl"]
        self.setFixedSize(side, side)
        self.setFocusPolicy(Qt.TabFocus)
        self.setIconSize(QSize(K["d_icon"], K["d_icon"]))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setStyleSheet(_icon_qss(variant, sm))
        icon = _icon(icon, _ICON_TONES[variant][2])
        self.setIcon(icon if icon is not None else QIcon())


# ---------------------------------------------------------------- Segmented

_SEG_PAD = 2  # track padding around the pills
_SEG_PILL_H = T["h_ctl"] - 2 * _SEG_PAD


@lru_cache(maxsize=None)
def _segmented_qss():
    # A recessed track with no outline and the options as inset pills: no hard dividers,
    # and the active pill sits inside the track's padding.
    return (
        f"QFrame#KitSegmented {{ background: {T['panel']}; border: none;"
        f" border-radius: {T['r_m']}px; }}"
        # Pin the pill height here too: a QSS min-height beats setFixedHeight, so without it the
        # app sheet's "QDialog QPushButton { min-height: 30px }" stretches the pills past the
        # track's bottom edge inside dialogs.
        f"QPushButton {{ background: transparent; border: none; border-radius: {T['r_s'] - 1}px;"
        f" color: {T['muted']}; font-size: {K['f_btn']}px; font-weight: 600; padding: 0 14px;"
        f" min-height: {_SEG_PILL_H}px; max-height: {_SEG_PILL_H}px; }}"
        f"QPushButton:hover:!checked, QPushButton:pressed:!checked {{ background: {T['hover']};"
        f" color: {T['text']}; }}"
        f"QPushButton:checked {{ background: {T['emdim']}; color: {T['mint']};"
        f" border: 1px solid {T['emline']}; }}"
        f"QPushButton:disabled {{ color: {_rgba(T['text2'], _DISABLED_ALPHA)}; }}"
        f"QPushButton:checked:disabled {{ background: {_rgba(T['emdim'], _DISABLED_ALPHA)};"
        f" color: {_rgba(T['mint'], _DISABLED_ALPHA)}; }}"
    )


class Segmented(QFrame):
    currentChanged = Signal(int)

    def __init__(self, options, parent=None, current=0):
        super().__init__(parent)
        self.setObjectName("KitSegmented")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(T["h_ctl"])
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setStyleSheet(_segmented_qss())
        lay = QHBoxLayout(self)
        pad = _SEG_PAD
        lay.setContentsMargins(pad, pad, pad, pad)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons = []
        n = len(options)
        for i, label in enumerate(options):
            b = QPushButton(label, self)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(_SEG_PILL_H)
            b.setProperty("pos", "only" if n == 1 else "first" if i == 0 else "last" if i == n - 1 else "mid")
            self._group.addButton(b, i)
            lay.addWidget(b)
            self.buttons.append(b)
        self._current = -1
        if n:
            self.set_current(current)
        self._group.idClicked.connect(self._on_clicked)

    def current_index(self):
        return self._current

    def set_current(self, index):
        if not 0 <= index < len(self.buttons) or index == self._current:
            return
        self._current = index
        self.buttons[index].setChecked(True)
        self.currentChanged.emit(index)

    def _on_clicked(self, index):
        self.setFocus(Qt.MouseFocusReason)
        self.set_current(index)

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step and self.buttons:
            self.set_current(max(0, min(len(self.buttons) - 1, self._current + step)))
            return
        super().keyPressEvent(event)


class _TabButton(QAbstractButton):
    """One underline tab of Tabs: label, optional count badge, mint text and a 2 px mint underline when on."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._count = None
        self._amber = False

    def set_count(self, count, amber=False):
        self._count = count
        self._amber = bool(amber)
        self.updateGeometry()
        self.update()

    def _text_font(self):
        return _px_font(self, K["f_tab"], QFont.DemiBold)

    def _badge_font(self):
        return _px_font(self, K["f_tab_badge"], QFont.DemiBold)

    def sizeHint(self):
        fm = QFontMetrics(self._text_font())
        w = fm.horizontalAdvance(self.text()) + 2 * K["pad_tab_h"]
        if self._count is not None:
            bw = QFontMetrics(self._badge_font()).horizontalAdvance(str(self._count)) + 2 * K["pad_badge_h"]
            w += K["gap_chip"] + bw
        return QSize(w, fm.height() + 2 * K["pad_tab_v"])

    def paintEvent(self, event):
        h = self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._text_font())
        tx = T["mint"] if self.isChecked() else (T["text"] if self.underMouse() else T["muted"])
        p.setPen(QColor(tx))
        fm = p.fontMetrics()
        x = K["pad_tab_h"]
        p.drawText(QRectF(x, 0, fm.horizontalAdvance(self.text()), h), Qt.AlignLeft | Qt.AlignVCenter, self.text())
        x += fm.horizontalAdvance(self.text())
        if self._count is not None:
            x += K["gap_chip"]
            p.setFont(self._badge_font())
            bw = p.fontMetrics().horizontalAdvance(str(self._count)) + 2 * K["pad_badge_h"]
            bh = K["h_badge"]
            badge = QRectF(x, (h - bh) / 2, bw, bh)
            bg, bt = (T["warndim"], T["warn"]) if self._amber else (K["tab_badge_bg"], K["tab_badge_tx"])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(badge, K["r_badge"], K["r_badge"])
            p.setPen(QColor(bt))
            p.drawText(badge, Qt.AlignCenter, str(self._count))
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["mint"]))
            p.drawRect(QRectF(0, h - 2, self.width(), 2))
        p.end()


class Tabs(QFrame):
    """Underline tabs (the mockup's .tabs2): one focus stop, Left / Right move, currentChanged(int) on a
    real change. set_count(i, n, amber=False) shows a count badge on a tab (amber when it needs action)."""

    currentChanged = Signal(int)

    def __init__(self, options, parent=None, current=0):
        super().__init__(parent)
        self.setObjectName("KitTabs")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.tabs = []
        for i, label in enumerate(options):
            b = _TabButton(label, self)
            self._group.addButton(b, i)
            lay.addWidget(b)
            self.tabs.append(b)
        lay.addStretch(1)
        self._current = -1
        if self.tabs:
            self.setFixedHeight(self.tabs[0].sizeHint().height())
            self.set_current(current)
        self._group.idClicked.connect(self._on_clicked)

    def current_index(self):
        return self._current

    def set_current(self, index):
        if not 0 <= index < len(self.tabs) or index == self._current:
            return
        self._current = index
        self.tabs[index].setChecked(True)
        self.currentChanged.emit(index)

    def set_count(self, index, count, amber=False):
        if 0 <= index < len(self.tabs):
            self.tabs[index].set_count(count, amber)

    def _on_clicked(self, index):
        self.setFocus(Qt.MouseFocusReason)
        self.set_current(index)

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step and self.tabs:
            self.set_current(max(0, min(len(self.tabs) - 1, self._current + step)))
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.fillRect(0, self.height() - 1, self.width(), 1, QColor(T["line"]))
        p.end()


class _KVCell(QWidget):
    """One label-over-value cell of KeyValueGrid; paints the hairline under its row."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rule = False

    def set_rule(self, on):
        self._rule = bool(on)
        self.update()

    def paintEvent(self, event):
        if self._rule:
            p = QPainter(self)
            p.fillRect(0, self.height() - 1, self.width(), 1, QColor(K["row_line"]))
            p.end()


class KeyValueGrid(QWidget):
    """Two columns of label over value (the mockup's .kv): mono values for IDs and numbers, ghost
    24 px buttons (copy, eye) after a value, a hairline under each row, and one 'Not set:' line for the
    fields left empty. add_field(label, value, *, mono=False, actions=()) with actions as
    [(icon, tooltip, slot)]; set_not_set([labels])."""

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._body = QWidget(self)
        self._grid = QGridLayout(self._body)
        self._grid.setContentsMargins(K["kv_pad_h"], K["kv_pad_top"], K["kv_pad_h"], 0)
        self._grid.setHorizontalSpacing(K["gap_kv_col"])
        self._grid.setVerticalSpacing(0)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        outer.addWidget(self._body)
        self._notset = QLabel(self)
        self._notset.setTextFormat(Qt.RichText)
        self._notset.setFont(_px_font(self, K["f_sub"]))
        self._notset.setContentsMargins(K["kv_pad_h"], 0, K["kv_pad_h"], K["kv_pad_bot"])
        self._notset.setVisible(False)
        outer.addWidget(self._notset)
        self._cells = []

    def add_field(self, label, value, *, mono=False, actions=()):
        val = _ElideLabel(str(value))
        buttons = []
        for icon, tip, slot in actions:
            b = IconButton(icon, tip, variant="plain", sm=True)
            b.clicked.connect(slot)
            buttons.append(b)
        return self.add_widget_field(label, val, mono=mono, buttons=buttons)

    def add_widget_field(self, label, value_widget, *, mono=False, buttons=()):
        """Like add_field, but the caller owns the value label and the buttons (a click-to-copy
        label, a checkable eye): the grid only places them and sets the value font."""
        cell = _KVCell(self._body)
        lay = QVBoxLayout(cell)
        lay.setContentsMargins(0, 0, 0, K["pad_kv_row"])
        lay.setSpacing(1)
        lab = QLabel(label, cell)
        lab.setFont(_px_font(lab, K["f_kv_label"]))
        lab.setStyleSheet(f"QLabel {{ color: {T['muted']}; background: transparent; }}")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(T["s_1"])
        value_widget.setParent(cell)
        font = _px_font(value_widget, K["f_kv_mono"] if mono else K["f_kv_value"])
        if mono:
            font.setFamilies(["Consolas", "Cascadia Mono"])
            font.setStyleHint(QFont.Monospace)
        value_widget.setFont(font)
        if isinstance(value_widget, QLabel) and not isinstance(value_widget, _ElideLabel):
            value_widget.setWordWrap(True)          # long addresses wrap instead of widening the panel
            value_widget.setMinimumWidth(0)
        row.addWidget(value_widget, 1)
        for b in buttons:
            b.setParent(cell)
            row.addWidget(b, 0, Qt.AlignTop)
        lay.addWidget(lab)
        lay.addLayout(row)
        self._cells.append(cell)
        self._place(cell, len(self._cells) - 1)
        self._refresh_rules()
        return cell

    def _columns(self):
        return 1 if 0 < self.width() < K["w_kv_one_col"] else 2

    def _place(self, cell, index):
        cols = getattr(self, "_laid_cols", 2)
        self._grid.addWidget(cell, index // cols, index % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cols = self._columns()
        if cols != getattr(self, "_laid_cols", 2):
            self._laid_cols = cols
            for cell in self._cells:
                self._grid.removeWidget(cell)
            for i, cell in enumerate(self._cells):
                self._place(cell, i)
            for c in range(2):
                self._grid.setColumnStretch(c, 1 if c < cols else 0)
            self._refresh_rules()

    def clear(self):
        """Removes every field and the Not set line."""
        for cell in self._cells:
            self._grid.removeWidget(cell)
            cell.deleteLater()
        self._cells = []
        self._notset.setVisible(False)

    def _refresh_rules(self):
        cols = getattr(self, "_laid_cols", 2)
        rows = (len(self._cells) + cols - 1) // cols
        for i, cell in enumerate(self._cells):
            cell.set_rule(i // cols < rows - 1)

    def set_not_set(self, labels):
        labels = [str(x) for x in labels if x]
        if not labels:
            self._notset.setVisible(False)
            return
        from html import escape
        self._notset.setText(
            f"<span style=\"color:{K['notset_b']}; font-weight:600;\">Not set:</span> "
            f"<span style=\"color:{K['notset_tx']};\">{escape(', '.join(labels))}</span>")
        self._notset.setVisible(True)


# ---------------------------------------------------------------- Key

@lru_cache(maxsize=None)
def _key_qss(light):
    bg, bd, tx = ((K["key_light_bg"], K["key_light_line"], K["key_light_tx"]) if light
                  else (K["key_bg"], K["tag_line"], K["key_tx"]))
    return (
        f"QLabel {{ background: {bg}; border: 1px solid {bd}; border-bottom-width: 2px;"
        f" border-radius: {K['r_xs']}px; color: {tx}; font-family: \"{_MONO}\";"
        f" font-size: {K['f_key']}px; font-weight: 600; padding: 0 5px; }}"
    )


class Key(QLabel):
    def __init__(self, text, parent=None, *, light=False):
        super().__init__(text, parent)
        self.setFixedHeight(K["h_key"])
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setStyleSheet(_key_qss(light))


# ---------------------------------------------------------------- StatusDot

# tone: (colour, halo alpha)
_DOT_TONES = {
    "ok": (T["em2"], 0.18),
    "warn": (T["warn"], 0.18),
    "bad": (T["danger"], 0.16),
    "info": (T["info"], 0.18),
    "off": (K["dot_off"], 0.0),
}


class StatusDot(QWidget):
    TONES = tuple(_DOT_TONES)
    _DOT, _HALO = 8, 3

    def __init__(self, tone="ok", parent=None):
        super().__init__(parent)
        side = self._DOT + 2 * self._HALO
        self.setFixedSize(side, side)
        self.tone = None
        self.set_tone(tone)

    def set_tone(self, tone):
        if tone not in _DOT_TONES:
            raise ValueError(f"unknown StatusDot tone: {tone}")
        if tone != self.tone:
            self.tone = tone
            self.update()

    def paintEvent(self, event):
        colour, halo = _DOT_TONES[self.tone]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if halo:
            p.setBrush(_qcolor(colour, halo))
            p.drawEllipse(QRectF(self.rect()))
        p.setBrush(QColor(colour))
        p.drawEllipse(QRectF(self._HALO, self._HALO, self._DOT, self._DOT))
        p.end()


def dot_icon(tone="ok", size=14):
    """The StatusDot painted into a QIcon (8 px dot with its 3 px halo), for buttons such as the
    sidebar's Auto-sync pill, where a text glyph would give a 4 px dot with no halo."""
    if tone not in _DOT_TONES:
        raise ValueError(f"unknown dot_icon tone: {tone}")
    colour, halo = _DOT_TONES[tone]
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    ratio = app.devicePixelRatio() if app is not None else 1.0
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    c = (size) / 2.0
    if halo:
        p.setBrush(_qcolor(colour, halo))
        p.drawEllipse(QRectF(0, 0, size, size))
    p.setBrush(QColor(colour))
    p.drawEllipse(QRectF(c - StatusDot._DOT / 2.0, c - StatusDot._DOT / 2.0, StatusDot._DOT, StatusDot._DOT))
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------- SyncPill (motion)

MOTION = None            # None: follow Windows' "Show animations in Windows"; tests force True / False
_SPI_GETCLIENTAREAANIMATION = 0x1042


KEY_SYNC_PILL_MOTION = "sync_pill_motion"   # QSettings (this PC only), Settings > General > Display
_motion_pref = None                         # cached: motion_enabled() runs every frame


def read_motion_pref():
    """The "Sync pill animations" switch on this PC (QSettings, never app_settings). Default on."""
    global _motion_pref
    if _motion_pref is None:
        try:
            from ui.utils import ui_scale
            raw = ui_scale._settings().value(KEY_SYNC_PILL_MOTION, True)
            if isinstance(raw, str):
                raw = raw.strip().lower() not in ("false", "0", "no", "off")
            _motion_pref = bool(raw)
        except Exception:
            _motion_pref = True
    return _motion_pref


def write_motion_pref(on):
    """Saves the switch and repaints every live SyncPill: off settles it on the still look at once,
    on restarts the clock where something should move (paintEvent re-arms it)."""
    global _motion_pref
    _motion_pref = bool(on)
    from ui.utils import ui_scale
    s = ui_scale._settings()
    s.setValue(KEY_SYNC_PILL_MOTION, _motion_pref)
    s.sync()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    for w in (app.allWidgets() if app is not None else ()):
        if isinstance(w, SyncPill):
            w._motion_changed()


def motion_enabled():
    """Off when the user turned "Sync pill animations" off, or under Windows' "Show animations in
    Windows" off ("Adjust for best performance", the usual setting on weak PCs). Off: SyncPill jumps
    straight to each end state, nothing ticks. kit.MOTION (tests, gallery) overrides both."""
    if MOTION is not None:
        return bool(MOTION)
    if not read_motion_pref():
        return False
    import sys
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        on = wintypes.BOOL(True)
        if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0):
            return bool(on.value)
    except Exception:
        pass
    return True


def _idle_ping_allowed():
    """The idle heartbeat is the one repeating effect: skipped on the governor's low tier."""
    try:
        from core import resource_governor
        return resource_governor.policy().tier != "low"
    except Exception:
        return True


def _mix(a, b, t):
    """Colour a..b at t (0..1), alpha included."""
    a, b = QColor(a), QColor(b)
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


def _c01(t):
    return 0.0 if t < 0.0 else 1.0 if t > 1.0 else t


def _out3(t):
    return 1.0 - (1.0 - t) ** 3


def _outexpo(t):
    """Fast launch, long glide: the click extras' "speed" curve."""
    return 1.0 if t >= 1.0 else 1.0 - 2.0 ** (-10.0 * t)


def _in3(t):
    return t * t * t


def _inout3(t):
    return 4.0 * t * t * t if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


def _back(t, s=2.2):
    t -= 1.0
    return 1.0 + (s + 1.0) * t * t * t + s * t * t


def _hump(t, a, b):
    """0 outside a..b, one smooth sine hump inside."""
    return math.sin(math.pi * (t - a) / (b - a)) if a <= t <= b else 0.0


class _Spring:
    """A damped spring (semi-implicit Euler, 4 substeps) that SyncPill steps once per frame."""
    __slots__ = ("x", "v", "target", "k", "c")

    def __init__(self, x, k, c):
        self.x = self.target = float(x)
        self.v = 0.0
        self.k, self.c = k, c

    def step(self, dt):
        h = dt / 4.0
        for _ in range(4):
            self.v += (-self.k * (self.x - self.target) - self.c * self.v) * h
            self.x += self.v * h

    def resting(self):
        return abs(self.x - self.target) < 1e-3 and abs(self.v) < 1e-2

    def snap(self):
        self.x, self.v = self.target, 0.0


class SyncPill(LabelledAction):
    """The sidebar's Auto-sync pill: a soft / primary LabelledAction that draws itself with motion.

    set_state(state, text) with state idle / syncing / sent / received. Ten effects, each tied to a
    state, on one frame clock (_frame) that runs only while something moves and stops at rest:
      1 liquid fill spreads from the dot (drains back to idle)   6 idle heartbeat: lub-dub + 2 rings
      2 cursor-following spotlight and border glow               7 syncing: comet orbit, eased laps
      3 press squish on a spring, wobbles back                   8 syncing: shimmer + edge packets
      4 click wave, trailing ring and a spark burst              9 sent: checkmark draws, pop, confetti
      5 per-letter text swap with bounce; the dot springs over  10 received: packets fly into the dot,
                                                                   thump, light runs round the border
    Every left click also plays one of five extras (CLICK_FX), picked at random and never the same
    one twice running, on top of the ripple and squish. All fast (well under a second) and about
    speed / connectivity:
      warp: speed lines fan out of the click and     signal: radar rings pulse off the dot and
            shoot to both ends                               data packets streak out to the right
      circuit: two comets race round the border in   zap: a flickering electric arc crackles from
               opposite ways and collide in a flash       the click to both edges
      wave: the letters snap up in a fast wave while a light streak races underneath; the dot hops
    Frames: 60 fps while anything but the heartbeat moves, 30 fps for the heartbeat alone (1.3 s
    every PING_EVERY_MS). motion_enabled() False: end states at once, no clock, no heartbeat. The
    heartbeat timer runs only while the pill is on screen (armed by paintEvent, lapses when hidden
    or minimised) and is off on the low tier."""

    STATES = ("idle", "syncing", "sent", "received")
    CLICK_FX = ("warp", "circuit", "signal", "zap", "wave")
    PING_EVERY_MS = 8000
    _PAD, _GAP, _DOT = 10, 7, 8
    _FAST_MS, _CALM_MS = 16, 33

    def __init__(self, text="", parent=None, *, tooltip=""):
        import random
        from PySide6.QtCore import QElapsedTimer
        super().__init__(text, parent, variant="soft", sm=True, tooltip=tooltip)
        self.state = "idle"
        self._tone = 0.0                       # where the fill is heading: 0 soft, 1 primary
        self._fx = {}                          # name -> [start ms, duration ms, data]
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last = 0
        self._rng = random.Random(7)
        self._press = _Spring(1.0, 520.0, 15.0)     # content scale; underdamped, so it wobbles
        self._bump = _Spring(1.0, 380.0, 11.0)      # dot / check scale
        self._spin = _Spring(0.0, 160.0, 26.0)      # comet presence
        self._hover = _Spring(0.0, 220.0, 30.0)
        self._dotx = _Spring(0.0, 260.0, 24.0)
        self._springs = (self._press, self._bump, self._spin, self._hover, self._dotx)
        self._dotx_ready = False
        self._mouse = QPointF(-100.0, 14.0)
        self._mouse_to = QPointF(-100.0, 14.0)
        self._old_text = ""
        self._last_click_fx = None
        self.setMouseTracking(True)
        self._frame = QTimer(self)
        self._frame.timeout.connect(self._tick)
        self._ping_timer = QTimer(self)
        self._ping_timer.setSingleShot(True)
        self._ping_timer.timeout.connect(self._ping)
        self._width_seen = -1

    # ---- the clock

    def _now(self):
        return self._clock.elapsed()

    def _start(self, name, ms, delay=0, **data):
        if not motion_enabled():
            return
        self._fx[name] = [self._now() + delay, ms, data]
        self._kick()

    def _t(self, name):
        """ms since effect `name` started (negative while delayed), or None."""
        fx = self._fx.get(name)
        return None if fx is None else self._now() - fx[0]

    def _p(self, name):
        fx = self._fx.get(name)
        return None if fx is None else _c01((self._now() - fx[0]) / fx[1])

    def _aim(self, spring, target):
        spring.target = float(target)
        if motion_enabled() and self.isVisible():
            self._kick()
        else:
            spring.snap()
            self.update()

    def _kick(self):
        if not self._frame.isActive() and self.isVisible() and motion_enabled():
            self._last = self._now()
            self._frame.start(self._FAST_MS)

    def _tick(self):
        if not motion_enabled() or not self.isVisible():
            self._fx.clear()
            for s in self._springs:
                s.snap()
            self._frame.stop()
            self.update()
            return
        now = self._now()
        dt = min((now - self._last) / 1000.0, 0.05)
        self._last = now
        for s in self._springs:
            s.step(dt)
        k = 1.0 - math.exp(-dt * 18.0)
        self._mouse += (self._mouse_to - self._mouse) * k
        inbound = self._fx.get("inbound")
        if inbound is not None and not inbound[2].get("thumped") and now - inbound[0] > 560:
            inbound[2]["thumped"] = True
            self._bump.v += 7.0                                                  # 10: arrival thump
        for name in [n for n, (t0, ms, _) in self._fx.items() if now > t0 + ms]:
            del self._fx[name]
        self.update()
        springs_rest = all(s.resting() for s in self._springs)
        mouse_rest = abs(self._mouse.x() - self._mouse_to.x()) + abs(self._mouse.y() - self._mouse_to.y()) < 0.5
        if not self._fx and springs_rest and mouse_rest and self.state != "syncing":
            for s in self._springs:
                s.snap()
            self._frame.stop()
            return
        calm = set(self._fx) <= {"beat"} and springs_rest and self.state != "syncing"
        interval = self._CALM_MS if calm else self._FAST_MS
        if self._frame.interval() != interval:
            self._frame.setInterval(interval)

    # ---- public API

    def set_variant(self, variant):
        if variant not in ("soft", "primary"):
            raise ValueError(f"SyncPill variant must be soft or primary, not {variant}")
        super().set_variant(variant)
        tone = 1.0 if variant == "primary" else 0.0
        if tone != self._tone:
            self._tone = tone
            self._start("fill", 560 if tone else 640, to=tone)                  # 1 liquid fill
            self.update()

    def setText(self, text):
        old = self.text()
        super().setText(text)
        if text != old and self.isVisible():
            self._old_text = old
            self._start("text", 360 + 16 * len(text))                           # 5 per-letter swap
            self.update()

    def set_state(self, state, text=None):
        if state not in self.STATES:
            raise ValueError(f"unknown SyncPill state: {state}")
        self.state = state
        self.set_variant("soft" if state == "idle" else "primary")
        if text is not None:
            self.setText(text)
        self._aim(self._spin, 1.0 if state == "syncing" else 0.0)              # 7, 8
        rng = self._rng
        if state == "sent":                                                     # 9
            self._start("check", 420, delay=80)
            self._bump.x, self._bump.v = 0.45, 0.0
            self._aim(self._bump, 1.0)
            self._start("confetti", 950, bits=[
                (math.radians(rng.choice((rng.uniform(-40, 25), rng.uniform(155, 220)))),
                 rng.uniform(45.0, 120.0), rng.choice((T["mint"], K["white"], T["em2"])), rng.uniform(1.3, 2.2))
                for _ in range(12)])
        else:
            self._fx.pop("check", None)
            self._fx.pop("confetti", None)
        if state == "received":                                                 # 10
            self._start("inbound", 1500, bits=[
                (rng.uniform(5.0, self.height() - 5.0), i * 45 + rng.uniform(0, 25), rng.uniform(-14.0, 14.0))
                for i in range(6)])
        if state == "idle":
            self._fx.pop("inbound", None)
            self._schedule_ping(900)
        else:
            self._ping_timer.stop()
            self._fx.pop("beat", None)
        if not motion_enabled():
            self._tick()               # settles everything and stops the clock
        elif state == "syncing":
            self._kick()

    def _motion_changed(self):
        """The motion switch flipped: settle (off) or pick the clock back up (on), then repaint."""
        if not motion_enabled():
            self._tick()                   # clears effects, snaps springs, stops the clock
            self._ping_timer.stop()
        else:
            self._mouse = QPointF(self._mouse_to)
            if self.state == "syncing":
                self._kick()
        self.update()

    def _check_level(self):
        if self.state != "sent":
            return 0.0
        t = self._t("check")
        if t is None:
            return 1.0                 # drawn already, or motion off
        return _out3(_c01(t / 420.0)) if t >= 0 else 0.0

    # ---- idle heartbeat (6)

    def _in_view(self):
        win = self.window()
        return self.isVisible() and win is not None and not win.isMinimized()

    def _schedule_ping(self, ms=None):
        # The heartbeat timer runs only for a pill on screen: paintEvent arms it (Qt paints only what
        # is shown) and _ping lets it lapse once the pill is hidden or the window minimised. A timer
        # left running on pills nobody shows (a closed window waiting for the garbage collector) once
        # fired while that window was being collected and corrupted the heap (2026-12-04). No
        # showEvent / hideEvent / window event filter either: Qt calls those during teardown.
        if self.state == "idle" and motion_enabled() and _idle_ping_allowed() and self._in_view():
            self._ping_timer.start(self.PING_EVERY_MS if ms is None else ms)
        else:
            self._ping_timer.stop()

    def _ping(self):
        if self.state != "idle" or not self._in_view():
            return                     # lapses; the next paint (shown / restored) re-arms it
        self._start("beat", 1300)
        self._schedule_ping()

    # ---- pointer (2, 3, 4)

    def enterEvent(self, event):
        super().enterEvent(event)
        pos = event.position()
        self._mouse = QPointF(pos)
        self._mouse_to = QPointF(pos)
        self._aim(self._hover, 1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._aim(self._hover, 0.0)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._mouse_to = QPointF(event.position())
        if self._hover.x > 0.01 or self._hover.target > 0:
            self._kick()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            at = QPointF(event.position())
            rng = self._rng
            self._start("ripple", 700, at=at, bits=[
                (2 * math.pi * i / 8 + rng.uniform(-0.3, 0.3), rng.uniform(16.0, 34.0), rng.uniform(1.2, 2.0))
                for i in range(8)])
            self._aim(self._press, 0.93)
            self._click_extra(at)

    def _click_extra(self, at):
        """One random extra per click (CLICK_FX), never the same one twice in a row."""
        if not motion_enabled():
            return
        rng = self._rng
        name = rng.choice([n for n in self.CLICK_FX if n != self._last_click_fx])
        self._last_click_fx = name
        for other in self.CLICK_FX:
            self._fx.pop("c_" + other, None)
        w, h = float(self.width()), float(self.height())
        at = QPointF(at)
        if name == "warp":                      # speed lines: fan into lanes, shoot both ways
            self._start("c_warp", 520, at=at, side=1.0 if at.x() >= w / 2.0 else -1.0, bits=[
                (rng.uniform(-0.5, 0.5) * (h - 6.0), 1.0 if i % 2 else -1.0, rng.uniform(0.75, 1.15),
                 rng.uniform(0.0, 70.0), rng.uniform(0.8, 1.7))
                for i in range(16)])
            self._press.v -= 2.5
        elif name == "circuit":                 # twin comets from the nearest border point
            path = QPainterPath()
            rr = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            path.addRoundedRect(rr, T["r_m"], T["r_m"])
            s0 = min((i / 120.0 for i in range(120)),
                     key=lambda s: (path.pointAtPercent(s) - at).manhattanLength())
            self._start("c_circuit", 640, s0=s0)
        elif name == "signal":                  # radar rings off the dot, packets streak out
            self._start("c_signal", 680, bits=[
                (rng.uniform(-0.32, 0.32) * h, 50.0 + 38.0 * i + rng.uniform(0.0, 20.0), rng.uniform(0.85, 1.1))
                for i in range(6)])
            self._bump.v += 5.0
        elif name == "zap":                     # jittery electric arc, re-rolled ~30 times a second
            self._start("c_zap", 460, at=at, seed=rng.randrange(1 << 30))
            self._bump.v += 4.0
        else:                                   # wave
            self._start("c_wave", 300 + 18 * len(self.text()))
            self._bump.v += 8.0

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._aim(self._press, 1.0)

    # ---- painting

    def _layout(self, text, fm):
        """x of the dot's centre and of the text for `text`, the pair centred in the pill."""
        avail = self.width() - 2 * self._PAD - K["d_icon_s"] - self._GAP
        text = fm.elidedText(text, Qt.ElideRight, max(0, avail))
        width = K["d_icon_s"] + self._GAP + fm.horizontalAdvance(text)
        left = max(self._PAD, (self.width() - width) / 2.0)
        return left + K["d_icon_s"] / 2.0, left + K["d_icon_s"] + self._GAP, text

    def paintEvent(self, event):
        from PySide6.QtGui import QConicalGradient, QLinearGradient, QRadialGradient
        now = self._now()
        if not self._ping_timer.isActive() and self.state == "idle":
            self._schedule_ping(900)
        w, h = self.width(), self.height()
        cy = h / 2.0
        fm = QFontMetricsF(self.font())
        dot_new, tx_new, text_new = self._layout(self.text(), fm)
        if w != self._width_seen:
            self._width_seen = w
            self._dotx_ready = False
        if not self._dotx_ready or not motion_enabled():
            self._dotx.target = dot_new
            self._dotx.snap()
            self._dotx_ready = True
        elif abs(self._dotx.target - dot_new) > 0.01:
            self._dotx.target = dot_new
            self._kick()
        dot = QPointF(self._dotx.x, cy)
        still = not motion_enabled()   # motion off: the plain pill, nothing tied to time or the cursor

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = None if still else self._body_transform(w, h)
        if body is not None:
            p.setTransform(body)       # click extras move the whole pill: fill, border and content
        press = 1.0 if still else self._press.x
        shrink = 1.0 - (1.0 - min(press, 1.0)) * 0.5
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        r = QRectF(r.center().x() - r.width() * shrink / 2, r.center().y() - r.height() * shrink / 2,
                   r.width() * shrink, r.height() * shrink)
        radius = T["r_m"]
        shape = QPainterPath()
        shape.addRoundedRect(r, radius, radius)
        plain_shape = shape
        if not still:
            shape = self._wave_body(shape, w, cy, tx_new, fm.horizontalAdvance(text_new), len(text_new))
        hov = (1.0 if self.underMouse() else 0.0) if still else _c01(self._hover.x)
        soft, prim = _ACTION_TONES["soft"], _ACTION_TONES["primary"]

        # 1 liquid fill: soft everywhere, primary inside a circle that grows from (or drains into) the dot
        far = max(math.hypot(dot.x() - x, cy - y) for x in (0, w) for y in (0, h)) + 4.0
        fill_p = None if still else self._p("fill")
        if fill_p is not None:
            to = self._fx["fill"][2]["to"]
            reach = far * (_out3(fill_p) if to else 1.0 - _inout3(fill_p))
        else:
            reach = far * self._tone
        tone = reach / far
        p.fillPath(shape, _mix(soft[0], soft[3], hov))
        p.save()
        p.setClipPath(shape)
        if reach > 0.1:
            p.setPen(Qt.NoPen)
            p.setBrush(_mix(prim[0], prim[3], hov))
            p.drawEllipse(dot, reach, reach)
            if fill_p is not None and fill_p < 1.0:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(_qcolor(T["mint"], 0.55 * (1.0 - fill_p)), 2.5))
                p.drawEllipse(dot, reach, reach)
        if hov > 0.01 and not still:                                            # 2 spotlight
            g = QRadialGradient(self._mouse, 70.0)
            g.setColorAt(0.0, _qcolor(K["white"], 0.10 * hov))
            g.setColorAt(1.0, _qcolor(K["white"], 0.0))
            p.fillRect(self.rect(), QBrush(g))
        rip_t = None if still else self._t("ripple")
        if rip_t is not None and rip_t >= 0:                                    # 4 wave, ring, sparks
            fx = self._fx["ripple"][2]
            at, q = fx["at"], _c01(rip_t / 700.0)
            reach_r = max(math.hypot(at.x() - x, at.y() - y) for x in (0, w) for y in (0, h))
            p.setPen(Qt.NoPen)
            p.setBrush(_qcolor(K["white"], 0.20 * (1.0 - q) ** 1.5))
            wave = reach_r * _out3(_c01(q * 1.25))
            p.drawEllipse(at, wave, wave)
            q2 = _c01((rip_t - 90) / 610.0)
            if q2 > 0:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(_qcolor(T["mint"], 0.6 * (1.0 - q2)), 1.4))
                ring = reach_r * 1.1 * _out3(q2)
                p.drawEllipse(at, ring, ring)
            p.setPen(Qt.NoPen)
            for ang, dist, size in fx["bits"]:
                d = dist * _out3(q)
                p.setBrush(_qcolor(T["mint"], 0.9 * (1.0 - q)))
                p.drawEllipse(QPointF(at.x() + math.cos(ang) * d, at.y() + math.sin(ang) * d),
                              size * (1.0 - q), size * (1.0 - q))
        if not still:
            self._paint_click_fills(p, w, h, dot)
        spin = 0.0 if still else _c01(self._spin.x)
        if spin > 0.01:                                                         # 8 shimmer + packets
            band = w * 0.45
            x = -band + (w + 2 * band) * ((now / 1150.0) % 1.0)
            g = QLinearGradient(x - band / 2, 0, x + band / 2, 0)
            g.setColorAt(0.0, _qcolor(K["white"], 0.0))
            g.setColorAt(0.5, _qcolor(K["white"], 0.16 * spin))
            g.setColorAt(1.0, _qcolor(K["white"], 0.0))
            p.fillRect(self.rect(), QBrush(g))
            for i in range(6):
                u = (now / 1400.0 + i / 6.0) % 1.0
                px = -8.0 + (w + 16.0) * u
                py = 4.0 if i % 2 == 0 else h - 4.0
                p.setPen(QPen(_qcolor(K["white"], 0.45 * spin * math.sin(math.pi * u)), 1.6,
                              Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(px - 6.0, py), QPointF(px, py))
        p.restore()

        # border: tone colour, cursor glow (2), arrival flash and the light running round it (10)
        base = _mix(soft[1], prim[1], tone)
        if hov > 0.01 and not still:
            g = QRadialGradient(self._mouse, 90.0)
            g.setColorAt(0.0, _mix(base, T["mint"], 0.85 * hov))
            g.setColorAt(1.0, base)
            p.setPen(QPen(QBrush(g), 1.0))
        else:
            p.setPen(QPen(base, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(shape)
        in_t = None if still else self._t("inbound")
        if in_t is not None and in_t > 450:
            q = _c01((in_t - 450) / 1000.0)
            g = QConicalGradient(r.center(), 90.0 - 360.0 * _inout3(q))
            glow = 0.95 * math.sin(math.pi * q)
            g.setColorAt(0.0, _qcolor(T["mint"], glow))
            g.setColorAt(0.18, _qcolor(T["mint"], 0.0))
            g.setColorAt(1.0, _qcolor(T["mint"], 0.0))
            p.setPen(QPen(QBrush(g), 2.0))
            p.drawPath(shape)
            p.setPen(QPen(_qcolor(T["mint"], 0.35 * math.sin(math.pi * q)), 1.0))
            p.drawPath(shape)
        ci_t = None if still else self._t("c_circuit")
        if ci_t is not None and ci_t >= 0:                                      # click: circuit comets
            self._paint_circuit(p, shape, ci_t)
        if self.hasFocus():
            p.setPen(QPen(QColor(T["mint"]), 2.0))
            if shape is plain_shape:
                p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)
            else:
                p.drawPath(shape)      # the wave's pinched body: the ring follows it

        # content, scaled about the centre by the press spring (3)
        tx = _mix(soft[2], prim[2], tone)
        c = QPointF(w / 2.0, cy)
        p.translate(c)
        p.scale(press, press)
        p.translate(-c)
        self._paint_mark(p, dot, tone, now, still)
        self._paint_text(p, fm, tx, tx_new, text_new, cy, still)
        p.end()

    def _body_transform(self, w, h):
        """How the click extra moves the whole pill this frame, or None. Every effect jolts,
        squashes or leans the body and lets it bounce back; the result is fitted so the pill never
        leaves its own rect (the sidebar would clip it)."""
        from PySide6.QtGui import QTransform
        import random
        sx = sy = 1.0
        dx = dy = lean = 0.0
        t = self._t("c_warp")
        if t is not None and t >= 0:                   # recoil: flattens and leans like a launch
            s = t / 1000.0
            b = math.exp(-7.0 * s) * math.sin(2 * math.pi * 7.5 * s)
            side = self._fx["c_warp"][2]["side"]
            lean += 0.32 * b * side
            sy -= 0.18 * abs(b)
            sx -= 0.03 * abs(b)
            dx -= 3.0 * b * side
        t = self._t("c_circuit")
        if t is not None and t >= 0:                   # tightens while the comets run, then the impact
            q = _c01(t / 640.0)
            charge = _inout3(_c01(q / 0.6))
            hit = max(0.0, t - 0.6 * 640.0) / 1000.0
            ring = math.exp(-9.0 * hit) * math.cos(2 * math.pi * 9.0 * hit) if hit > 0 else 1.0
            sx -= 0.035 * charge * ring
            sy -= 0.10 * charge * ring
        t = self._t("c_signal")
        if t is not None and t >= 0:                   # three quick beats, recoil away from the packets
            beat = sum(math.exp(-(((t - 75.0 * k - 35.0) / 28.0) ** 2)) for k in range(3))
            sx -= 0.035 * beat
            sy -= 0.14 * beat
            dx -= 3.5 * _hump(_c01((t - 60.0) / 320.0), 0.0, 1.0)
        t = self._t("c_zap")
        if t is not None and t >= 0:                   # electric jitter, re-rolled with the arc
            fade = 1.0 - _in3(_c01(t / 460.0))
            fr = random.Random(self._fx["c_zap"][2]["seed"] * 7 + int(t // 33))
            dx += fr.uniform(-1.0, 1.0) * 2.4 * fade
            dy += fr.uniform(-1.0, 1.0) * 1.3 * fade
            lean += fr.uniform(-0.07, 0.07) * fade
            sy -= 0.08 * fr.random() * fade
        t = self._t("c_wave")
        if t is not None and t >= 0:                   # a springy kick as the wave sets off
            s = t / 1000.0
            b = math.exp(-8.0 * s) * math.sin(2 * math.pi * 6.0 * s)
            sx -= 0.03 * abs(b)                        # the squash makes room for the shove
            dx += 2.5 * b
        if sx == 1.0 and sy == 1.0 and dx == 0.0 and dy == 0.0 and lean == 0.0:
            return None
        cx, cy = w / 2.0, h / 2.0
        tr = QTransform()
        tr.translate(cx + dx, cy + dy)
        tr.shear(lean, 0.0)
        tr.scale(sx, sy)
        tr.translate(-cx, -cy)
        room = QRectF(0.0, 0.0, w, h)
        box = tr.mapRect(QRectF(0.0, 0.0, w, h))
        f = min(1.0, room.width() / box.width(), room.height() / box.height())
        fit = QTransform().translate(cx, cy).scale(f, f).translate(-cx, -cy)
        box = (tr * fit).mapRect(QRectF(0.0, 0.0, w, h))
        shift_x = max(0.0, room.left() - box.left()) - max(0.0, box.right() - room.right())
        shift_y = max(0.0, room.top() - box.top()) - max(0.0, box.bottom() - room.bottom())
        return tr * fit * QTransform.fromTranslate(shift_x, shift_y)

    def _wave_body(self, shape, w, cy, x_text, text_w, n):
        """wave: the pill pinches into a tube and a bulge runs along it under the letter crest,
        like a packet pushed through the line. Other effects: the shape unchanged."""
        t = self._t("c_wave")
        if t is None or t < 0:
            return shape
        total = self._fx["c_wave"][1]
        env = _out3(_c01(t / 90.0)) * (1.0 - _inout3(_c01((t - (total - 140.0)) / 140.0)))
        if env <= 0.0:
            return shape
        crest = x_text + text_w * (t - 110.0) / (18.0 * max(1, n))
        squeeze = 0.30 * env
        pts = []
        for i in range(220):
            pt = shape.pointAtPercent(i / 220.0)
            g = math.exp(-(((pt.x() - crest) / 18.0) ** 2))
            pts.append(QPointF(pt.x(), cy + (pt.y() - cy) * (1.0 - squeeze * (1.0 - g))))
        out = QPainterPath()
        out.addPolygon(QPolygonF(pts))
        out.closeSubpath()
        return out

    @staticmethod
    def _glow_dot(p, at, radius, colour, alpha):
        """A soft round glow: bright core fading to nothing at `radius`."""
        from PySide6.QtGui import QRadialGradient
        if alpha <= 0.0 or radius <= 0.0:
            return
        g = QRadialGradient(at, radius)
        g.setColorAt(0.0, _qcolor(colour, alpha))
        g.setColorAt(0.35, _qcolor(colour, alpha * 0.45))
        g.setColorAt(1.0, _qcolor(colour, 0.0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(at, radius, radius)

    @staticmethod
    def _streak(p, tail, head, colour, alpha, width):
        """A motion-blurred line: clear at the tail, `colour` at the head, white-hot tip."""
        from PySide6.QtGui import QLinearGradient
        if alpha <= 0.0 or (head - tail).manhattanLength() < 0.5:
            return
        g = QLinearGradient(tail, head)
        g.setColorAt(0.0, _qcolor(colour, 0.0))
        g.setColorAt(0.75, _qcolor(colour, alpha * 0.8))
        g.setColorAt(1.0, _qcolor(K["white"], alpha))
        p.setPen(QPen(QBrush(g), width, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(tail, head)

    def _paint_click_fills(self, p, w, h, dot):
        """The click extras drawn inside the pill (already clipped to its shape), under the content."""
        cy = h / 2.0
        t = self._t("c_warp")
        if t is not None and t >= 0:                                            # warp: speed lines
            fx = self._fx["c_warp"][2]
            at = fx["at"]
            q0 = _c01(t / 170.0)
            self._glow_dot(p, at, 6.0 + 22.0 * _out3(q0), K["white"], 0.6 * (1.0 - q0))
            for lane, side, reach, delay, thick in fx["bits"]:
                q = _c01((t - delay) / 430.0)
                if not 0.0 < q < 1.0:
                    continue
                edge = (w + 24.0 - at.x()) if side > 0 else (at.x() + 24.0)
                span = edge * reach
                y = at.y() + (cy + lane - at.y()) * _out3(_c01(q * 3.0))
                head = QPointF(at.x() + side * span * _outexpo(q), y)
                tail = QPointF(at.x() + side * span * _outexpo(max(0.0, q - 0.11)), y)
                self._streak(p, tail, head, T["mint"], (1.0 - q) ** 1.4, thick * (1.0 - 0.4 * q))
        t = self._t("c_signal")
        if t is not None and t >= 0:                                            # signal: rings + packets
            for k in range(3):
                u = _c01((t - 75 * k) / 380.0)
                if 0.0 < u < 1.0:
                    rad = self._DOT / 2.0 + h * 0.95 * _outexpo(u)
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QPen(_qcolor(T["mint"] if k % 2 == 0 else K["white"], 0.9 * (1.0 - u) ** 1.6),
                                  0.5 + 2.0 * (1.0 - u)))
                    p.drawEllipse(dot, rad, rad)
            self._glow_dot(p, dot, 14.0, T["mint"], 0.55 * (1.0 - _c01(t / 260.0)))
            x0 = dot.x() + 6.0
            for lane, delay, speed in self._fx["c_signal"][2]["bits"]:
                u = _c01((t - delay) / (400.0 / speed))
                if not 0.0 < u < 1.0:
                    continue
                travel = w + 16.0 - x0
                y = cy + lane * _out3(_c01(u * 2.5))
                head = QPointF(x0 + travel * u ** 1.7, y)
                tail = QPointF(x0 + travel * max(0.0, u - 0.17) ** 1.7, y)
                a = math.sin(math.pi * u) ** 0.5
                self._streak(p, tail, head, T["mint"], a, 1.5)
                self._glow_dot(p, head, 3.2, K["white"], 0.9 * a)
        t = self._t("c_zap")
        if t is not None and t >= 0:                                            # zap: electric arc
            self._paint_zap(p, w, h, t)

    def _paint_zap(self, p, w, h, t):
        import random
        fx = self._fx["c_zap"][2]
        at, cy = fx["at"], h / 2.0
        q = _c01(t / 460.0)
        reach = _outexpo(_c01(q / 0.3))
        fade = 1.0 - _in3(_c01((q - 0.35) / 0.65))
        fr = random.Random(fx["seed"] + int(t // 33))                           # ~30 re-rolls a second
        flick = 0.6 + 0.4 * fr.random()
        self._glow_dot(p, at, 9.0 + 6.0 * fr.random(), K["white"], 0.75 * fade)
        for edge in (3.0, w - 3.0):
            end_x = at.x() + (edge - at.x()) * reach
            n = max(2, int(abs(end_x - at.x()) / 7.0))
            pts = []
            for i in range(n + 1):
                f = i / n
                jitter = fr.uniform(-1.0, 1.0) * h * 0.3 * math.sin(math.pi * f)
                pts.append(QPointF(at.x() + (end_x - at.x()) * f, at.y() + (cy - at.y()) * f + jitter))
            line = QPolygonF(pts)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_qcolor(T["mint"], 0.3 * fade * flick), 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline(line)
            p.setPen(QPen(_qcolor(K["white"], 0.95 * fade * flick), 1.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline(line)
            if n >= 4:                                                          # a short fork
                k = fr.randrange(1, n - 2)
                a = pts[k]
                b = QPointF(a.x() + (pts[k + 1].x() - a.x()) * 1.2, a.y() + fr.choice((-1.0, 1.0)) * h * 0.28)
                p.setPen(QPen(_qcolor(K["white"], 0.6 * fade * flick), 0.9, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(a, b)
            if reach > 0.97:
                self._glow_dot(p, pts[-1], 7.0, T["mint"], 0.8 * fade * flick)

    def _paint_circuit(self, p, shape, t):
        """Twin comets run round the border in opposite ways and collide on the far side."""
        s0 = self._fx["c_circuit"][2]["s0"]
        q = _c01(t / 640.0)
        border = shape
        inset = 3.0                                    # a rail just inside the border, never clipped
        box = shape.boundingRect().adjusted(inset, inset, -inset, -inset)
        shape = QPainterPath()
        shape.addRoundedRect(box, max(1.0, T["r_m"] - inset), max(1.0, T["r_m"] - inset))
        lap = lambda qq: _inout3(_c01(qq / 0.62))
        vis = 1.0 - _c01((q - 0.6) / 0.1)
        if vis > 0.0:
            for direction, colour in ((1.0, T["info"]), (-1.0, T["purple"])):
                pts = []
                for k in range(18):                    # samples back in time: a longer trail at speed
                    e = lap(q - k * 0.010)
                    pts.append(shape.pointAtPercent((s0 + direction * 0.5 * e) % 1.0))
                    if e <= 0.0:
                        break
                self._glow_dot(p, pts[0], 10.0, colour, 0.85 * vis)
                for k in range(len(pts) - 1):
                    fade = (1.0 - k / 18.0) ** 1.5 * vis
                    width = 3.2 * (1.0 - k / 20.0)
                    p.setPen(QPen(_qcolor(colour, 0.45 * fade), width + 2.5, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(pts[k], pts[k + 1])
                    c = _mix(K["white"], colour, min(1.0, k / 5.0))
                    c.setAlphaF(fade)
                    p.setPen(QPen(c, width, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(pts[k], pts[k + 1])
                self._glow_dot(p, pts[0], 4.0, K["white"], vis)
        u = _c01((q - 0.58) / 0.42)
        if 0.0 < u < 1.0:                                                       # the collision
            m = shape.pointAtPercent((s0 + 0.5) % 1.0)
            self._glow_dot(p, m, 6.0 + 26.0 * _out3(u), K["white"], 0.95 * (1.0 - u) ** 1.3)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_qcolor(T["mint"], 0.8 * (1.0 - u)), 1.4))
            rad = 4.0 + 30.0 * _outexpo(u)
            p.drawEllipse(m, rad, rad)
            p.setPen(QPen(_qcolor(T["mint"], 0.5 * math.sin(math.pi * u)), 1.0))
            p.drawPath(border)

    def _paint_text(self, p, fm, tx, x_new, text_new, cy, still=False):
        base = cy + (fm.ascent() - fm.descent()) / 2.0
        p.setFont(self.font())
        t = None if still else self._t("text")
        if t is None or not self._old_text:
            wave_t = None if still else self._t("c_wave")
            if wave_t is None or wave_t < 0:
                p.setPen(tx)
                p.drawText(QPointF(x_new, base), text_new)
                return
            n = max(1, len(text_new))                                           # click: fast letter wave
            text_w = fm.horizontalAdvance(text_new)
            run = (wave_t - 110.0) / (18.0 * n)                                 # where the crest is, 0..1
            if -0.2 < run < 1.25:                                               # light streak races under it
                hx = x_new + text_w * max(-0.15, min(run, 1.0)) + 6.0
                a = 1.0 - _c01((run - 1.0) / 0.25)
                self._streak(p, QPointF(hx - 42.0, base + 2.5), QPointF(hx, base + 2.5), T["mint"], 0.9 * a, 1.4)
                self._glow_dot(p, QPointF(hx, base + 2.5), 5.0, K["white"], 0.7 * a)
            for i, ch in enumerate(text_new):
                qi = _c01((wave_t - 18 * i) / 220.0)
                lift = math.sin(math.pi * qi) if 0.0 < qi < 1.0 else 0.0
                p.setPen(_mix(tx, K["white"], 0.85 * lift))
                p.drawText(QPointF(x_new + fm.horizontalAdvance(text_new[:i]), base - 3.5 * lift), ch)
            return
        _d, x_old, text_old = self._layout(self._old_text, fm)
        for i, ch in enumerate(text_old):                                       # 5 old letters drop away
            q = _c01((t - 10 * i) / 200.0)
            if q >= 1.0:
                continue
            p.setPen(_qcolor(tx.name(), tx.alphaF() * (1.0 - q)))
            p.drawText(QPointF(x_old + fm.horizontalAdvance(text_old[:i]), base - 8.0 * _in3(q)), ch)
        for i, ch in enumerate(text_new):                                       # new ones rise in, bounce
            q = _c01((t - 70 - 16 * i) / 300.0)
            if q <= 0.0:
                continue
            p.setPen(_qcolor(tx.name(), tx.alphaF() * _c01(q * 1.8)))
            p.drawText(QPointF(x_new + fm.horizontalAdvance(text_new[:i]), base + 9.0 * (1.0 - _back(q))), ch)

    def _paint_mark(self, p, c, tone, now, still=False):
        dot_col = _mix(T["em2"], K["white"], tone)
        check = (1.0 if self.state == "sent" else 0.0) if still else self._check_level()
        spin = 0.0 if still else _c01(self._spin.x)
        bump = 1.0 if still else self._bump.x
        beat_p = None if still else self._p("beat")
        if beat_p is not None and self._t("beat") >= 0:                         # 6 heartbeat
            bump *= 1.0 + 0.38 * _hump(beat_p, 0.0, 0.14) + 0.26 * _hump(beat_p, 0.2, 0.36)
            for start in (0.0, 0.2):
                u = _c01((beat_p - start) / 0.75)
                if 0.0 < u < 1.0:
                    rr = self._DOT / 2.0 + 10.0 * _out3(u)
                    p.setPen(QPen(_qcolor(dot_col.name(), 0.75 * (1.0 - u) ** 1.5), 1.4))
                    p.setBrush(Qt.NoBrush)
                    p.drawEllipse(c, rr, rr)
        in_t = None if still else self._t("inbound")
        if in_t is not None and in_t >= 0:                                      # 10 packets fly into the dot
            p.setPen(Qt.NoPen)
            sx = self.width() - 10.0
            for y0, delay, bend in self._fx["inbound"][2]["bits"]:
                for lag, alpha in ((0.0, 0.95), (0.07, 0.45), (0.14, 0.2)):
                    q = _c01((in_t - delay) / 520.0 - lag)
                    if not 0.0 < q < 1.0:
                        continue
                    e = _in3(q)
                    mx, my = (sx + c.x()) / 2.0, (y0 + c.y()) / 2.0 + bend
                    x = (1 - e) ** 2 * sx + 2 * (1 - e) * e * mx + e * e * c.x()
                    y = (1 - e) ** 2 * y0 + 2 * (1 - e) * e * my + e * e * c.y()
                    p.setBrush(_qcolor(T["mint"], alpha * math.sin(math.pi * q)))
                    p.drawEllipse(QPointF(x, y), 1.7, 1.7)
            u = _c01((in_t - 300) / 450.0)
            if 0.0 < u < 1.0:
                ir = 12.0 - 8.0 * _inout3(u)
                p.setPen(QPen(_qcolor(T["mint"], 0.8 * math.sin(math.pi * u)), 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(c, ir, ir)
        p.setPen(Qt.NoPen)
        dot_r = (self._DOT / 2.0) * (1.0 - 0.45 * spin) * (1.0 - check) * max(bump, 0.0)
        if dot_r > 0.05:
            p.setBrush(_qcolor(dot_col.name(), _DOT_TONES["ok"][1] * (1.0 - check)))
            hr = dot_r + 3.0 * (1.0 - spin)
            p.drawEllipse(c, hr, hr)
            p.setBrush(dot_col)
            p.drawEllipse(c, dot_r, dot_r)
        if spin > 0.01:                                                         # 7 comet, eased laps
            rev = now / 950.0
            head = (math.floor(rev) + _inout3(rev % 1.0)) * 2 * math.pi
            for j in range(9):
                a = head - j * 0.28
                fade = (1.0 - j / 9.0) ** 1.5
                p.setBrush(_qcolor(dot_col.name(), spin * fade))
                p.drawEllipse(QPointF(c.x() + 6.2 * math.cos(a), c.y() - 6.2 * math.sin(a)),
                              1.7 * (1.0 - j / 12.0), 1.7 * (1.0 - j / 12.0))
        if check > 0.0:                                                         # 9 checkmark + pop
            k = 1.0 if still else max(self._bump.x, 0.0)
            pts = [QPointF(c.x() + x * k, c.y() + y * k) for x, y in ((-4.0, 0.2), (-1.2, 3.0), (4.2, -3.2))]
            l1 = math.hypot(pts[1].x() - pts[0].x(), pts[1].y() - pts[0].y())
            l2 = math.hypot(pts[2].x() - pts[1].x(), pts[2].y() - pts[1].y())
            drawn = check * (l1 + l2)
            line = [pts[0]]
            if drawn <= l1:
                line.append(pts[0] + (pts[1] - pts[0]) * (drawn / l1))
            else:
                line += [pts[1], pts[1] + (pts[2] - pts[1]) * ((drawn - l1) / l2)]
            p.setPen(QPen(QColor(K["white"]), 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline(QPolygonF(line))
            p.setPen(Qt.NoPen)
        conf_t = None if still else self._t("confetti")
        if conf_t is not None and conf_t >= 0:                                  # 9 confetti
            s = conf_t / 1000.0
            q = _c01(conf_t / 950.0)
            for ang, speed, colour, size in self._fx["confetti"][2]["bits"]:
                x = c.x() + math.cos(ang) * speed * s
                y = c.y() + math.sin(ang) * speed * s * 0.55 + 0.5 * 60.0 * s * s
                p.setBrush(_qcolor(colour, (1.0 - q) ** 1.2))
                p.drawEllipse(QPointF(x, y), size * (1.0 - 0.5 * q), size * (1.0 - 0.5 * q))


# ---------------------------------------------------------------- Pill and Tag

class _ElideLabel(QLabel):
    """Keeps the full text; paints it elided when squeezed and then shows it as the tooltip."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def minimumSizeHint(self):
        fm = QFontMetrics(self.font())
        m = self.contentsMargins()
        return QSize(fm.horizontalAdvance("…") + m.left() + m.right() + 2, super().minimumSizeHint().height())

    def is_elided(self):
        return QFontMetrics(self.font()).horizontalAdvance(self.text()) > self.contentsRect().width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_tip()

    def setText(self, text):
        super().setText(text)
        self._sync_tip()

    def _sync_tip(self):
        owner = self.parentWidget() if isinstance(self.parentWidget(), Pill) else self
        owner.setToolTip(self.text() if self.is_elided() else "")

    def paintEvent(self, event):
        QFrame.paintEvent(self, event)      # stylesheet box (background, border); text below
        p = QPainter(self)
        p.setPen(self.palette().color(QPalette.WindowText))
        p.setFont(self.font())
        r = self.contentsRect()
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(self.font()).elidedText(self.text(), Qt.ElideRight, r.width()))
        p.end()


# tone: (background, text, border)
_PILL_TONES = {
    "neutral": (T["hover"], K["pill_tx"], "transparent"),
    "emerald": (T["emdeep"], T["mint"], T["emline"]),
    "amber": (T["warndim"], T["warn"], "transparent"),
    "red": (T["dangerdim"], K["red_tx"], "transparent"),
    "blue": (T["infodim"], K["blue_tx"], "transparent"),
    "purple": (T["purpledim"], T["purple"], "transparent"),
    "orange": (K["orangedim"], K["orange"], "transparent"),
}
_PILL_DOT = {"emerald": "ok", "amber": "warn", "red": "bad", "blue": "info"}


@lru_cache(maxsize=None)
def _pill_qss(tone):
    bg, tx, bd = _PILL_TONES[tone]
    radius = K["h_pill"] // 2
    return (
        f"QFrame#KitPill {{ background: {bg}; border: 1px solid {bd}; border-radius: {radius}px; }}"
        f"QLabel {{ background: transparent; border: none; color: {tx};"
        f" font-size: {T['f_xs']}px; font-weight: 600; }}"
    )


class Pill(QFrame):
    TONES = tuple(_PILL_TONES)

    def __init__(self, text, tone="neutral", parent=None, *, dot=False):
        super().__init__(parent)
        self.setObjectName("KitPill")
        self.setFixedHeight(K["h_pill"])
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 0, 9, 0)
        lay.setSpacing(6)
        self.dot = StatusDot(_PILL_DOT.get(tone, "off"), self) if dot else None
        if self.dot:
            lay.addWidget(self.dot)
        self.label = _ElideLabel(text, self)
        lay.addWidget(self.label)
        self.tone = None
        self.set_tone(tone)

    def text(self):
        return self.label.text()

    def set_text(self, text):
        self.label.setText(text)
        self.updateGeometry()

    def set_tone(self, tone):
        if tone not in _PILL_TONES:
            raise ValueError(f"unknown Pill tone: {tone}")
        self.tone = tone
        self.setStyleSheet(_pill_qss(tone))
        if self.dot:
            self.dot.set_tone(_PILL_DOT.get(tone, "off"))

    @property
    def full_text(self):
        return self.label.text()


# tone: (background, text, border)
_TAG_TONES = {
    "neutral": (K["tag_bg"], K["pill_tx"], K["tag_line"]),
    "emerald": (T["emdeep"], T["mint"], T["emline"]),
    "amber": (T["warndim"], T["warn"], T["warnline"]),
    "red": (T["dangerdim"], K["red_tx"], K["tag_r_line"]),
    "blue": (T["infodim"], K["blue_tx"], T["infoline"]),
}


@lru_cache(maxsize=None)
def _tag_qss(tone):
    bg, tx, bd = _TAG_TONES[tone]
    return (
        f"QLabel {{ background: {bg}; border: 1px solid {bd}; border-radius: {K['r_xs']}px;"
        f" color: {tx}; font-family: \"{_MONO}\"; font-size: {T['f_xs']}px; font-weight: 600;"
        f" padding: 0 7px; }}"
    )


class Tag(_ElideLabel):
    TONES = tuple(_TAG_TONES)

    def __init__(self, text, tone="neutral", parent=None):
        super().__init__(text, parent)
        self.setFixedHeight(K["h_tag"])
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.tone = None
        self.set_tone(tone)

    def set_tone(self, tone):
        if tone not in _TAG_TONES:
            raise ValueError(f"unknown Tag tone: {tone}")
        self.tone = tone
        self.setStyleSheet(_tag_qss(tone))

    @property
    def full_text(self):
        return self.text()


# ---------------------------------------------------------------- inputs

def _field_qss(widget, extra=""):
    """Panel background, 1 px border, mint edge on focus; shared by Input, Select and TextArea."""
    pad = K["pad_inp"]
    return (
        f"{widget} {{ background: {T['panel']}; border: 1px solid {K['inp_line']};"
        f" border-radius: {T['r_m']}px; color: {T['text']}; font-size: {T['f_m']}px;"
        f" selection-background-color: {T['emline']}; selection-color: {T['text']};"
        f" padding: 0 {pad}px; {extra} }}"
        f"{widget}:focus {{ border: 1px solid {T['mint']}; }}"
        f"{widget}:disabled {{ background: {_rgba(T['panel'], _DISABLED_ALPHA)};"
        f" border-color: {_rgba(K['inp_line'], _DISABLED_ALPHA)}; color: {_rgba(T['text'], _DISABLED_ALPHA)}; }}"
    )


def _placeholder_palette(widget):
    pal = widget.palette()
    pal.setColor(QPalette.PlaceholderText, QColor(K["inp_ph"]))
    widget.setPalette(pal)


class FieldLabel(QLabel):
    """Small upper-case label above a field. required=True adds a red asterisk; for_widget makes
    it the buddy, so a screen reader reads it with the field. label_text is the plain text."""

    def __init__(self, text, parent=None, *, required=False, for_widget=None):
        super().__init__(parent)
        self.label_text = text
        self.required = required
        font = QFont(self.font())
        font.setPixelSize(T["f_xs"])
        self.setFont(font)
        self.setStyleSheet(f"QLabel {{ color: {T['muted']}; background: transparent; margin-bottom: 4px; }}")
        if required:
            from html import escape
            self.setTextFormat(Qt.RichText)
            self.setText(f"{escape(text)} <span style=\"color:{T['dangertx']}\">*</span>")
        else:
            self.setTextFormat(Qt.PlainText)
            self.setText(text)
        if for_widget is not None:
            self.setBuddy(for_widget)


class Caption(QLabel):
    """A plain muted 12 px line (the mockup's .lab-less captions such as "Sort"); not a field label."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setStyleSheet(f"QLabel {{ color: {T['muted']}; font-size: {T['f_s']}px; background: transparent; }}")


class Avatar(QLabel):
    """The editor's initials square (the mockup's .mc .ed-hd .av): emdim, mint 15 px bold, radius 10."""

    def __init__(self, text="+", parent=None):
        super().__init__(text, parent)
        self.setFixedSize(K["d_avatar_ed"], K["d_avatar_ed"])
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            f"QLabel {{ background: {T['emdim']}; color: {T['mint']}; border-radius: {K['r_avatar_ed']}px;"
            f" font-size: {K['f_avatar_ed']}px; font-weight: 700; }}")


class Input(QLineEdit):
    """Single-line field. icon: leading "mdi.*" name. add_trailing(widget) puts a small IconButton
    (eye, copy ...) inside the right edge and keeps the text clear of it. Everything else is
    QLineEdit (text, setEchoMode, textChanged, returnPressed, setPlaceholderText)."""

    def __init__(self, parent=None, *, placeholder="", icon=None):
        super().__init__(parent)
        self.setFixedHeight(T["h_inp"])
        self.setStyleSheet(_field_qss("QLineEdit"))
        _placeholder_palette(self)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self._icon_spec = icon
        self._icon_label = None
        self._tail = None
        if icon is not None:
            self._icon_label = QLabel(self)
            self._icon_label.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._icon_label.setStyleSheet("background: transparent; border: none;")
            self._icon_label.setFixedSize(K["d_icon"], K["d_icon"])
            self._paint_icon()
        self._relayout()

    def has_icon(self):
        return self._icon_label is not None

    def add_trailing(self, widget):
        if self._tail is None:
            self._tail = QWidget(self)
            self._tail.setStyleSheet("background: transparent;")
            lay = QHBoxLayout(self._tail)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(2)
        self._tail.layout().addWidget(widget)
        self._tail.show()
        self._relayout()
        return widget

    def _paint_icon(self):
        icon = _icon(self._icon_spec, K["inp_icon"])
        if icon is not None:
            mode = QIcon.Normal if self.isEnabled() else QIcon.Disabled
            self._icon_label.setPixmap(icon.pixmap(K["d_icon"], K["d_icon"], mode))

    def _relayout(self):
        left = K["pad_inp_icon"] - K["pad_inp"] if self._icon_label is not None else 0
        right = 0
        if self._tail is not None:
            self._tail.adjustSize()
            right = max(0, self._tail.width() + 6 - K["pad_inp"])
        self.setTextMargins(left, 0, right, 0)
        self._place()

    def _place(self):
        if self._icon_label is not None:
            self._icon_label.move(11, (self.height() - K["d_icon"]) // 2)
        if self._tail is not None:
            self._tail.move(self.width() - self._tail.width() - 6, (self.height() - self._tail.height()) // 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange and self._icon_label is not None:
            self._paint_icon()


class Select(_ReasonMixin, QComboBox):
    """Drop-down list (QComboBox: addItem, currentIndex, currentIndexChanged, currentData). The
    mouse wheel only changes the value while the list has focus, so scrolling a page never edits."""

    def __init__(self, parent=None, items=()):
        super().__init__(parent)
        self.setFixedHeight(T["h_inp"])
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            _field_qss("QComboBox", "padding-right: 30px;")
            + "QComboBox::drop-down { border: none; width: 0px; }"
            + "QComboBox::down-arrow { image: none; width: 0px; }"
            + f"QComboBox QAbstractItemView {{ background: {T['raise']}; border: 1px solid {T['line2']};"
              f" color: {T['text']}; outline: none; padding: 2px; selection-background-color: {T['emdim']};"
              f" selection-color: {T['text']}; }}"
        )
        if items:
            self.addItems(list(items))

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(_qcolor(K["inp_arrow"], 1.0 if self.isEnabled() else _DISABLED_ALPHA), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        x, y = self.width() - 14.5, self.height() / 2
        p.drawPolyline([QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5)])
        p.end()


class TextArea(QPlainTextEdit):
    """Multi-line field; rows sets the visible height (it still scrolls). Plain text only."""

    def __init__(self, parent=None, *, rows=3, placeholder=""):
        super().__init__(parent)
        self.setStyleSheet(_field_qss("QPlainTextEdit", "padding: 8px 12px;"))
        _placeholder_palette(self)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.set_rows(rows)

    def set_rows(self, rows):
        fm = QFontMetrics(self.font())
        self.setMinimumHeight(round(fm.lineSpacing() * 1.5 * max(1, rows)) + 20)
        self.updateGeometry()

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.minimumHeight())


class Stepper(_ReasonMixin, QFrame):
    """− value +. One focus stop; Up / Right add step, Down / Left subtract, Home / End jump to the
    limits. unit is shown after the number ("30 s"). valueChanged(int) fires only on a change."""

    valueChanged = Signal(int)

    def __init__(self, parent=None, *, value=0, minimum=0, maximum=100, step=1, unit=""):
        super().__init__(parent)
        self.setObjectName("KitStepper")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(T["h_inp"])
        self._min, self._max, self._step, self._unit = minimum, maximum, step, unit
        self._value = max(minimum, min(maximum, value))
        self.setStyleSheet(
            f"QFrame#KitStepper {{ background: {T['panel']}; border: 1px solid {K['inp_line']};"
            f" border-radius: {T['r_m']}px; }}"
            f"QFrame#KitStepper:focus {{ border-color: {T['mint']}; }}"
            f"QFrame#KitStepper:disabled {{ background: {_rgba(T['panel'], _DISABLED_ALPHA)};"
            f" border-color: {_rgba(K['inp_line'], _DISABLED_ALPHA)}; }}"
            f"QToolButton {{ background: transparent; border: none; color: {T['text2']};"
            f" font-size: {T['f_xl']}px; }}"
            f"QToolButton:hover {{ color: {T['mint']}; }}"
            f"QToolButton:disabled {{ color: {_rgba(T['text2'], _DISABLED_ALPHA)}; }}"
            f"QLabel {{ background: transparent; color: {T['text']}; font-size: {T['f_m']}px; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(1, 0, 1, 0)
        lay.setSpacing(0)
        self.minus = self._button("−", "Decrease", -1)
        self.plus = self._button("+", "Increase", 1)
        self._label = QLabel(self)
        self._label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.minus)
        lay.addWidget(self._label, 1)
        lay.addWidget(self.plus)
        self._refresh()

    def _button(self, text, tip, sign):
        b = QToolButton(self)
        b.setText(text)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setFocusPolicy(Qt.NoFocus)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(K["w_stepper_btn"], T["h_inp"] - 2)
        b.clicked.connect(lambda: self._nudge(sign, focus=True))
        return b

    def value(self):
        return self._value

    def minimum(self):
        return self._min

    def maximum(self):
        return self._max

    def setValue(self, value):
        value = max(self._min, min(self._max, int(value)))
        if value == self._value:
            return
        self._value = value
        self._refresh()
        self.valueChanged.emit(value)

    def text(self):
        return f"{self._value}{self._unit}"

    def _nudge(self, sign, focus=False):
        if focus:
            self.setFocus(Qt.MouseFocusReason)
        self.setValue(self._value + sign * self._step)

    def _refresh(self):
        self._label.setText(self.text())
        self.minus.setEnabled(self.isEnabled() and self._value > self._min)
        self.plus.setEnabled(self.isEnabled() and self._value < self._max)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange:
            self._refresh()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Right):
            self._nudge(1)
        elif key in (Qt.Key_Down, Qt.Key_Left):
            self._nudge(-1)
        elif key == Qt.Key_Home:
            self.setValue(self._min)
        elif key == Qt.Key_End:
            self.setValue(self._max)
        else:
            super().keyPressEvent(event)


class Checkbox(_ReasonMixin, QCheckBox):
    """Square tick box with a label, for lists and tables only (a setting that applies at once is
    a Switch). Text elides when squeezed and then becomes the tooltip. Space toggles."""

    _GAP = 8
    _own_tip = ""

    def __init__(self, text="", parent=None, *, checked=False):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setChecked(checked)

    def setToolTip(self, tip):
        self._own_tip = tip
        super().setToolTip(tip)

    def set_disabled_reason(self, reason):
        super().set_disabled_reason(reason)
        self._sync_tip()

    def _text_width(self):
        return max(0, self.width() - K["d_cb"] - self._GAP) if self.text() else 0

    def is_elided(self):
        return bool(self.text()) and QFontMetrics(self.font()).horizontalAdvance(self.text()) > self._text_width()

    def _sync_tip(self):
        if self.disabled_reason is None:
            QCheckBox.setToolTip(self, self._own_tip or (self.text() if self.is_elided() else ""))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_tip()

    def setText(self, text):
        super().setText(text)
        self._sync_tip()

    def sizeHint(self):
        fm = QFontMetrics(self.font())
        w = K["d_cb"] + (self._GAP + fm.horizontalAdvance(self.text()) if self.text() else 0)
        return QSize(w, max(K["d_cb"], fm.height()) + 4)

    def minimumSizeHint(self):
        fm = QFontMetrics(self.font())
        return QSize(K["d_cb"] + (self._GAP + fm.horizontalAdvance("…") if self.text() else 0), self.sizeHint().height())

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        d = K["d_cb"]
        on, enabled = self.isChecked(), self.isEnabled()
        alpha = 1.0 if enabled else _DISABLED_ALPHA
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(0.5, (self.height() - d) / 2 + 0.5, d - 1, d - 1)
        edge = T["mint"] if self.hasFocus() else (T["em2"] if on else T["line3"])
        p.setBrush(_qcolor(T["em"] if on else K["btn_bg"], alpha))
        p.setPen(QPen(_qcolor(edge, alpha), 2 if self.hasFocus() else 1))
        p.drawRoundedRect(box, K["r_cb"], K["r_cb"])
        if on:
            pen = QPen(_qcolor(K["white"], alpha), 1.8)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            x, y = box.x(), box.y()
            p.drawPolyline([QPointF(x + 4, y + 8), QPointF(x + 6.8, y + 10.8), QPointF(x + 11.5, y + 5)])
        if self.text():
            p.setFont(self.font())
            p.setPen(_qcolor(T["text2"], alpha))
            r = QRectF(d + self._GAP, 0, self._text_width(), self.height())
            p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(self.font()).elidedText(self.text(), Qt.ElideRight, int(r.width())))
        p.end()


class Switch(_ReasonMixin, QAbstractButton):
    """On / off setting that applies at once (the sidebar's ToggleSwitch, promoted). Checkable
    QAbstractButton: toggled(bool), isChecked(), setChecked(). Space or Enter flips it; the thumb
    jumps with no animation. Give it a tooltip or accessible name: it has no text of its own."""

    def __init__(self, parent=None, *, checked=False, tooltip=""):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(K["w_sw"], K["h_sw"])
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setChecked(checked)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.isAutoRepeat():
            self.click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        on = self.isChecked()
        alpha = 1.0 if self.isEnabled() else _DISABLED_ALPHA
        h = self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        edge = T["mint"] if self.hasFocus() else (T["em2"] if on else K["sw_off_line"])
        p.setBrush(_qcolor(T["em"] if on else K["sw_off"], alpha))
        p.setPen(QPen(_qcolor(edge, alpha), 2 if self.hasFocus() else 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, h - 1), h / 2, h / 2)
        thumb = h - 6
        x = self.width() - thumb - 3 if on else 3
        p.setPen(Qt.NoPen)
        p.setBrush(_qcolor(K["white"] if on else K["sw_thumb"], alpha))
        p.drawEllipse(QRectF(x, 3, thumb, thumb))
        p.end()


# ---------------------------------------------------------------- containers

class SectionLabel(QLabel):
    """The theme's SectionLabel (QSS class "SectionLabel"), upper-cased here because Qt ignores
    text-transform. Unboxed; for grouping a page into sections, not for a Card title."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setProperty("class", "SectionLabel")
        font = QFont(self.font())
        font.setCapitalization(QFont.AllUppercase)
        self.setFont(font)


# edge: (background, border, title colour)
_CARD_EDGES = {
    None: (T["card"], T["line"], T["muted"]),
    "danger": (K["card_danger_bg"], K["card_danger_line"], T["dangertx"]),
    "em": (T["card"], T["emline"], T["mint"]),
}


@lru_cache(maxsize=None)
def _card_qss(edge):
    bg, bd, title = _CARD_EDGES[edge]
    return (
        f"QFrame#KitCard {{ background: {bg}; border: 1px solid {bd}; border-radius: {T['r_l']}px; }}"
        f"QWidget#KitCardHead, QWidget#KitCardBody {{ background: transparent; }}"
        # the app theme paints every plain widget; a caller's QLabel in the body sits on the card
        f"QWidget#KitCardBody > QLabel {{ background: transparent; }}"
        f"QLabel#KitCardTitle {{ color: {title}; background: transparent; border: none;"
        f" font-size: {T['f_xs']}px; font-weight: 600; }}"
    )


class Card(QFrame):
    EDGES = tuple(_CARD_EDGES)

    def __init__(self, title="", parent=None, *, edge=None):
        super().__init__(parent)
        self.setObjectName("KitCard")
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)
        self._header = None
        self._body = None
        self.title_label = None
        self.edge = None
        self.set_edge(edge)
        if title:
            self.set_title(title)

    def _ensure_header(self):
        if self._header is None:
            self._header = QWidget(self)
            self._header.setObjectName("KitCardHead")
            lay = QHBoxLayout(self._header)
            lay.setContentsMargins(T["s_4"], T["s_3"], T["s_4"], 0)
            lay.setSpacing(T["s_3"])
            self.title_label = _ElideLabel("", self._header)
            self.title_label.setObjectName("KitCardTitle")
            font = QFont(self.title_label.font())
            font.setCapitalization(QFont.AllUppercase)
            font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
            self.title_label.setFont(font)
            self.title_label.setMinimumHeight(K["h_card_head"])
            lay.addWidget(self.title_label)
            lay.addStretch(1)
            self._outer.insertWidget(0, self._header)
        return self._header

    def set_title(self, title):
        self._ensure_header()
        self.title_label.setText(title)

    def title(self):
        return self.title_label.text() if self.title_label else ""

    def set_edge(self, edge):
        if edge not in _CARD_EDGES:
            raise ValueError(f"unknown Card edge: {edge}")
        self.edge = edge
        self.setStyleSheet(_card_qss(edge))

    def add_action(self, widget):
        """Right-hand slot of the title row (a LabelledAction, Pill, Switch ...)."""
        self._ensure_header().layout().addWidget(widget)

    @staticmethod
    def _refuse_card(widget):
        if isinstance(widget, Card) or widget.findChildren(Card):
            raise ValueError("a Card never holds a Card")

    def add_widget(self, widget, stretch=0):
        self._refuse_card(widget)
        if self._body is None:
            body = QWidget(self)
            body.setObjectName("KitCardBody")
            self._body = QVBoxLayout(body)
            self._body.setContentsMargins(T["s_4"], T["s_3"], T["s_4"], K["pad_card_b"])
            self._body.setSpacing(T["s_3"])
            self._outer.addWidget(body)
        self._body.addWidget(widget, stretch)

    def add_row(self, widget):
        """Full-width row (SettingRow, EmptyState); the first one under the title has no rule above."""
        self._refuse_card(widget)
        if isinstance(widget, SettingRow):
            widget.set_first(self._outer.count() == (1 if self._header else 0))
        self._body = None
        self._outer.addWidget(widget)


@lru_cache(maxsize=None)
def _row_qss(first):
    top = "none" if first else f"1px solid {K['row_line']}"
    return (f"QFrame#KitSettingRow {{ background: transparent; border: none; border-top: {top}; }}"
            f"QWidget#KitSettingCtl {{ background: transparent; border: none; }}")


class SettingRow(QFrame):
    WIDTHS = ("fixed", "auto", "wide")

    def __init__(self, title, sub="", control=None, parent=None, *, width="fixed", danger=False):
        super().__init__(parent)
        if width not in self.WIDTHS:
            raise ValueError(f"unknown SettingRow width: {width}")
        self.setObjectName("KitSettingRow")
        self.width_mode = width
        self.danger = danger
        self.compact = False
        self.set_first(False)
        self._root = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._root.setContentsMargins(T["s_4"], K["pad_row_v"], T["s_4"], K["pad_row_v"])
        self._root.setSpacing(T["s_4"])
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        self.title_label = QLabel(title, self)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"QLabel {{ color: {T['dangertx'] if danger else T['text']}; background: transparent;"
            f" font-size: {K['f_row_title']}px; font-weight: 600; }}")
        self.sub_label = QLabel(sub, self)
        self.sub_label.setWordWrap(True)
        self.sub_label.setStyleSheet(
            f"QLabel {{ color: {T['muted']}; background: transparent; font-size: {T['f_s']}px; }}")
        self.sub_label.setVisible(bool(sub))
        text.addWidget(self.title_label)
        text.addWidget(self.sub_label)
        self._root.addLayout(text, 1)
        self.column = QWidget(self)
        self.column.setObjectName("KitSettingCtl")
        self._ctl = QHBoxLayout(self.column)
        self._ctl.setContentsMargins(0, 0, 0, 0)
        self._ctl.setSpacing(T["s_2"])
        self._spacer = False
        self._has_fill = False
        self._root.addWidget(self.column, 0, Qt.AlignVCenter)
        self._size_column()
        if control is not None:
            for w in (control if isinstance(control, (list, tuple)) else [control]):
                self.add_control(w)

    def _size_column(self):
        if self.compact or self.width_mode == "auto":
            self.column.setMinimumWidth(0)
            self.column.setMaximumWidth(16777215)
        else:
            self.column.setFixedWidth(K["w_ctl_wide"] if self.width_mode == "wide" else T["w_ctl"])

    def set_first(self, first):
        self.first = bool(first)
        self.setStyleSheet(_row_qss(self.first))

    def set_title(self, title):
        self.title_label.setText(title)

    def set_sub(self, sub):
        self.sub_label.setText(sub)
        self.sub_label.setVisible(bool(sub))

    def add_control(self, widget):
        fill = isinstance(widget, (Input, Select, TextArea, Stepper))
        if fill:
            self._has_fill = True
            if self._spacer:
                self._ctl.takeAt(0)
                self._spacer = False
            self._ctl.addWidget(widget, 1)
        else:
            if not self._spacer and not self._has_fill:
                self._ctl.insertStretch(0, 1)
                self._spacer = True
            self._ctl.addWidget(widget)

    def set_compact(self, on):
        self.compact = bool(on)
        self._root.setDirection(QBoxLayout.TopToBottom if on else QBoxLayout.LeftToRight)
        self._size_column()


# tone: (background, border, text, icon)
_BANNER_TONES = {
    "w": (T["warndim"], T["warnline"], K["banner_w_tx"], "mdi.alert-outline"),
    "r": (K["banner_r_bg"], K["banner_r_line"], K["banner_r_tx"], "mdi.alert-circle-outline"),
    "g": (K["banner_g_bg"], K["banner_g_line"], K["banner_g_tx"], "mdi.check-circle-outline"),
    "i": (T["infodim"], T["infoline"], K["banner_i_tx"], "mdi.information-outline"),
}


@lru_cache(maxsize=None)
def _banner_qss(tone):
    bg, bd, tx, _ = _BANNER_TONES[tone]
    return (
        f"QFrame#KitBanner {{ background: {bg}; border: 1px solid {bd}; border-radius: {T['r_l'] - 2}px; }}"
        f"QFrame#KitBanner QLabel {{ background: transparent; border: none; color: {tx};"
        f" font-size: {K['f_banner']}px; }}"
    )


class Banner(QFrame):
    TONES = tuple(_BANNER_TONES)

    def __init__(self, text, tone="i", parent=None, *, icon=None):
        super().__init__(parent)
        self.setObjectName("KitBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(K["pad_banner_h"], K["pad_banner_v"], K["pad_banner_h"], K["pad_banner_v"])
        lay.setSpacing(K["gap_banner"])
        self._icon_name = icon
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(K["d_banner_icon"], K["d_banner_icon"])
        lay.addWidget(self.icon_label, 0, Qt.AlignVCenter)
        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.tone = None
        self.set_tone(tone)

    def text(self):
        return self.label.text()

    def set_text(self, text):
        self.label.setText(text)

    def set_tone(self, tone):
        if tone not in _BANNER_TONES:
            raise ValueError(f"unknown Banner tone: {tone}")
        self.tone = tone
        self.setStyleSheet(_banner_qss(tone))
        ic = _icon(self._icon_name or _BANNER_TONES[tone][3], _BANNER_TONES[tone][2])
        side = K["d_banner_icon"]
        self.icon_label.setPixmap(ic.pixmap(side, side) if ic is not None else QPixmap())

    def add_action(self, widget):
        self.layout().addWidget(widget, 0, Qt.AlignVCenter)


# level: (background, border, icon colour, icon)
_TOAST_LEVELS = {
    "success": (K["toast_bg"], K["banner_g_line"], T["mint"], "mdi.check-circle-outline"),
    "info": (T["infodim"], T["infoline"], T["info"], "mdi.information-outline"),
    "warning": (T["warndim"], T["warnline"], T["warn"], "mdi.alert-outline"),
    "error": (K["banner_r_bg"], K["banner_r_line"], T["dangertx"], "mdi.alert-circle-outline"),
}


@lru_cache(maxsize=None)
def _toast_qss(level):
    bg, bd, _, _ = _TOAST_LEVELS[level]
    return (
        f"QFrame#KitToast {{ background: {bg}; border: 1px solid {bd}; border-radius: {T['r_l'] - 2}px; }}"
        f"QFrame#KitToast QLabel {{ background: transparent; border: none; color: {T['text']};"
        f" font-size: {K['f_banner']}px; }}"
    )


class Toast(QFrame):
    LEVELS = tuple(_TOAST_LEVELS)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("KitToast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.level = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(T["s_4"], K["pad_toast_v"], T["s_4"], K["pad_toast_v"])
        lay.setSpacing(K["gap_banner"])
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(K["d_banner_icon"], K["d_banner_icon"])
        lay.addWidget(self.icon_label, 0, Qt.AlignVCenter)
        self.label = QLabel("", self)
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide_alert)
        if parent is not None:
            parent.installEventFilter(self)
        self.hide()

    def show_alert(self, message, level="success", duration_ms=3000):
        if level not in _TOAST_LEVELS:
            level = "success"
        if level != self.level:
            self.level = level
            self.setStyleSheet(_toast_qss(level))
            ic = _icon(_TOAST_LEVELS[level][3], _TOAST_LEVELS[level][2])
            side = K["d_banner_icon"]
            self.icon_label.setPixmap(ic.pixmap(side, side) if ic is not None else QPixmap())
        self.label.setText(message)
        self.setAccessibleName(message)
        self._place()
        self.show()
        self.raise_()
        self.timer.stop()
        if duration_ms > 0:
            self.timer.start(duration_ms)

    def show_message(self, message, duration_ms=3000, level="info"):
        self.show_alert(message, level=level, duration_ms=duration_ms)

    def hide_alert(self):
        self.timer.stop()
        self.hide()

    def hide_toast(self):
        self.hide_alert()

    def _place(self):
        parent = self.parentWidget()
        lay = self.layout()
        margins = lay.contentsMargins()
        natural = (margins.left() + margins.right() + 2 + K["d_banner_icon"] + lay.spacing()
                   + QFontMetrics(self.label.font()).horizontalAdvance(self.label.text()) + 2)
        limit = K["w_toast_max"]
        if parent is not None:
            limit = min(limit, max(parent.width() - 2 * T["s_4"], 0))
        width = max(min(natural, limit), 1)
        self.setFixedWidth(width)
        height = lay.totalHeightForWidth(width)
        self.setFixedHeight(height if height > 0 else self.sizeHint().height())
        if parent is not None:
            self.move((parent.width() - width) // 2, parent.height() - self.height() - K["gap_toast"])

    def eventFilter(self, obj, event):
        if QCoreApplication.closingDown():      # Qt is deleting the widgets: the layout may be gone
            return False
        if event.type() == QEvent.Resize and obj is self.parentWidget() and not self.isHidden():
            self._place()
        return False


class EmptyState(QFrame):
    def __init__(self, title, text="", parent=None, *, icon="mdi.inbox-outline"):
        super().__init__(parent)
        self.setObjectName("KitEmpty")
        self.setStyleSheet("QFrame#KitEmpty { background: transparent; border: none; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(T["s_5"], K["pad_empty_v"], T["s_5"], K["pad_empty_v"])
        lay.setSpacing(T["s_2"])
        lay.setAlignment(Qt.AlignHCenter)
        ring = QLabel(self)
        ring.setFixedSize(K["d_ring"], K["d_ring"])
        ring.setAlignment(Qt.AlignCenter)
        ring.setStyleSheet(
            f"QLabel {{ background: {K['ring_bg']}; border: 1px solid {K['ring_line']};"
            f" border-radius: {K['d_ring'] // 2}px; }}")
        ic = _icon(icon, K["ring_tx"])
        if ic is not None:
            ring.setPixmap(ic.pixmap(K["d_ring_icon"], K["d_ring_icon"]))
        lay.addWidget(ring, 0, Qt.AlignHCenter)
        self.title_label = QLabel(title, self)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"QLabel {{ color: {T['text']}; background: transparent; font-size: {T['f_l']}px;"
            f" font-weight: 600; }}")
        lay.addWidget(self.title_label)
        self.text_label = QLabel(text, self)
        self.text_label.setAlignment(Qt.AlignCenter)
        self.text_label.setWordWrap(True)
        self.text_label.setStyleSheet(
            f"QLabel {{ color: {T['muted']}; background: transparent; font-size: {T['f_m']}px; }}")
        self.text_label.setVisible(bool(text))
        lay.addWidget(self.text_label)
        self._actions = QHBoxLayout()
        self._actions.setContentsMargins(0, T["s_1"], 0, 0)
        self._actions.setSpacing(T["s_2"])
        self._actions.setAlignment(Qt.AlignHCenter)
        lay.addLayout(self._actions)

    def set_title(self, title):
        self.title_label.setText(title)

    def set_text(self, text):
        self.text_label.setText(text)
        self.text_label.setVisible(bool(text))

    def add_action(self, widget):
        self._actions.addWidget(widget)


# ---------------------------------------------------------------- Chip and ChipBar

class Chip(_ReasonMixin, QAbstractButton):
    def __init__(self, text="", parent=None, *, count=None, checked=False, menu=None,
                 value_when_on=None, tooltip="", has_menu=False):
        super().__init__(parent)
        self.setObjectName("KitChip")
        self.setProperty("class", "FilterChip")
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(T["h_chip"])
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._base_text = text
        self._count = count
        self._menu = menu
        self._has_menu = has_menu or (menu is not None)
        self._value_when_on = value_when_on
        self._compact_hide = False
        self._hover = False
        if tooltip:
            self.setToolTip(tooltip)

    def text(self):
        if self.isChecked() and self._value_when_on:
            return self._value_when_on
        return self._base_text

    def base_text(self):
        return self._base_text

    def setText(self, text):
        self._base_text = text
        self.updateGeometry()
        self.update()

    def set_text(self, text):
        self.setText(text)

    def count(self):
        return self._count

    def set_count(self, count):
        self._count = count
        self.updateGeometry()
        self.update()

    def value_when_on(self):
        return self._value_when_on

    def set_value_when_on(self, val):
        self._value_when_on = val
        self.updateGeometry()
        self.update()

    def set_value(self, val):
        self.set_value_when_on(val)
        self.setChecked(bool(val))

    def menu(self):
        return self._menu

    def set_menu(self, menu):
        self._menu = menu
        self._has_menu = menu is not None
        self.updateGeometry()
        self.update()

    def setMenu(self, menu):
        self.set_menu(menu)

    def set_has_menu(self, on):
        self._has_menu = bool(on)
        self.updateGeometry()
        self.update()

    def has_menu(self):
        return self._has_menu

    def compact_hide(self):
        return self._compact_hide

    def set_compact_hide(self, on):
        self._compact_hide = bool(on)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._menu is not None and self.isEnabled():
            pos = self.mapToGlobal(QPoint(0, self.height() + 2))
            self._menu.exec(pos)
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if self._menu is not None and self.isEnabled():
                pos = self.mapToGlobal(QPoint(0, self.height() + 2))
                self._menu.exec(pos)
                event.accept()
                return
            if event.key() != Qt.Key_Space and self.isEnabled() and not event.isAutoRepeat():
                self.click()
                event.accept()
                return
        super().keyPressEvent(event)

    def sizeHint(self):
        fm = QFontMetrics(_px_font(self, K["f_chip"], QFont.Medium))
        display_text = self.text()
        w = K["pad_chip_h"] + fm.horizontalAdvance(display_text)
        if self._count is not None:
            bfm = QFontMetrics(_px_font(self, K["f_badge"], QFont.DemiBold))
            bw = bfm.horizontalAdvance(str(self._count)) + 2 * K["pad_badge_h"]
            w += K["gap_chip"] + bw
        if self._has_menu:
            w += K["gap_chip"] + K["d_icon_s"]
        w += K["pad_chip_h"]
        return QSize(max(w, 28), T["h_chip"])

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        enabled = self.isEnabled()
        checked = self.isChecked()
        focused = self.hasFocus()
        alpha = 1.0 if enabled else _DISABLED_ALPHA

        if checked:
            bg_col = _qcolor(T["emdeep"], alpha)
            line_col = _qcolor(T["em"], alpha)
            text_col = _qcolor(T["mint"], alpha)
            badge_bg = _qcolor(T["emline"], alpha)
            badge_tx = _qcolor(T["mint"], alpha)
            chevron_col = _qcolor(T["mint"], alpha)
        else:
            bg_col = _qcolor(K["chip_bg"], alpha)
            line_col = _qcolor(K["chip_hover_line"] if (self._hover and enabled) else K["chip_line"], alpha)
            text_col = _qcolor(T["text"] if (self._hover and enabled) else T["text2"], alpha)
            badge_bg = _qcolor(K["badge_bg"], alpha)
            badge_tx = _qcolor(K["badge_tx"], alpha)
            chevron_col = text_col

        # Background pill
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        radius = K["r_chip"]
        p.setPen(QPen(line_col, 1.0))
        p.setBrush(QBrush(bg_col))
        p.drawRoundedRect(r, radius, radius)

        # Focus ring
        if focused and enabled:
            p.setPen(QPen(QColor(T["mint"]), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)

        # Draw text
        font = _px_font(self, K["f_chip"], QFont.Medium)
        p.setFont(font)
        p.setPen(text_col)
        fm = QFontMetrics(font)
        display_text = self.text()
        text_w = fm.horizontalAdvance(display_text)
        cur_x = float(K["pad_chip_h"])
        text_r = QRectF(cur_x, 0, text_w, self.height())
        p.drawText(text_r, Qt.AlignVCenter | Qt.AlignLeft, display_text)
        cur_x += text_w

        # Draw badge
        if self._count is not None:
            cur_x += float(K["gap_chip"])
            b_font = _px_font(self, K["f_badge"], QFont.DemiBold)
            bfm = QFontMetrics(b_font)
            badge_str = str(self._count)
            bw = float(bfm.horizontalAdvance(badge_str) + 2 * K["pad_badge_h"])
            bh = float(K["h_badge"])
            by = (self.height() - bh) / 2.0
            badge_r = QRectF(cur_x, by, bw, bh)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(badge_bg))
            p.drawRoundedRect(badge_r, K["r_badge"], K["r_badge"])
            p.setFont(b_font)
            p.setPen(badge_tx)
            p.drawText(badge_r, Qt.AlignCenter, badge_str)
            cur_x += bw

        # Draw chevron
        if self._has_menu:
            # the mockup's stroked chevron (pen 1.8, round caps) centred in a d_icon_s box
            cur_x += float(K["gap_chip"])
            cx = cur_x + K["d_icon_s"] / 2.0
            cy = self.height() / 2.0
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(chevron_col, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(cx - 3, cy - 1.5), QPointF(cx, cy + 1.5),
                                      QPointF(cx + 3, cy - 1.5)]))

        p.end()


FilterChip = Chip


class ChipBar(QFrame):
    currentChanged = Signal(object)
    selectionChanged = Signal(object)
    compactChanged = Signal(bool)

    def __init__(self, parent=None, *, single_select=False, chips=()):
        super().__init__(parent)
        self.setObjectName("KitChipBar")
        self.setStyleSheet("QFrame#KitChipBar { background: transparent; border: none; }")
        self.setFixedHeight(T["h_chip"])
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._single_select = single_select
        self._compact = False
        self._chips = []
        self._chips_by_id = {}
        self._overflow_chip = None
        self._overflow_menu = None
        self._selected_id = None
        self._folded = []           # chips moved into the overflow menu because the bar is too narrow
        self._folded_actions = []

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(K["gap_chip"])
        lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        for item in chips:
            self.add_chip(item)

    def add_chip(self, text_or_chip, *, id=None, count=None, checked=False, menu=None,
                 value_when_on=None, tooltip="", compact_hide=False):
        if isinstance(text_or_chip, Chip):
            chip = text_or_chip
            if chip.parentWidget() is not self:
                chip.setParent(self)
        else:
            chip = Chip(str(text_or_chip), self, count=count, checked=checked, menu=menu,
                        value_when_on=value_when_on, tooltip=tooltip)
        if id is None:
            id = text_or_chip if isinstance(text_or_chip, str) else chip.base_text()
        chip._chip_id = id
        chip.set_compact_hide(compact_hide)
        self._chips.append(chip)
        self._chips_by_id[id] = chip
        chip.toggled.connect(lambda on, c=chip: self._on_chip_toggled(c, on))
        self.layout().addWidget(chip)
        if checked:
            self.set_selected(id)
        return chip

    def _on_chip_toggled(self, chip, on):
        if self._single_select:
            if on:
                for other in self._chips:
                    if other is not chip and other.isChecked():
                        other.blockSignals(True)
                        other.setChecked(False)
                        if other is self._overflow_chip:
                            other.set_value_when_on(None)
                        other.blockSignals(False)
                        other.update()
                self._selected_id = getattr(chip, "_chip_id", None)
                self.currentChanged.emit(self._selected_id)
                self.selectionChanged.emit(chip)
            else:
                if not any(c.isChecked() for c in self._chips):
                    chip.blockSignals(True)
                    chip.setChecked(True)
                    chip.blockSignals(False)
                    chip.update()
        else:
            self.selectionChanged.emit(chip)
        if on and chip in self._folded:
            self._fit()             # a chip picked from the menu comes back onto the bar

    # ---- narrow bars: chips that do not fit fold into the overflow menu instead of being squeezed

    def _shown(self, chip):
        return not (self._compact and chip.compact_hide())

    def _fit(self):
        over = self._overflow_chip
        width = self.width()
        for c in self._folded:
            c.setVisible(self._shown(c))
        self._folded = []
        if over is None or width <= 0:
            return
        gap = self.layout().spacing()
        chips = [c for c in self._chips if c is not over and self._shown(c)]
        need = sum(c.sizeHint().width() for c in chips) + over.sizeHint().width() + gap * len(chips)
        for c in reversed(chips[1:]):           # the first chip (All) always stays
            if need <= width:
                break
            if c.isChecked():
                continue
            c.setVisible(False)
            self._folded.insert(0, c)
            need -= c.sizeHint().width() + gap

    def _fill_folded(self):
        menu = self._overflow_menu
        if menu is None:
            return
        for a in self._folded_actions:
            menu.removeAction(a)
        self._folded_actions = []
        first = menu.actions()[0] if menu.actions() else None
        from PySide6.QtGui import QAction
        for c in self._folded:
            act = QAction(c.base_text(), menu)
            menu.insertAction(first, act)      # first None appends
            act.triggered.connect(lambda _=False, chip=c: chip.click())
            self._folded_actions.append(act)
        if self._folded and first is not None:
            self._folded_actions.append(menu.insertSeparator(first))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def add_overflow_chip(self, menu=None, text="More", title="More filters"):
        chip = Chip(text, self, menu=menu, tooltip=title, has_menu=True)
        chip._chip_id = "__overflow__"
        self._overflow_chip = chip
        self._overflow_menu = menu
        if menu is not None:
            menu.aboutToShow.connect(self._fill_folded)
        self._chips.append(chip)
        self._chips_by_id["__overflow__"] = chip
        chip.toggled.connect(lambda on, c=chip: self._on_chip_toggled(c, on))
        self.layout().addWidget(chip)
        return chip

    def set_overflow_menu(self, menu, text="More"):
        if self._overflow_chip is None:
            return self.add_overflow_chip(menu, text=text)
        self._overflow_chip.set_menu(menu)
        self._overflow_menu = menu
        if menu is not None:
            menu.aboutToShow.connect(self._fill_folded)
        return self._overflow_chip

    def select_overflow_value(self, value_text, id=None):
        if self._overflow_chip is not None:
            self._overflow_chip.set_value(value_text)
            self._selected_id = id or value_text
            self.currentChanged.emit(self._selected_id)
            self.selectionChanged.emit(self._overflow_chip)

    def chips(self):
        return list(self._chips)

    def chip(self, id):
        return self._chips_by_id.get(id)

    def selected_chip(self):
        for c in self._chips:
            if c.isChecked():
                return c
        return None

    def selected_id(self):
        return self._selected_id

    def set_selected(self, id_or_chip):
        target = self.chip(id_or_chip) if not isinstance(id_or_chip, Chip) else id_or_chip
        if target is not None:
            if not target.isChecked():
                target.setChecked(True)
            else:
                self._on_chip_toggled(target, True)

    def is_compact(self):
        return self._compact

    def set_compact(self, on):
        self._compact = bool(on)
        for c in self._chips:
            if c.compact_hide():
                c.setVisible(not self._compact)
        self._fit()
        self.compactChanged.emit(self._compact)

    def apply_width_mode(self, mode):
        val = getattr(mode, "value", mode)
        self.set_compact(str(val).lower() == "compact")


# ---------------------------------------------------------------- StatusStrip

class StatusStrip(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("KitStatusStrip")
        self.setStyleSheet(
            f"QFrame#KitStatusStrip {{ background: {T['card']}; border: 1px solid {T['line']};"
            f" border-radius: {T['r_l']}px; min-height: {K['h_strip']}px; }}"
        )
        self.setMinimumHeight(K["h_strip"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(K["pad_strip_h"], K["pad_strip_v"], K["pad_strip_h"], K["pad_strip_v"])
        self._lay.setSpacing(K["gap_strip"])
        self._lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

    def add_pill(self, text_or_pill, tone="neutral", *, dot=False):
        if isinstance(text_or_pill, Pill):
            p = text_or_pill
            if p.parentWidget() is not self:
                p.setParent(self)
        else:
            p = Pill(str(text_or_pill), tone=tone, parent=self, dot=dot)
        self._lay.addWidget(p)
        return p

    def add_fact(self, bold_text, sub_text=""):
        lbl = QLabel(self)
        lbl.setStyleSheet(f"QLabel {{ background: transparent; color: {T['text']}; font-size: {T['f_m']}px; }}")
        if sub_text:
            lbl.setText(f"<b>{bold_text}</b> {sub_text}")
        else:
            lbl.setText(f"<b>{bold_text}</b>")
        self._lay.addWidget(lbl)
        return lbl

    def add_text(self, text, *, bold=False, muted=False):
        lbl = QLabel(text, self)
        col = T["muted"] if muted else T["text"]
        weight = "font-weight: 600;" if bold else ""
        lbl.setStyleSheet(f"QLabel {{ background: transparent; color: {col}; font-size: {T['f_m']}px; {weight} }}")
        self._lay.addWidget(lbl)
        return lbl

    def add_separator(self):
        sep = QFrame(self)
        sep.setFixedSize(1, K["h_strip_sep"])
        sep.setStyleSheet(f"QFrame {{ background: {T['line2']}; border: none; }}")
        self._lay.addWidget(sep)
        return sep

    def add_widget(self, widget):
        self._lay.addWidget(widget)
        return widget

    def add_stretch(self, factor=1):
        self._lay.addStretch(factor)

    def clear(self):
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()


# ---------------------------------------------------------------- SelectionBar

class SelectionBar(QFrame):
    def __init__(self, parent=None, *, hint="Select a client row to open, edit or archive it. Select cells to colour them."):
        super().__init__(parent)
        self.setObjectName("KitSelectionBar")
        self.setFixedHeight(K["h_selbar"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._empty_hint = hint
        self._compact = False
        self._has_selection = None      # unset until the first set_has_selection lays the bar out
        self._who_text = ""
        self._actions = []

        lay = QHBoxLayout(self)
        lay.setContentsMargins(K["pad_selbar_l"], 0, K["pad_selbar_r"], 0)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        # Empty hint
        self.hint_label = QLabel(self._empty_hint, self)
        self.hint_label.setObjectName("KitSelectionHint")
        self.hint_label.setStyleSheet(
            f"QLabel#KitSelectionHint {{ background: transparent; color: {T['muted']};"
            f" font-size: {T['f_s']}px; }}"
        )
        lay.addWidget(self.hint_label)

        # Active container
        self.active_container = QWidget(self)
        self.active_container.setObjectName("KitSelectionActive")
        self.active_container.setStyleSheet("QWidget#KitSelectionActive { background: transparent; }")
        self._act_lay = QHBoxLayout(self.active_container)
        self._act_lay.setContentsMargins(0, 0, 0, 0)
        self._act_lay.setSpacing(6)
        self._act_lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(self.active_container)

        self.who_label = _ElideLabel("", self.active_container)
        self.who_label.setObjectName("KitSelectionWho")
        self.who_label.setStyleSheet(
            f"QLabel#KitSelectionWho {{ background: transparent; color: {T['text']};"
            f" font-weight: 600; font-size: {T['f_m']}px; max-width: 220px; }}"
        )
        self._act_lay.addWidget(self.who_label)

        self.set_has_selection(False)
        self._restyle()

    def _restyle(self):
        if self._has_selection:
            self.setStyleSheet(
                f"QFrame#KitSelectionBar {{ background: {K['selbar_has_bg']};"
                f" border: 1px solid {K['selbar_has_line']}; border-radius: {K['r_selbar']}px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#KitSelectionBar {{ background: {T['card']};"
                f" border: 1px solid {T['line']}; border-radius: {K['r_selbar']}px; }}"
            )

    def set_has_selection(self, has: bool):
        has = bool(has)
        if getattr(self, "_has_selection", None) is has:
            return          # setStyleSheet re-polishes every button in the bar (~6 ms): only on a real flip
        self._has_selection = has
        self.hint_label.setVisible(not self._has_selection)
        self.active_container.setVisible(self._has_selection)
        self._restyle()

    def has_selection(self):
        return self._has_selection

    def set_empty(self, empty: bool = True):
        self.set_has_selection(not empty)

    def set_who(self, who: str):
        self._who_text = who or ""
        self.who_label.setText(self._who_text)
        self.set_has_selection(bool(who))

    def who(self):
        return self._who_text

    def set_hint(self, hint: str):
        self._empty_hint = hint
        self.hint_label.setText(hint)

    def hint(self):
        return self._empty_hint

    def add_action(self, action_or_text, *, variant="secondary", icon=None, sm=True,
                   tooltip="", keep_label=False):
        if isinstance(action_or_text, (LabelledAction, IconButton, QAbstractButton)):
            btn = action_or_text
            if btn.parentWidget() is not self.active_container:
                btn.setParent(self.active_container)
        else:
            btn = LabelledAction(str(action_or_text), self.active_container, variant=variant,
                                 icon=icon, sm=sm, tooltip=tooltip)
        btn.setFocusPolicy(Qt.NoFocus)
        btn_text = btn.text() if hasattr(btn, "text") else ""
        btn._keep_label = keep_label or (btn_text == "Open")
        self._actions.append(btn)
        self._act_lay.addWidget(btn)
        return btn

    def add_divider(self):
        vr = QFrame(self.active_container)
        vr.setFixedSize(1, K["h_selbar_vr"])
        vr.setStyleSheet(f"QFrame {{ background: {K['selbar_vr']}; margin: 0 6px; border: none; }}")
        self._act_lay.addWidget(vr)
        return vr

    def add_group_label(self, text: str):
        lbl = QLabel(text.upper(), self.active_container)
        lbl.setStyleSheet(
            f"QLabel {{ background: transparent; color: {K['selbar_grp_tx']};"
            f" font-size: {K['f_selbar_grp']}px; font-weight: 600; margin-right: 2px; }}"
        )
        self._act_lay.addWidget(lbl)
        return lbl

    def add_spacer(self, factor=1):
        self._act_lay.addStretch(factor)

    def add_danger_action(self, text="Delete…", *, icon="mdi.delete-outline", sm=True, tooltip=""):
        return self.add_action(text, variant="danger", icon=icon, sm=sm, tooltip=tooltip)

    def is_compact(self):
        return self._compact

    def set_compact(self, on):
        self._compact = bool(on)
        for btn in self._actions:
            if isinstance(btn, LabelledAction):
                if getattr(btn, "_keep_label", False):
                    continue
                btn.set_icon_only(self._compact)

    def apply_width_mode(self, mode):
        val = getattr(mode, "value", mode)
        self.set_compact(str(val).lower() == "compact")


# ---------------------------------------------------------------- UnsavedBar

class UnsavedBar(QFrame):
    discard_clicked = Signal()
    save_clicked = Signal()

    def __init__(self, parent=None, *, reserved_space=False, overlay=False):
        """reserved_space: keeps its height in the layout when clean (no jump, but an empty band).
        overlay: not in a layout; floats over the top of its parent while dirty (place it with
        place_over(rect)) and is hidden when clean, so the page has no empty band and no jump."""
        super().__init__(parent)
        self.setObjectName("KitUnsavedBar")
        self._overlay = overlay
        if overlay:
            reserved_space = True
        self.setFixedHeight(K["h_unsaved"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._count = 0
        self._reserved_space = reserved_space

        lay = QHBoxLayout(self)
        lay.setContentsMargins(K["pad_unsaved_l"], K["pad_unsaved_v"], K["pad_unsaved_r"], K["pad_unsaved_v"])
        lay.setSpacing(T["s_3"])
        lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(K["d_icon"], K["d_icon"])
        self.icon_label.setStyleSheet("QLabel { background: transparent; }")
        ic = _icon("mdi.alert-outline", K["unsaved_tx"])
        if ic is not None:
            self.icon_label.setPixmap(ic.pixmap(K["d_icon"], K["d_icon"]))
        lay.addWidget(self.icon_label)

        self.label = QLabel("0 unsaved changes", self)
        self.label.setStyleSheet(
            f"QLabel {{ background: transparent; color: {K['unsaved_tx']};"
            f" font-weight: 600; font-size: {T['f_m']}px; }}"
        )
        lay.addWidget(self.label)

        lay.addStretch(1)

        self.discard_btn = LabelledAction("Discard", self, variant="secondary", sm=True)
        self.discard_btn.clicked.connect(self.discard_clicked)
        lay.addWidget(self.discard_btn)

        self.save_btn = LabelledAction("Save changes", self, variant="primary", icon="mdi.check", sm=True)
        self.save_btn.clicked.connect(self.save_clicked)
        lay.addWidget(self.save_btn)

        self.set_count(0)

    def count(self):
        return self._count

    def place_over(self, rect):
        """overlay mode: the strip of the parent the bar floats over (a QRect)."""
        self.setGeometry(rect.x(), rect.y(), rect.width(), K["h_unsaved"])
        self.raise_()

    def is_dirty(self):
        return self._count > 0

    def set_count(self, count: int):
        self._count = max(0, int(count))
        text = f"{self._count} unsaved change" if self._count == 1 else f"{self._count} unsaved changes"
        self.label.setText(text)
        is_dirty = self._count > 0
        if self._reserved_space:
            self.setVisible(is_dirty if self._overlay else True)
            if self._overlay and is_dirty:
                self.raise_()
            self.icon_label.setVisible(is_dirty)
            self.label.setVisible(is_dirty)
            self.discard_btn.setVisible(is_dirty)
            self.save_btn.setVisible(is_dirty)
            if is_dirty:
                self.setStyleSheet(
                    f"QFrame#KitUnsavedBar {{ background: {K['unsaved_bg']}; border: 1px solid {T['warnline']};"
                    f" border-radius: {K['r_unsaved']}px; }}"
                )
            else:
                self.setStyleSheet("QFrame#KitUnsavedBar { background: transparent; border: none; }")
        else:
            self.setStyleSheet(
                f"QFrame#KitUnsavedBar {{ background: {K['unsaved_bg']}; border: 1px solid {T['warnline']};"
                f" border-radius: {K['r_unsaved']}px; }}"
            )
            self.setVisible(is_dirty)

    def set_reserved_space(self, on: bool):
        self._reserved_space = bool(on)
        self.set_count(self._count)

    def reserved_space(self):
        return self._reserved_space


# ---------------------------------------------------------------- DataGrid

# Item roles the grid delegate draws; well above the UserRole + n the screens use themselves.
ROLE_SERVICES = Qt.UserRole + 0x100   # [(name, colour), ...]: service dots, "+N" when they do not fit
ROLE_PILL = Qt.UserRole + 0x101       # (text, tone) or (text, tone, dot): status pill
ROLE_TAG = Qt.UserRole + 0x102        # (text, tone): mono tag (list tables)
ROLE_ACTIONS = Qt.UserRole + 0x103    # [CellAction, ...]: buttons drawn in the cell
ROLE_SUB = Qt.UserRole + 0x104        # muted mono second line: makes the cell a two-line "tall" cell
ROLE_FILINGS = Qt.UserRole + 0x105    # [(text, fill or None, ink, tooltip[, optional]), ...]: filing-status chips


def _filing_optional(chip) -> bool:
    """A ROLE_FILINGS chip drawn only when there is room left (never counted in "+N")."""
    return len(chip) > 4 and bool(chip[4])


GRID_KINDS = ("text", "num", "mono", "strong")

# tone: surfaces and text of the three table looks (white grid, dark grid, dark list table)
_GRID_TONES = {
    "white": {
        "bg": T["g_bg"], "alt": T["g_alt"], "hover": T["g_hover"], "sel": T["g_sel"],
        "line": T["g_line"], "text": T["g_text"], "sel_text": K["grid_sel_tx"], "mute": T["g_mute"],
        "mono": K["grid_mono_tx"], "head": T["g_head"], "head_text": T["g_headtx"],
        "head_rule": K["grid_head_rule"], "head_line": None, "wrap": K["grid_wrap_line"],
        "foot": K["grid_foot_bg"], "foot_line": T["g_line"], "btn_bg": K["white"],
        "btn_line": K["grid_btn_line"], "btn_tx": K["grid_btn_tx"], "btn_hover": T["g_hover"],
        "svc_tx": K["grid_btn_tx"], "cb_bg": K["white"], "cb_line": K["grid_btn_line"],
        "range_bg": K["grid_range_bg"], "range_line": K["grid_range_line"], "rownum_bg": K["grid_rownum_bg"],
    },
    "dark": {
        "bg": T["panel"], "alt": K["dgrid_alt"], "hover": K["dgrid_hover"], "sel": K["dgrid_sel"],
        "line": K["dgrid_line"], "text": T["text2"], "sel_text": T["text"], "mute": T["muted"],
        "mono": T["muted"], "head": K["dgrid_head"], "head_text": T["mint"],
        "head_rule": K["grid_head_rule"], "head_line": None, "wrap": T["line2"],
        "foot": T["panel"], "foot_line": T["line"], "btn_bg": K["btn_bg"], "btn_line": T["line2"],
        "btn_tx": T["text2"], "btn_hover": T["hover"], "svc_tx": T["text2"], "cb_bg": K["btn_bg"],
        "cb_line": T["line3"],
        "range_bg": K["dgrid_sel"], "range_line": T["emline"], "rownum_bg": K["dgrid_alt"],
    },
    "list": {
        "bg": "transparent", "alt": None, "hover": K["list_hover"], "sel": K["list_sel"],
        "line": K["row_line"], "text": T["text"], "sel_text": T["text"], "mute": T["muted"],
        "mono": T["muted"], "head": "transparent", "head_text": T["muted"], "head_rule": None,
        "head_line": T["line"], "wrap": T["line"], "foot": T["card"], "foot_line": T["line"],
        "btn_bg": K["btn_bg"], "btn_line": T["line2"], "btn_tx": T["text2"], "btn_hover": T["hover"],
        "svc_tx": T["text2"], "cb_bg": K["btn_bg"], "cb_line": T["line3"],
        "range_bg": K["list_sel"], "range_line": T["line"], "rownum_bg": K["list_hover"],
    },
}

# status pills drawn in cells: tone -> (background, text, border); "green" is the tracker's softer emerald
_GRID_PILLS = {
    "white": {
        "neutral": (K["gpill_x_bg"], K["gpill_x_tx"], "transparent"),
        "emerald": (K["gpill_g_bg"], K["gpill_g_tx"], "transparent"),
        "green": (K["gpill_g_bg"], K["gpill_g_tx"], "transparent"),
        "amber": (K["gpill_w_bg"], K["gpill_w_tx"], "transparent"),
        "red": (K["gpill_r_bg"], K["gpill_r_tx"], "transparent"),
        "blue": (K["gpill_b_bg"], K["gpill_b_tx"], "transparent"),
    },
    "dark": {
        **_PILL_TONES,
        "emerald": (K["dpill_g_bg"], T["mint"], "transparent"),
        "green": (K["dpill_g2_bg"], K["dpill_g2_tx"], "transparent"),
        "red": (T["dangerdim"], T["dangertx"], "transparent"),
    },
    "list": {**_PILL_TONES, "green": _PILL_TONES["emerald"]},
}


def _as_brush(value):
    """A BackgroundRole / ForegroundRole value (QBrush, QColor or colour name) as a QBrush, or None."""
    if value is None:
        return None
    brush = value if isinstance(value, QBrush) else QBrush(QColor(value))
    return brush if brush.style() != Qt.NoBrush else None


def _is_checked(value):
    return getattr(value, "value", value) == Qt.Checked.value


@lru_cache(maxsize=256)
def _cell_icon(name, colour):
    return _icon(name, colour)


class CellAction:
    """One button the grid delegate draws in a cell (ROLE_ACTIONS); never a widget per row."""

    __slots__ = ("key", "icon", "tooltip", "primary", "colour", "enabled")

    def __init__(self, key, icon, tooltip, *, primary=False, colour=None, enabled=True):
        if not tooltip:
            raise ValueError("CellAction needs a tooltip")
        self.key = key
        self.icon = icon
        self.tooltip = tooltip
        self.primary = primary
        self.colour = colour
        self.enabled = enabled


class GridDelegate(QStyledItemDelegate):
    """Draws every cell of a DataGrid / DarkListTable: zebra, hover, mint selection with the emerald
    edge, the cell-format highlights (BackgroundRole / ForegroundRole win, as today), pills, tags,
    service dots, two-line cells, checkboxes and action buttons. Works on any QTableView."""

    def __init__(self, view, tone="white"):
        super().__init__(view)
        self._view = view
        self.tone = tone
        self.list_mode = False          # DataGrid(list_mode=True): services as tinted pills
        self.large_pills = False        # DataGrid.set_large_pills(): bigger status pills

    # ---- geometry shared by paint, clicks and tooltips
    def _pal(self):
        return _GRID_TONES[self.tone]

    def _pad(self):
        return K["pad_list_cell"] if self.tone == "list" else K["pad_cell"]

    @staticmethod
    def _has_check(index):
        """Checkable with a state set (QTableWidgetItem is user-checkable by default, like Qt itself)."""
        return bool(index.flags() & Qt.ItemIsUserCheckable) and index.data(Qt.CheckStateRole) is not None

    def _content_rect(self, rect, index, has_check=None):
        pad = self._pad()
        r = rect.adjusted(pad, 0, -pad, -1)
        if self._has_check(index) if has_check is None else has_check:
            r.setLeft(r.left() + K["d_cell_cb"] + T["s_2"])
        return r

    def _check_rect(self, rect):
        d = K["d_cell_cb"]
        return QRect(rect.left() + self._pad(), rect.top() + (rect.height() - d) // 2, d, d)

    def action_rects(self, rect, actions):
        side, gap = K["h_cell_btn"], K["gap_cell_btn"]
        x, y = rect.left() + self._pad(), rect.top() + (rect.height() - side) // 2
        return [QRect(x + i * (side + gap), y, side, side) for i in range(len(actions))]

    def _action_at(self, rect, actions, pos):
        for action, r in zip(actions, self.action_rects(rect, actions)):
            if r.contains(pos):
                return action
        return None

    def _kind(self, index):
        get = getattr(self._view, "column_kind", None)
        return get(index.column()) if get else "text"

    def _text_font(self, option, index, selected=False):
        font = index.data(Qt.FontRole)
        if font is not None:
            return QFont(font)
        font = QFont(option.font)
        kind = self._kind(index)
        if kind == "mono":
            font.setFamily(_MONO)
            font.setPixelSize(T["f_s"])
        elif kind == "strong":
            font.setWeight(QFont.DemiBold)
        elif selected and self.tone == "white":
            font.setWeight(QFont.Medium)
        return font

    def _small_font(self, option, size, mono=False):
        font = QFont(option.font)
        if mono:
            font.setFamily(_MONO)
        font.setPixelSize(size)
        font.setWeight(QFont.DemiBold)
        return font

    def _pill_colours(self, tone):
        tones = _GRID_PILLS[self.tone]
        return tones.get(tone) or tones["neutral"]

    def _services_shown(self, fm, items, width):
        """How many services fit in `width` before the "+N" counter takes over."""
        x, dot, gap = 0, K["d_svc_dot"], K["gap_svc"]
        for i, (name, _colour) in enumerate(items):
            rest = len(items) - i - 1
            need = dot + T["s_1"] + fm.horizontalAdvance(name)
            if rest:
                need += gap + fm.horizontalAdvance(f"+{rest}")
            if i and x + need > width:
                return i
            x += dot + T["s_1"] + fm.horizontalAdvance(name) + gap
        return len(items)

    def _selection_starts(self, index):
        """True when the cell to the left (on screen) is not selected: that cell carries the edge."""
        view = self._view
        header = view.horizontalHeader()
        sm = view.selectionModel()
        for v in range(header.visualIndex(index.column()) - 1, -1, -1):
            col = header.logicalIndex(v)
            if not view.isColumnHidden(col):
                return not sm.isSelected(index.siblingAtColumn(col))
        return True

    # ---- painting
    def paint(self, painter, option, index):
        pal = self._pal()
        view = self._view
        rect = option.rect
        row = index.row()
        selected = bool(option.state & QStyle.State_Selected)
        painter.save()

        cells = view.selectionBehavior() == QAbstractItemView.SelectItems
        cell_cursor = bool(cells and option.state & QStyle.State_HasFocus)
        # Spreadsheet-style ranges (cell selection): one soft tint, tinted hairlines inside the range,
        # a single outline round its edge and a clear active cell; row-select tables keep the edge bar.
        edges = self._range_edges(index) if (cells and selected) else None
        rownum = (cells and not selected and self._kind(index) == "num"
                  and view.horizontalHeader().visualIndex(index.column()) == 0
                  and view.selectionModel().rowIntersectsSelection(row, index.parent()))

        highlight = _as_brush(index.data(Qt.BackgroundRole))
        if highlight is not None:           # the cell-format engine's fill wins (.grid td.hl)
            painter.fillRect(rect, highlight)
        else:
            if cell_cursor:
                fill = pal["bg"] if pal["bg"] != "transparent" else pal["range_bg"]
            elif selected:
                fill = pal["range_bg"] if cells else pal["sel"]
            elif rownum:
                fill = pal["rownum_bg"]
            elif row == getattr(view, "_hover_row", -1):
                fill = pal["hover"]
            elif pal["alt"] and row % 2:
                fill = pal["alt"]
            else:
                fill = pal["bg"]
            if fill != "transparent":
                painter.fillRect(rect, QColor(fill))
        if not (self.tone == "list" and row == index.model().rowCount() - 1):
            line = pal["range_line"] if edges is not None else pal["line"]
            painter.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), QColor(line))
        if selected and not cells and self._selection_starts(index):
            painter.fillRect(QRect(rect.left(), rect.top(), K["w_sel_edge"], rect.height()), QColor(T["em"]))

        painter.setRenderHint(QPainter.Antialiasing)
        has_check = self._has_check(index)      # once per cell: it was asked twice (flags + data lookups)
        if has_check:
            self._paint_check(painter, self._check_rect(rect), _is_checked(index.data(Qt.CheckStateRole)),
                              bool(index.flags() & Qt.ItemIsEnabled))
        cr = self._content_rect(rect, index, has_check)

        actions = index.data(ROLE_ACTIONS)
        services = index.data(ROLE_SERVICES)
        pill = index.data(ROLE_PILL)
        tag = index.data(ROLE_TAG)
        filings = index.data(ROLE_FILINGS)
        if actions:
            self._paint_actions(painter, rect, actions)
        elif filings:
            self._paint_filings(painter, option, cr, filings)
        elif services:
            self._paint_services(painter, option, cr, services)
        elif pill:
            self._paint_pill(painter, option, cr, *pill)
        elif tag:
            self._paint_tag(painter, option, cr, *tag)
        else:
            self._paint_text(painter, option, index, cr, selected, highlight,
                             ink=QColor(T["em"]) if rownum else None)
        # outlines go on top of the content
        em = QColor(T["em"])
        if edges is not None:
            w = K["w_range_edge"]
            top, bottom, left, right = edges
            if top:
                painter.fillRect(QRect(rect.left(), rect.top(), rect.width(), w), em)
            if bottom:
                painter.fillRect(QRect(rect.left(), rect.bottom() + 1 - w, rect.width(), w), em)
            if left:
                painter.fillRect(QRect(rect.left(), rect.top(), w, rect.height()), em)
            if right:
                painter.fillRect(QRect(rect.right() + 1 - w, rect.top(), w, rect.height()), em)
        if cell_cursor:
            w = K["w_cell_cursor"]
            painter.fillRect(QRect(rect.left(), rect.top(), rect.width(), w), em)
            painter.fillRect(QRect(rect.left(), rect.bottom() + 1 - w, rect.width(), w), em)
            painter.fillRect(QRect(rect.left(), rect.top(), w, rect.height()), em)
            painter.fillRect(QRect(rect.right() + 1 - w, rect.top(), w, rect.height()), em)
        painter.restore()

    def _neighbour_column(self, column, step):
        """The next shown column to the left (step -1) or right (+1) on screen, or None."""
        view = self._view
        header = view.horizontalHeader()
        v = header.visualIndex(column) + step
        while 0 <= v < header.count():
            col = header.logicalIndex(v)
            if not view.isColumnHidden(col):
                return col
            v += step
        return None

    def _range_edges(self, index):
        """(top, bottom, left, right): the sides of this selected cell that face an unselected cell,
        so the outline runs once round the whole range instead of round every cell."""
        view = self._view
        sm = view.selectionModel()
        model = index.model()
        row, col = index.row(), index.column()

        def sel(r, c):
            return c is not None and 0 <= r < model.rowCount() and sm.isSelected(model.index(r, c, index.parent()))

        return (not sel(row - 1, col), not sel(row + 1, col),
                not sel(row, self._neighbour_column(col, -1)), not sel(row, self._neighbour_column(col, 1)))

    def _text_colour(self, index, selected):
        fg = _as_brush(index.data(Qt.ForegroundRole))
        if fg is not None:
            return fg.color()
        pal = self._pal()
        if selected:
            return QColor(pal["sel_text"])
        kind = self._kind(index)
        return QColor(pal["mute"] if kind == "num" else pal["mono"] if kind == "mono" else pal["text"])

    def _paint_text(self, painter, option, index, cr, selected, highlight, ink=None):
        text = str(index.data(Qt.DisplayRole) if index.data(Qt.DisplayRole) is not None else "")
        text = text.replace("\n", " ")
        font = self._text_font(option, index, selected)
        colour = ink if ink is not None else self._text_colour(index, selected)
        if highlight is not None and _as_brush(index.data(Qt.ForegroundRole)) is None:
            # A fill without a text colour: dark ink on a light fill, light ink on a dark one.
            colour = QColor(T["g_text"] if highlight.color().lightness() > 140 else T["text"])
        sub = index.data(ROLE_SUB)
        align = index.data(Qt.TextAlignmentRole)
        if align is None:
            align = Qt.AlignLeft | Qt.AlignVCenter
        elif not isinstance(align, Qt.AlignmentFlag):
            align = Qt.AlignmentFlag(int(align))
        if not align & Qt.AlignVertical_Mask:
            align |= Qt.AlignVCenter
        if not sub:
            fm = QFontMetrics(font)
            painter.setFont(font)
            painter.setPen(colour)
            painter.drawText(cr, align, fm.elidedText(text, Qt.ElideRight, max(cr.width(), 0)))
            return
        top_font = QFont(font)
        top_font.setWeight(QFont.DemiBold)
        sub_font = self._small_font(option, T["f_xs"], mono=True)
        sub_font.setWeight(QFont.Normal)
        fm1, fm2 = QFontMetrics(top_font), QFontMetrics(sub_font)
        gap = 2
        y = cr.top() + (cr.height() - fm1.height() - fm2.height() - gap) // 2
        painter.setFont(top_font)
        painter.setPen(colour)
        painter.drawText(QRect(cr.left(), y, cr.width(), fm1.height()), Qt.AlignLeft | Qt.AlignVCenter,
                         fm1.elidedText(text, Qt.ElideRight, max(cr.width(), 0)))
        painter.setFont(sub_font)
        painter.setPen(QColor(self._pal()["mute"]))
        painter.drawText(QRect(cr.left(), y + fm1.height() + gap, cr.width(), fm2.height()),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         fm2.elidedText(str(sub), Qt.ElideRight, max(cr.width(), 0)))

    def _paint_check(self, painter, r, checked, enabled):
        pal = self._pal()
        painter.setOpacity(1.0 if enabled else _DISABLED_ALPHA)
        rf = QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(T["em2"] if checked else pal["cb_line"]), 1))
        painter.setBrush(QColor(T["em"] if checked else pal["cb_bg"]))
        painter.drawRoundedRect(rf, K["r_cb"], K["r_cb"])
        if checked:
            painter.setPen(QPen(QColor(K["white"]), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            x, y, s = rf.left(), rf.top(), rf.width()
            painter.drawPolyline(QPolygonF([QPointF(x + s * 0.24, y + s * 0.52),
                                            QPointF(x + s * 0.43, y + s * 0.70),
                                            QPointF(x + s * 0.76, y + s * 0.32)]))
        painter.setOpacity(1.0)

    def _paint_actions(self, painter, rect, actions):
        pal = self._pal()
        hover = getattr(self._view, "_hover_pos", None)
        for action, r in zip(actions, self.action_rects(rect, actions)):
            hot = action.enabled and hover is not None and r.contains(hover)
            if action.primary:
                base = QColor(action.colour or T["em"])
                bg = base.lighter(115) if (hot and action.colour) else QColor(T["em2"]) if hot else base
                line, ink = QColor(action.colour or T["em2"]), K["white"]
            else:
                bg = QColor(pal["btn_hover"] if hot else pal["btn_bg"])
                line, ink = QColor(pal["btn_line"]), pal["btn_tx"]
            painter.setOpacity(1.0 if action.enabled else _DISABLED_ALPHA)
            painter.setPen(QPen(line, 1))
            painter.setBrush(bg)
            painter.drawRoundedRect(QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5), T["r_s"], T["r_s"])
            icon = action.icon if isinstance(action.icon, QIcon) else _cell_icon(action.icon, ink)
            if icon is not None and not icon.isNull():
                side = K["d_icon"]
                icon.paint(painter, QRect(r.center().x() - side // 2 + 1, r.center().y() - side // 2 + 1,
                                          side, side))
        painter.setOpacity(1.0)

    def _paint_service_pills(self, painter, option, cr, items):
        """List mode (Manage Clients): each service a tinted pill (the mockup's .gpill), right-aligned,
        "+N" when they do not fit."""
        font = self._small_font(option, T["f_xs"])
        font.setWeight(QFont.DemiBold)
        fm = QFontMetrics(font)
        h, pad, gap = K["h_gpill"], K["pad_gpill"], K["gap_svc"]
        total = len(items)
        shown, used = 0, 0
        for i, (name, _colour) in enumerate(items):
            step = fm.horizontalAdvance(name) + 2 * pad + (gap if shown else 0)
            reserve = fm.horizontalAdvance(f"+{total}") + gap if i < total - 1 else 0
            if used + step + reserve > cr.width():
                break
            used += step
            shown += 1
        more = total - shown
        more_w = fm.horizontalAdvance(f"+{more}") + gap if more else 0
        x = cr.right() - used - more_w + 1
        cy = cr.center().y()
        painter.setFont(font)
        for name, colour in items[:shown]:
            w = fm.horizontalAdvance(name) + 2 * pad
            r = QRectF(x, cy - h / 2, w, h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_qcolor(colour, 0.13))
            painter.drawRoundedRect(r, h / 2, h / 2)
            painter.setPen(QColor(colour))
            painter.drawText(r, Qt.AlignCenter, name)
            x += w + gap
        if more:
            painter.setPen(QColor(self._pal()["mute"]))
            painter.drawText(QRectF(x, cy - h / 2, more_w, h), Qt.AlignLeft | Qt.AlignVCenter, f"+{more}")

    def _paint_services(self, painter, option, cr, items):
        if self.list_mode:
            self._paint_service_pills(painter, option, cr, items)
            return
        font = self._small_font(option, T["f_s"])
        fm = QFontMetrics(font)
        shown = self._services_shown(fm, items, cr.width())
        dot, gap = K["d_svc_dot"], K["gap_svc"]
        x, cy = cr.left(), cr.center().y()
        painter.setFont(font)
        for name, colour in items[:shown]:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(QRectF(x, cy - dot / 2 + 1, dot, dot))
            x += dot + T["s_1"]
            painter.setPen(QColor(self._pal()["svc_tx"]))
            room = max(cr.right() - x, 0)
            label = fm.elidedText(name, Qt.ElideRight, room)
            painter.drawText(QRect(x, cr.top(), room, cr.height()), Qt.AlignLeft | Qt.AlignVCenter, label)
            x += fm.horizontalAdvance(label) + gap
        if shown < len(items):
            painter.setPen(QColor(self._pal()["mute"]))
            painter.drawText(QRect(x, cr.top(), max(cr.right() - x, 0), cr.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, f"+{len(items) - shown}")

    # ---- filing-status chips (ROLE_FILINGS)
    _FILING_GAP = 4
    _FILING_PAD = 7

    def _filing_layout(self, option, cr, chips):
        """(font, [(QRectF, chip), ...], more rect or None, hidden count): chips left to right while they
        fit, keeping room for the "+N" counter when some do not."""
        font = self._small_font(option, T["f_xs"])
        fm = QFontMetrics(font)
        h = K["h_gpill"]
        top = cr.top() + (cr.height() - h) / 2
        # fractional advance rounded up plus 2 px slack: the screen's hinted text can run a pixel or
        # two wider than the integer metrics, which elided "Oct 26" to "Oct ..." with room to spare
        fmf = QFontMetricsF(font)
        widths = [math.ceil(fmf.horizontalAdvance(c[0])) + 2 + 2 * self._FILING_PAD for c in chips]
        # optional chips (5th field true) only fill the room the others leave; they never count in "+N"
        required = [(w, c) for w, c in zip(widths, chips) if not _filing_optional(c)]
        extras = [(w, c) for w, c in zip(widths, chips) if _filing_optional(c)]
        placed, x = [], cr.left()
        for i, (w, chip) in enumerate(required):
            rest = len(required) - i - 1
            need = w + (self._FILING_GAP + fm.horizontalAdvance(f"+{rest}") + 2 * self._FILING_PAD if rest else 0)
            if x + need > cr.right() + 1 and (i or rest):
                break
            placed.append((QRectF(x, top, min(w, cr.right() + 1 - x), h), chip))
            x += w + self._FILING_GAP
        hidden = len(required) - len(placed)
        more = None
        if hidden:
            more = QRectF(x, top, fm.horizontalAdvance(f"+{hidden}") + 2 * self._FILING_PAD, h)
        else:
            for w, chip in extras:
                if x + w > cr.right() + 1:
                    break
                placed.append((QRectF(x, top, w, h), chip))
                x += w + self._FILING_GAP
        return font, placed, more, hidden

    def _paint_filings(self, painter, option, cr, chips):
        font, placed, more, hidden = self._filing_layout(option, cr, chips)
        fm = QFontMetrics(font)
        painter.setFont(font)
        radius = K["h_gpill"] / 2
        for r, (text, fill, ink, _tip, *_opt) in placed:
            if fill:
                ink_c = QColor(ink)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(fill))
            else:
                # not captured: a quiet muted chip (faint tint, thin solid edge) so captured chips stand out
                mute = self._pal()["mute"]
                ink_c = QColor(mute)
                painter.setPen(QPen(_qcolor(mute, 0.35), 1))
                painter.setBrush(_qcolor(mute, 0.08))
            painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            painter.setPen(ink_c)
            room = int(r.width()) - 2 * self._FILING_PAD
            full = fm.horizontalAdvance(text) <= room + 2
            painter.drawText(r.adjusted(self._FILING_PAD, 0, -self._FILING_PAD, 0),
                             Qt.AlignLeft | Qt.AlignVCenter | (Qt.TextDontClip if full else 0),
                             text if full else fm.elidedText(text, Qt.ElideRight, max(room, 0)))
        if more is not None:
            painter.setPen(QPen(QColor(self._pal()["line"]), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(more.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            painter.setPen(QColor(self._pal()["mute"]))
            painter.drawText(more, Qt.AlignCenter, f"+{hidden}")

    def _filing_tooltip(self, option, cr, chips, pos):
        _font, placed, more, hidden = self._filing_layout(option, cr, chips)
        if pos is not None:
            for r, chip in placed:
                if r.contains(pos):
                    return chip[3] or chip[0]
            if more is not None and more.contains(pos):
                required = [c for c in chips if not _filing_optional(c)]
                return "\n\n".join(c[3] or c[0] for c in required[len(placed):])
            return ""
        return "\n\n".join(c[3] or c[0] for c in chips) if hidden else ""

    def _pill_metrics(self):
        """(font px, padding, dot diameter) of a cell pill."""
        if self.large_pills:
            return K["f_gpill_lg"], K["pad_gpill_lg"], K["d_pill_dot_lg"]
        return T["f_xs"], K["pad_gpill"], K["d_pill_dot"]

    def _pill_geometry(self, option, cr, text, dot):
        size, pad, d = self._pill_metrics()
        font = self._small_font(option, size)
        fm = QFontMetrics(font)
        dot_w = d + T["s_1"] + 1 if dot else 0
        shown = fm.elidedText(text, Qt.ElideRight, max(cr.width() - 2 * pad - dot_w, 0))
        return font, shown, min(cr.width(), fm.horizontalAdvance(shown) + 2 * pad + dot_w)

    def _paint_pill(self, painter, option, cr, text, tone="neutral", dot=False):
        bg, tx, bd = self._pill_colours(tone)
        if self.large_pills:
            h = K["h_gpill_lg"]
        else:
            h = K["h_pill"] if self.tone == "list" else K["h_gpill"]
        _size, pad, d = self._pill_metrics()
        font, shown, w = self._pill_geometry(option, cr, str(text), dot)
        r = QRectF(cr.left(), cr.top() + (cr.height() - h) / 2, w, h)
        painter.setPen(QPen(QColor(bd), 1) if bd != "transparent" else Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), h / 2, h / 2)
        x = r.left() + pad
        if dot:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(tx))
            painter.drawEllipse(QRectF(x, r.center().y() - d / 2, d, d))
            x += d + T["s_1"] + 1
        painter.setFont(font)
        painter.setPen(QColor(tx))
        painter.drawText(QRectF(x, r.top(), r.right() - x, h), Qt.AlignLeft | Qt.AlignVCenter, shown)

    def _paint_tag(self, painter, option, cr, text, tone="neutral"):
        bg, tx, bd = _TAG_TONES.get(tone) or _TAG_TONES["neutral"]
        font = self._small_font(option, T["f_xs"], mono=True)
        fm = QFontMetrics(font)
        pad, h = 7, K["h_tag"]
        shown = fm.elidedText(str(text), Qt.ElideRight, max(cr.width() - 2 * pad, 0))
        r = QRectF(cr.left(), cr.top() + (cr.height() - h) / 2,
                   min(cr.width(), fm.horizontalAdvance(shown) + 2 * pad), h)
        painter.setPen(QPen(QColor(bd), 1))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), K["r_xs"], K["r_xs"])
        painter.setFont(font)
        painter.setPen(QColor(tx))
        painter.drawText(r.adjusted(pad, 0, -pad, 0), Qt.AlignLeft | Qt.AlignVCenter, shown)

    # ---- clicks, keys and tooltips
    def editorEvent(self, event, model, option, index):
        kind = event.type()
        mouse = kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
        actions = index.data(ROLE_ACTIONS)
        if actions and mouse and event.button() == Qt.LeftButton:
            hit = self._action_at(option.rect, actions, event.position().toPoint())
            if hit is not None:
                if kind == QEvent.MouseButtonRelease and hit.enabled:
                    signal = getattr(self._view, "actionTriggered", None)
                    if signal is not None:
                        signal.emit(index.row(), index.column(), hit.key)
                return kind != QEvent.MouseButtonPress      # a press still selects the row
        flags = index.flags()
        if self._has_check(index) and flags & Qt.ItemIsEnabled:
            toggle = False
            if mouse and event.button() == Qt.LeftButton:
                inside = self._check_rect(option.rect).adjusted(-4, -4, 4, 4).contains(event.position().toPoint())
                if not inside:
                    return False
                toggle = kind == QEvent.MouseButtonRelease
            elif kind == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Select):
                toggle = True
            else:
                return False
            if toggle:
                state = Qt.Unchecked if _is_checked(index.data(Qt.CheckStateRole)) else Qt.Checked
                model.setData(index, state, Qt.CheckStateRole)
            return True
        return super().editorEvent(event, model, option, index)

    def cell_tooltip(self, option, index, pos=None):
        """What the cell's tooltip says: the button under `pos`, else the full text when it is cut."""
        actions = index.data(ROLE_ACTIONS)
        if actions:
            hit = self._action_at(option.rect, actions, pos) if pos is not None else None
            return hit.tooltip if hit else ""
        cr = self._content_rect(option.rect, index)
        filings = index.data(ROLE_FILINGS)
        if filings:
            return self._filing_tooltip(option, cr, filings, QPointF(pos) if pos is not None else None)
        services = index.data(ROLE_SERVICES)
        if services:
            fm = QFontMetrics(self._small_font(option, T["f_s"]))
            if self._services_shown(fm, services, cr.width()) < len(services):
                return ", ".join(name for name, _c in services)
            return ""
        pill = index.data(ROLE_PILL)
        if pill:
            _font, shown, _w = self._pill_geometry(option, cr, str(pill[0]), len(pill) > 2 and pill[2])
            return str(pill[0]) if shown != str(pill[0]) else ""
        tag = index.data(ROLE_TAG)
        text = str(tag[0]) if tag else str(index.data(Qt.DisplayRole) or "").replace("\n", " ")
        font = self._small_font(option, T["f_xs"], mono=True) if tag else self._text_font(option, index)
        room = cr.width() - (14 if tag else 0)
        return text if QFontMetrics(font).horizontalAdvance(text) > room else ""

    def helpEvent(self, event, view, option, index):
        if event.type() != QEvent.ToolTip or not index.isValid():
            return super().helpEvent(event, view, option, index)
        tip = self.cell_tooltip(option, index, event.pos())
        if not tip and not index.data(ROLE_ACTIONS) and index.data(Qt.ToolTipRole):
            return super().helpEvent(event, view, option, index)
        if tip:
            QToolTip.showText(event.globalPos(), tip, view)
        else:
            QToolTip.hideText()
        return True


class _GridHeader(QHeaderView):
    """The sticky header: upper-case, letter-spaced, elided, with a small sort arrow."""

    def __init__(self, tone, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setMinimumSectionSize(K["w_col_min"] // 2)
        self.tone = None
        self.set_tone(tone)

    def set_tone(self, tone):
        self.tone = tone
        self.setFixedHeight(K["h_list_head"] if tone == "list" else K["h_grid_head"])
        self.setStyleSheet(f"QHeaderView {{ background: {_GRID_TONES[tone]['head']}; border: none; }}")
        self.viewport().update()

    def _font(self):
        font = QFont(self.font())
        font.setPixelSize(T["f_xs"])
        font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
        return font

    def _text_rect(self, rect, logical):
        pad = K["pad_list_cell"] if self.tone == "list" else K["pad_cell"]
        r = rect.adjusted(pad, 0, -pad, 0)
        if self.isSortIndicatorShown() and self.sortIndicatorSection() == logical:
            r.setRight(r.right() - 12)
        return r

    def section_text(self, logical):
        return str(self.model().headerData(logical, Qt.Horizontal, Qt.DisplayRole) or "").upper()

    def paintSection(self, painter, rect, logical):
        pal = _GRID_TONES[self.tone]
        painter.save()
        if pal["head"] != "transparent":
            painter.fillRect(rect, QColor(pal["head"]))
        if pal["head_rule"] and self.visualIndex(logical) > 0:
            painter.fillRect(QRect(rect.left(), rect.top(), 1, rect.height()), QColor(pal["head_rule"]))
        if pal["head_line"]:
            painter.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), QColor(pal["head_line"]))
        font = self._font()
        r = self._text_rect(rect, logical)
        painter.setFont(font)
        painter.setPen(QColor(pal["head_text"]))
        painter.drawText(r, Qt.AlignLeft | Qt.AlignVCenter,
                         QFontMetrics(font).elidedText(self.section_text(logical), Qt.ElideRight, max(r.width(), 0)))
        view = self.parentWidget()
        if (isinstance(view, QAbstractItemView) and view.selectionBehavior() == QAbstractItemView.SelectItems
                and view.selectionModel() is not None
                and view.selectionModel().columnIntersectsSelection(logical, view.rootIndex())):
            # columns the cell range covers get an emerald underline (spreadsheet column cue)
            w = K["w_cell_cursor"]
            painter.fillRect(QRect(rect.left(), rect.bottom() + 1 - w, rect.width(), w), QColor(T["em"]))
        if self.isSortIndicatorShown() and self.sortIndicatorSection() == logical:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal["head_text"]))
            x, y = r.right() + 6, rect.center().y()
            up = self.sortIndicatorOrder() == Qt.AscendingOrder
            pts = ([QPointF(x - 4, y + 2), QPointF(x + 4, y + 2), QPointF(x, y - 3)] if up else
                   [QPointF(x - 4, y - 2), QPointF(x + 4, y - 2), QPointF(x, y + 3)])
            painter.drawPolygon(QPolygonF(pts))
        painter.restore()

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:
            logical = self.logicalIndexAt(event.pos())
            if logical >= 0 and not self.model().headerData(logical, Qt.Horizontal, Qt.ToolTipRole):
                rect = QRect(self.sectionViewportPosition(logical), 0, self.sectionSize(logical), self.height())
                text = self.section_text(logical)
                if QFontMetrics(self._font()).horizontalAdvance(text) > self._text_rect(rect, logical).width():
                    QToolTip.showText(event.globalPos(), text, self)
                else:
                    QToolTip.hideText()
                return True
        return super().viewportEvent(event)


def fit_column_widths(available, specs, manual=None, user_hidden=(), compact=False):
    """Widths for the columns of a grid `available` px wide (the rule from IMPLEMENTATION 4.2 / 4.7).

    specs: {col: spec} in on-screen order; a spec is a dict as DataGrid.set_column stores it. A column
    with a `width` is fixed (shrinks toward its `minimum` only when space is short); a column without
    one shares what is left by `stretch`, never under its minimum and never over `max_share` of the
    whole width. In COMPACT, `compact_hidden` columns hide; then, while even the minimums do not fit,
    the column with the highest `priority` hides (0 never does; rightmost first on a tie). `manual`
    widths (the user dragged them) replace the preferred width. user_hidden columns stay hidden and
    are not counted. Returns ({col: width} for the visible columns, set of columns fitting hid).
    """
    manual = manual or {}
    order = [c for c in specs if c not in user_hidden]
    pos = {c: i for i, c in enumerate(order)}
    hidden = {c for c in order if compact and specs[c]["compact_hidden"]}

    def pref(c):
        return manual.get(c) or specs[c]["width"]

    def minimum(c):
        m = specs[c]["minimum"]
        m = K["w_col_min"] if m is None else m
        return min(m, pref(c)) if pref(c) else m

    def visible():
        return [c for c in order if c not in hidden]

    while sum(minimum(c) for c in visible()) > available:
        optional = [c for c in visible() if specs[c]["priority"] > 0]
        if not optional:
            break
        hidden.add(max(optional, key=lambda c: (specs[c]["priority"], pos[c])))

    cols = visible()
    fixed = [c for c in cols if pref(c)]
    flex = [c for c in cols if not pref(c)]
    widths = {c: pref(c) for c in fixed}
    deficit = sum(widths.values()) - (available - sum(minimum(c) for c in flex))
    room = {c: widths[c] - minimum(c) for c in fixed}
    total_room = sum(room.values())
    if deficit > 0 and total_room > 0:
        # Shrink in proportion to how much room each fixed column has above its minimum.
        cut = min(deficit, total_room)
        for c in fixed:
            widths[c] -= int(cut * room[c] / total_room)

    left = available - sum(widths.values())
    free = list(flex)
    while free:
        weight = sum(specs[c]["stretch"] for c in free) or 1
        clamped = []
        for c in free:
            share = left * specs[c]["stretch"] / weight
            top = specs[c]["max_share"] * available if specs[c]["max_share"] else None
            if share < minimum(c):
                widths[c] = minimum(c)
            elif top is not None and share > top:
                widths[c] = int(top)
            else:
                continue
            clamped.append(c)
        if not clamped:
            for c in free:
                widths[c] = int(left * specs[c]["stretch"] / weight)
            widths[free[-1]] += left - sum(widths[c] for c in free)
            break
        for c in clamped:
            left -= widths[c]
            free.remove(c)
    if not flex and cols:
        widths[cols[-1]] += max(0, available - sum(widths.values()))
    # rounding in the shrink above can leave a few px over: take them from the widest columns that have room
    over = sum(widths.values()) - available
    while over > 0 and cols:
        c = max(cols, key=lambda k: widths[k] - minimum(k))
        take = min(over, max(0, widths[c] - minimum(c)))
        if take <= 0:
            break
        widths[c] -= take
        over -= take
    return widths, hidden


@lru_cache(maxsize=None)
def _grid_qss(tone):
    pal = _GRID_TONES[tone]
    return (
        f"QTableView {{ background: {pal['bg']}; border: none; outline: 0; color: {pal['text']};"
        f" font-size: {T['f_m']}px; gridline-color: {pal['line']};"
        f" selection-background-color: {pal['sel']}; selection-color: {pal['sel_text']}; }}"
        f"QTableView QTableCornerButton::section {{ background: {pal['head']}; border: none; }}"
    )


class DataGrid(QTableWidget):
    """A QTableWidget (so the items, and the search grid's cell-format engine on them, stay as they
    are) drawn by GridDelegate. See the module docstring for the API."""

    actionTriggered = Signal(int, int, str)     # row, column, CellAction.key
    columnsFitted = Signal(list)                # the columns fit_columns() hid for lack of width
    TONES = tuple(_GRID_TONES)

    def __init__(self, rows=0, columns=0, parent=None, *, tone="white", list_mode=False):
        super().__init__(rows, columns, parent)
        self._hover_row = -1
        self._hover_pos = None
        self._specs = {}
        self._fit_hidden = set()
        self._manual = {}
        self._fitting = False
        self.compact = False
        self.list_mode = list_mode
        self.setHorizontalHeader(_GridHeader(tone, self))
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.sectionResized.connect(self._on_section_resized)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.delegate = GridDelegate(self, tone)
        self.delegate.list_mode = list_mode
        self.setItemDelegate(self.delegate)
        if list_mode:
            header.hide()
            self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tone = None
        self.set_tone(tone)

    def selectionChanged(self, selected, deselected):
        """Qt repaints only the cells whose state changed, but a range's outline and the lit row
        numbers also live in the cells around it: repaint the rows spanned (plus one either side)."""
        super().selectionChanged(selected, deselected)
        if self.selectionBehavior() != QAbstractItemView.SelectItems:
            return
        rows = [r for sel in (selected, deselected) for rng in sel for r in (rng.top(), rng.bottom())]
        if not rows:
            return
        top = max(0, min(rows) - 1)
        bottom = min(self.rowCount() - 1, max(rows) + 1)
        y0 = self.rowViewportPosition(top)
        y1 = self.rowViewportPosition(bottom) + self.rowHeight(bottom)
        vp = self.viewport()
        y0, y1 = max(0, y0), min(vp.height(), y1)
        if y1 > y0:
            vp.update(QRect(0, y0, vp.width(), y1 - y0))
        self.horizontalHeader().viewport().update()   # the selected columns' underline

    def set_large_pills(self, on=True):
        """Draw ROLE_PILL cells as larger pills (taller, bigger text and dot)."""
        self.delegate.large_pills = bool(on)
        self.viewport().update()

    def set_tone(self, tone):
        if tone not in _GRID_TONES:
            raise ValueError(f"unknown DataGrid tone: {tone}")
        self.tone = tone
        self.delegate.tone = tone
        self.horizontalHeader().set_tone(tone)
        self.setStyleSheet(_grid_qss(tone))
        self._size_rows()
        self.viewport().update()

    def set_tall_rows(self, on):
        """52 px rows for two-line (ROLE_SUB) cells, as Tracker Dump's Client column."""
        self._tall = bool(on)
        self._size_rows()

    def _size_rows(self):
        rows = self.verticalHeader()
        tall = self.list_mode or getattr(self, "_tall", False)
        height = K["h_row_tall"] if tall else K["h_list_row"] if self.tone == "list" else T["h_row"]
        rows.setMinimumSectionSize(min(rows.minimumSectionSize(), height))
        rows.setDefaultSectionSize(height)

    # ---- columns
    def set_column(self, col, *, kind="text", width=None, minimum=None, stretch=1, max_share=None,
                   priority=0, compact_hidden=False):
        if kind not in GRID_KINDS:
            raise ValueError(f"unknown column kind: {kind}")
        self._specs[col] = {"kind": kind, "width": width, "minimum": minimum, "stretch": stretch,
                            "max_share": max_share, "priority": priority, "compact_hidden": compact_hidden}

    def column_kind(self, col):
        spec = self._specs.get(col)
        return spec["kind"] if spec else "text"

    def content_width(self, col):
        """The width column `col` needs to show its header and every plain-text cell whole: the widest
        text in the cell font (the heavier selected weight included) or the header label with its sort
        arrow, plus the cell padding."""
        from PySide6.QtWidgets import QStyleOptionViewItem
        option = QStyleOptionViewItem()
        option.font = self.font()
        pad = self.delegate._pad()
        header = self.horizontalHeader()
        hfm = QFontMetricsF(header._font())
        best = hfm.horizontalAdvance(header.section_text(col)) + 12
        model = self.model()
        metrics = {}
        for row in range(self.rowCount()):
            index = model.index(row, col)
            text = index.data(Qt.DisplayRole)
            if not text:
                continue
            font = self.delegate._text_font(option, index, selected=True)
            key = font.key()
            fm = metrics.get(key)
            if fm is None:
                fm = metrics[key] = QFontMetricsF(font)
            extra = K["d_cell_cb"] + T["s_2"] if self.delegate._has_check(index) else 0
            best = max(best, fm.horizontalAdvance(str(text)) + extra)
        return math.ceil(best) + 2 * pad + 4

    def _spec(self, col):
        return self._specs.get(col) or {"kind": "text", "width": None, "minimum": None, "stretch": 1,
                                         "max_share": None, "priority": 0, "compact_hidden": False}

    def fit_columns(self, available=None):
        n = self.columnCount()
        if not n:
            return []
        if available is None:
            available = self.viewport().width()
        header = self.horizontalHeader()
        order = [header.logicalIndex(v) for v in range(n)]
        user_hidden = {c for c in order if self.isColumnHidden(c) and c not in self._fit_hidden}
        widths, hidden = fit_column_widths(available, {c: self._spec(c) for c in order}, self._manual,
                                           user_hidden, self.compact)
        self._fitting = True
        try:
            for c in order:
                if c in user_hidden:
                    continue
                self.setColumnHidden(c, c in hidden)
                if c in widths:
                    self.setColumnWidth(c, max(widths[c], header.minimumSectionSize()))
        finally:
            self._fitting = False
        changed = hidden != self._fit_hidden
        self._fit_hidden = set(hidden)
        if changed:
            self.columnsFitted.emit(sorted(hidden))
        return sorted(hidden)

    def hidden_by_fit(self):
        return sorted(self._fit_hidden)

    def reset_manual_widths(self):
        self._manual.clear()
        self.fit_columns()

    def manual_widths(self):
        return dict(self._manual)

    def _on_section_resized(self, col, old, new):
        if not self._fitting and old > 0 and new > 0:
            self._manual[col] = new

    def set_compact(self, on):
        self.compact = bool(on)
        self.fit_columns()

    def apply_width_mode(self, mode):
        self.set_compact(str(getattr(mode, "value", mode)).lower() == "compact")

    # ---- hover (the delegate paints the row under the mouse and the button under it)
    def _set_hover(self, row, pos):
        old = self._hover_row
        self._hover_pos = pos
        if row != old:
            self._hover_row = row
            # only the row left and the row entered change: a whole-viewport repaint here cost ~87 ms
            # per row crossed with 120 Python-painted cells, and clicks queued behind it
            self._update_row(old)
        self._update_row(row)

    def _update_row(self, row):
        if row is None or row < 0 or row >= self.rowCount():
            return
        y = self.rowViewportPosition(row)
        if y < 0 and y + self.rowHeight(row) <= 0:
            return
        self.viewport().update(QRect(0, y, self.viewport().width(), self.rowHeight(row)))

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QEvent.MouseMove:
            pos = event.position().toPoint()
            self._set_hover(self.rowAt(pos.y()), pos)
        elif kind == QEvent.Leave:
            self._set_hover(-1, None)
        elif kind == QEvent.Resize and self._specs:
            result = super().viewportEvent(event)
            self.fit_columns()
            return result
        return super().viewportEvent(event)


class DarkListTable(DataGrid):
    """Dark list table for dialogs and settings (table.dt): muted caps header, hairline rows, the
    selected row dark-mint with the emerald edge; tags, pills and checkboxes drawn in cells."""

    def __init__(self, rows=0, columns=0, parent=None):
        super().__init__(rows, columns, parent, tone="list")
        self.setSelectionBehavior(QAbstractItemView.SelectRows)


# ---------------------------------------------------------------- GridFooter and GridFrame

@lru_cache(maxsize=None)
def _footer_qss(tone):
    pal = _GRID_TONES[tone]
    return (
        f"QFrame#KitGridFooter {{ background: {pal['foot']}; border: none;"
        f" border-top: 1px solid {pal['foot_line']}; }}"
        f"QWidget#KitGridHint {{ background: transparent; }}"
        f"QLabel#KitGridFootText {{ background: transparent; color: {pal['mute']};"
        f" font-size: {K['f_grid_foot']}px; }}"
    )


class GridFooter(QFrame):
    """The 30 px strip under a grid: a count on the left, keyboard hints on the right."""

    def __init__(self, parent=None, *, tone="white"):
        super().__init__(parent)
        self.setObjectName("KitGridFooter")
        self.setFixedHeight(K["h_grid_foot"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(K["pad_cell"], 0, K["pad_cell"], 0)
        self._lay.setSpacing(K["gap_strip"])
        self.count_label = QLabel("", self)
        self.count_label.setObjectName("KitGridFootText")
        self._lay.addWidget(self.count_label)
        self._lay.addStretch(1)
        self._hints = []
        self._keys = []
        self.compact = False
        self.tone = None
        self.set_tone(tone)

    def set_tone(self, tone):
        if tone not in _GRID_TONES:
            raise ValueError(f"unknown GridFooter tone: {tone}")
        self.tone = tone
        self.setStyleSheet(_footer_qss(tone))
        for key in self._keys:
            key.setStyleSheet(_key_qss(tone == "white"))

    def set_count(self, text):
        self.count_label.setText(text)

    def add_hint(self, keys, text="", *, compact_hide=False):
        """Key caps then a muted sentence ("Enter opens the top result"); compact_hide drops it in COMPACT."""
        holder = QWidget(self)
        holder.setObjectName("KitGridHint")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T["s_1"])
        for k in [keys] if isinstance(keys, str) else keys:
            key = Key(k, holder, light=self.tone == "white")
            self._keys.append(key)
            lay.addWidget(key)
        if text:
            label = QLabel(text, holder)
            label.setObjectName("KitGridFootText")
            lay.addWidget(label)
        self._lay.addWidget(holder)
        self._hints.append((holder, compact_hide))
        holder.setVisible(not (compact_hide and self.compact))
        return holder

    def add_widget(self, widget):
        self._lay.addWidget(widget)
        return widget

    def set_compact(self, on):
        self.compact = bool(on)
        for holder, compact_hide in self._hints:
            holder.setVisible(not (compact_hide and self.compact))

    def apply_width_mode(self, mode):
        self.set_compact(str(getattr(mode, "value", mode)).lower() == "compact")


class GridFrame(QFrame):
    """The rounded surface (.gridwrap) that holds a DataGrid and, under it, its GridFooter."""

    def __init__(self, grid, footer=None, parent=None):
        super().__init__(parent)
        self.setObjectName("KitGridFrame")
        self.grid = grid
        self.footer = footer
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        lay.addWidget(grid, 1)
        if footer is not None:
            lay.addWidget(footer)
        self.set_tone(grid.tone)

    def set_tone(self, tone):
        pal = _GRID_TONES[tone]
        self.grid.set_tone(tone)
        if self.footer is not None:
            self.footer.set_tone(tone)
        bg = pal["bg"] if pal["bg"] != "transparent" else T["card"]
        if pal["head"] != "transparent":
            # At fractional scales (125 %) the 1 px border and the 1 px margin do not land on the same
            # device pixels; the frame's own background shows in the gap. Painting it the border colour
            # keeps that sliver part of the border instead of a white ring around the dark header.
            bg = pal["wrap"]
        self.setStyleSheet(f"QFrame#KitGridFrame {{ background: {bg}; border: 1px solid {pal['wrap']};"
                           f" border-radius: {T['r_l']}px; }}")

    def apply_width_mode(self, mode):
        self.grid.apply_width_mode(mode)
        if self.footer is not None:
            self.footer.apply_width_mode(mode)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), T["r_l"], T["r_l"])
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))


# ---------------------------------------------------------------- frames (K-6)

def _px_font(widget, px, weight=None):
    font = QFont(widget.font())
    font.setPixelSize(px)
    if weight is not None:
        font.setWeight(weight)
    return font


def _is_compact_mode(mode):
    return str(getattr(mode, "value", mode)).lower() == "compact"


def set_page_margins(layout, compact=False):
    """A daily screen's outer rhythm (the mockup's .main): 16 / 20 / 12 with a 12 px gap; COMPACT 12 / 14 / 10."""
    if compact:
        layout.setContentsMargins(K["pad_main_h_c"], K["pad_main_top_c"], K["pad_main_h_c"], K["pad_main_bot_c"])
    else:
        layout.setContentsMargins(K["pad_main_h"], K["pad_main_top"], K["pad_main_h"], K["pad_main_bot"])
    layout.setSpacing(K["gap_main"])


# tone: (background, border, icon colour)
_ICON_TILE_TONES = {
    "emerald": (T["emdeep"], T["emline"], T["mint"]),
    "amber": (T["warndim"], T["warnline"], T["warn"]),
    "blue": (T["infodim"], T["infoline"], K["blue_tx"]),
}


class IconTile(QLabel):
    TONES = tuple(_ICON_TILE_TONES)

    def __init__(self, icon, tone="emerald", parent=None, *, large=False):
        super().__init__(parent)
        if tone not in _ICON_TILE_TONES:
            raise ValueError(f"unknown IconTile tone: {tone}")
        self.tone = tone
        bg, line, fg = _ICON_TILE_TONES[tone]
        side = K["d_dlg_ic_lg"] if large else K["d_dlg_ic"]
        self.setFixedSize(side, side)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(f"QLabel {{ background: {bg}; border: 1px solid {line};"
                           f" border-radius: {K['r_dlg_ic']}px; }}")
        ic = _icon(icon, fg)
        if ic is not None and not ic.isNull():
            self.setPixmap(ic.pixmap(K["d_icon_l"], K["d_icon_l"]))


class ServiceIcon(QLabel):
    """The client panel's service tile (the mockup's .svc .ic): 28 px, radius 7, svc_ic_bg ground, a 16 px
    icon in the portal's own colour."""

    def __init__(self, icon, color, parent=None):
        super().__init__(parent)
        side = K["d_svc_ic"]
        self.setFixedSize(side, side)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(f"QLabel {{ background: {K['svc_ic_bg']}; border: none;"
                           f" border-radius: {K['r_svc_ic']}px; }}")
        ic = _icon(icon, color)
        if ic is not None and not ic.isNull():
            self.setPixmap(ic.pixmap(K["d_icon"], K["d_icon"]))


class ListRow(QFrame):
    """A full-width card row with a hairline above it (none on the first): the mockup's .svc rows,
    padding 9 16, gap 10. layout() is its QHBoxLayout."""

    def __init__(self, parent=None, *, first=False):
        super().__init__(parent)
        self.setObjectName("KitListRow")
        top = "none" if first else f"1px solid {K['row_line']}"
        self.setStyleSheet(f"QFrame#KitListRow {{ background: transparent; border: none; border-top: {top}; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(T["s_4"], 9, T["s_4"], 9)
        lay.setSpacing(10)


class RowTitle(QLabel):
    """The 13 px semibold name in a ListRow; may shrink (elided by the layout) on a narrow panel."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setFont(_px_font(self, 13, QFont.DemiBold))
        self.setMinimumWidth(0)
        self.setStyleSheet("QLabel { background: transparent; }")   # the theme's QLabel ground showed as a strip


class DropArea(QFrame):
    """A dashed 1 px drop zone (the mockup's CSV file row): a muted sentence on the left, add_widget()
    on the right (a secondary Browse button). Dropping a file whose suffix is in `suffixes` emits
    fileDropped(path); the border turns mint while such a file is held over it."""

    fileDropped = Signal(str)

    def __init__(self, text="", parent=None, *, suffixes=()):
        super().__init__(parent)
        self.setObjectName("KitDropArea")
        self._suffixes = tuple(s.lower() for s in suffixes)
        self.setAcceptDrops(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(T["s_4"], T["s_3"], T["s_3"], T["s_3"])
        lay.setSpacing(T["s_3"])
        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        self.label.setStyleSheet(f"QLabel {{ color: {T['text2']}; background: transparent; }}")
        lay.addWidget(self.label, 1)
        self._set_hot(False)

    def set_text(self, text):
        self.label.setText(text)

    def text(self):
        return self.label.text()

    def add_widget(self, widget):
        self.layout().addWidget(widget, 0, Qt.AlignVCenter)

    def _set_hot(self, hot):
        line = K["drop_line_on"] if hot else K["drop_line"]
        self.setStyleSheet(f"QFrame#KitDropArea {{ background: transparent; border: 1px dashed {line};"
                           f" border-radius: {T['r_l']}px; }}")

    def _path_of(self, event):
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = urls[0].toLocalFile()
        if self._suffixes and not path.lower().endswith(self._suffixes):
            return None
        return path

    def dragEnterEvent(self, event):
        if self._path_of(event):
            self._set_hot(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_hot(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_hot(False)
        path = self._path_of(event)
        if path:
            event.acceptProposedAction()
            self.fileDropped.emit(path)


_HINT_TONES = {None: "muted", "muted": "muted", "emerald": "mint", "amber": "warn", "red": "warn"}


class Hint(QLabel):
    """A muted 11 px line for a card header (the mockup's "✓ Saved", "ⓘ Alt+1…9"). set_text / set_tone
    keep the Pill API, so a status Pill can be swapped for a Hint."""

    def __init__(self, text="", tone=None, parent=None):
        super().__init__(text, parent)
        self.setFont(_px_font(self, K["f_hint"]))
        self.set_tone(tone)

    def set_text(self, text):
        self.setText(text)

    def set_tone(self, tone):
        key = _HINT_TONES.get(tone, "muted")
        color = T.get(key) or T["muted"]
        self.setStyleSheet(f"QLabel {{ color: {color}; background: transparent; }}")


# Words that stay upper case when a schema label is sentence-cased (owner decision 5).
_LABEL_ACRONYMS = frozenset({
    "GSTIN", "GST", "PAN", "TAN", "DOB", "ID", "IT", "TDS", "UID", "CIN", "DIN", "LLP", "EPF", "ESI",
    "ESIC", "IEC", "MSME", "PT", "OTP", "URL", "IFSC", "UAN", "PF", "MCA", "ROC", "ITR", "EVC", "DSC",
    "TRACES", "HUF", "LLPIN", "UDYAM", "CA", "OK",
})


def sentence_label(text):
    """NAME OF COMPANY -> Name of company; GSTIN, PAN, TAN and DOB (and other acronyms) stay. Labels
    of five letters or fewer, and labels that are not all upper case, are shown as stored except that
    underscores read as spaces (GST_Password -> GST Password)."""
    raw = str(text or "")
    letters = [c for c in raw if c.isalpha()]
    if len(letters) <= 5 or raw != raw.upper():
        return raw.replace("_", " ")
    out = []
    for i, word in enumerate(raw.replace("_", " ").split(" ")):
        core = word.strip(".,:()/-")
        if core.upper() in _LABEL_ACRONYMS:
            out.append(word)
        else:
            out.append(word.capitalize() if i == 0 else word.lower())
    return " ".join(out)


@lru_cache(maxsize=None)
def _dialog_qss(full):
    border = "none" if full else f"1px solid {K['dlg_line']}"
    radius = 0 if full else T["r_l"]
    return (
        f"QFrame#KitDialog {{ background: {T['bg']}; border: {border}; border-radius: {radius}px; }}"
        f"QFrame#KitDlgHead {{ background: transparent; border: none;"
        f" border-bottom: 1px solid {T['line']}; border-radius: 0; }}"
        f"QFrame#KitDlgFoot {{ background: {K['dlg_ft_bg']}; border: none;"
        f" border-top: 1px solid {T['line']}; border-radius: 0; }}"
        f"QWidget#KitDlgBody, QWidget#KitDlgText {{ background: transparent; }}"
        f"QScrollArea#KitDlgScroll {{ background: transparent; border: none; }}"
        f"QScrollArea#KitDlgScroll > QWidget > QWidget#KitDlgBody {{ background: transparent; }}"
        f"QLabel#KitDlgTitle {{ color: {T['text']}; background: transparent; border: none;"
        f" font-size: {T['f_xl']}px; font-weight: 700; }}"
        f"QLabel#KitDlgPurpose {{ color: {T['muted']}; background: transparent; border: none;"
        f" font-size: {K['f_dlg_purpose']}px; }}"
        f"QLabel#KitDlgMessage {{ color: {T['text']}; background: transparent; border: none;"
        f" font-size: {T['f_m']}px; }}"
        f"QLabel#KitFieldKey {{ color: {T['muted']}; background: transparent; border: none;"
        f" font-size: {T['f_xs']}px; }}"
        f"QLabel#KitFieldVal {{ color: {T['text']}; background: transparent; border: none;"
        f" font-size: {T['f_m']}px; font-weight: 600; }}"
        f"QLabel#KitEmpty {{ color: {T['faint']}; background: transparent; border: none;"
        f" font-size: {T['f_s']}px; }}"
        f"QLabel#KitPreview {{ color: {T['faint']}; background: transparent;"
        f" border: 1px dashed {T['line2']}; border-radius: {T['r_m']}px; }}"
        f"QListWidget#KitList {{ background: {T['card']}; color: {T['text']}; border: 1px solid {T['line']};"
        f" border-radius: {T['r_m']}px; outline: none; font-size: {T['f_s']}px; }}"
        f"QListWidget#KitList::item {{ padding: {T['s_1']}px {T['s_2']}px; border: none; }}"
        f"QListWidget#KitList::item:selected {{ background: {T['hover']}; color: {T['mint']}; }}"
    )


class DialogFrame(QFrame):
    closeRequested = Signal()

    def __init__(self, title, purpose="", parent=None, *, icon="mdi.cog", tone="emerald",
                 full=False, scroll=False):
        super().__init__(parent)
        self.setObjectName("KitDialog")
        self._full = bool(full)
        self._primary = None
        self._footer_items = 0
        self._lead_stretch = None
        self.setSizePolicy(QSizePolicy.Expanding if full else QSizePolicy.Preferred, QSizePolicy.Expanding)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.header = QFrame(self)
        self.header.setObjectName("KitDlgHead")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(K["pad_dlg_h"], K["pad_dlg_hd_v"], K["pad_dlg_h"], K["pad_dlg_hd_v"])
        hl.setSpacing(T["s_3"])
        self.icon_tile = IconTile(icon, tone, self.header)
        hl.addWidget(self.icon_tile)
        text = QWidget(self.header)
        text.setObjectName("KitDlgText")
        tl = QVBoxLayout(text)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(1)
        self.title_label = _ElideLabel(title, text)
        self.title_label.setObjectName("KitDlgTitle")
        tl.addWidget(self.title_label)
        self.purpose_label = _ElideLabel(purpose, text)
        self.purpose_label.setObjectName("KitDlgPurpose")
        self.purpose_label.setVisible(bool(purpose))
        tl.addWidget(self.purpose_label)
        hl.addWidget(text, 1)
        self._header_right = QHBoxLayout()
        self._header_right.setContentsMargins(0, 0, 0, 0)
        self._header_right.setSpacing(T["s_2"])
        hl.addLayout(self._header_right)
        outer.addWidget(self.header)

        self.body = QWidget()
        self.body.setObjectName("KitDlgBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(K["pad_dlg_h"], K["pad_dlg_bd_v"], K["pad_dlg_h"], K["pad_dlg_bd_v"])
        self.body_layout.setSpacing(T["s_3"])
        self.body_layout.setAlignment(Qt.AlignTop)
        self.scroll_area = None
        if scroll:
            self.scroll_area = QScrollArea(self)
            self.scroll_area.setObjectName("KitDlgScroll")
            self.scroll_area.setFrameShape(QFrame.NoFrame)
            self.scroll_area.setWidgetResizable(True)
            self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.scroll_area.setWidget(self.body)
            outer.addWidget(self.scroll_area, 1)
        else:
            self.body.setParent(self)
            outer.addWidget(self.body, 1)

        self.footer = QFrame(self)
        self.footer.setObjectName("KitDlgFoot")
        self._footer_layout = QHBoxLayout(self.footer)
        self._footer_layout.setContentsMargins(K["pad_dlg_h"], K["pad_dlg_ft_v"], K["pad_dlg_h"], K["pad_dlg_ft_v"])
        self._footer_layout.setSpacing(K["gap_dlg_ft"])
        self._footer_layout.addStretch(1)
        self.footer.hide()
        outer.addWidget(self.footer)

        self.set_full(full)

    def title(self):
        return self.title_label.text()

    def set_title(self, title):
        self.title_label.setText(title)

    def purpose(self):
        return self.purpose_label.text()

    def set_purpose(self, purpose):
        self.purpose_label.setText(purpose)
        self.purpose_label.setVisible(bool(purpose))

    def is_full(self):
        return self._full

    def set_full(self, on):
        self._full = bool(on)
        self.setStyleSheet(_dialog_qss(self._full))
        self.setSizePolicy(QSizePolicy.Expanding if self._full else QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._update_mask()

    def add_widget(self, widget, stretch=0):
        self.body_layout.addWidget(widget, stretch)
        return widget

    def add_header_widget(self, widget):
        self._header_right.addWidget(widget)
        return widget

    def add_close_button(self, tooltip="Close (Esc)"):
        btn = IconButton("mdi.close", tooltip, self.header, variant="bordered")
        btn.clicked.connect(self.closeRequested)
        return self.add_header_widget(btn)

    def add_action(self, widget_or_text, *, variant="secondary", icon=None, tooltip=""):
        if isinstance(widget_or_text, str):
            widget = LabelledAction(widget_or_text, self.footer, variant=variant, icon=icon, tooltip=tooltip)
        else:
            widget = widget_or_text
        if isinstance(widget, LabelledAction) and widget.variant == "primary":
            if self._primary is not None:
                raise ValueError("a dialog footer has one primary action")
            self._primary = widget
        self._footer_layout.addWidget(widget)
        self._footer_items += 1
        self.footer.show()
        return widget

    def add_footer_spacer(self):
        """Left items go before this call; what is added after it sits at the right edge."""
        self._footer_layout.setStretch(0, 0)
        self._footer_layout.addStretch(1)

    def primary_action(self):
        return self._primary

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            event.accept()
            self.closeRequested.emit()
            return
        super().keyPressEvent(event)

    def _update_mask(self):
        if self._full or self.width() <= 0:
            self.clearMask()
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), T["r_l"], T["r_l"])
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_mask()


_MESSAGE_LOOK = {
    "info": ("mdi.information-outline", "blue"),
    "question": ("mdi.help-circle-outline", "emerald"),
    "warning": ("mdi.alert-outline", "amber"),
    "critical": ("mdi.alert-octagon-outline", "amber"),
}


def _run_message(parent, title, text, level, actions):
    index = _choose(parent, title, text, level, [(label, variant) for label, variant, _ in actions], None)
    return index is not None and actions[index][2]


def _choose(parent, title, text, level, actions, escape):
    """actions: [(label, variant), ...] left to right. Returns the clicked index, `escape` on Esc."""
    icon, tone = _MESSAGE_LOOK[level]
    dlg = QDialog(parent)
    dlg.setModal(True)
    dlg.setWindowTitle(title)
    dlg.setMinimumWidth(K["w_msg"])
    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(0, 0, 0, 0)
    frame = DialogFrame(title, "", dlg, icon=icon, tone=tone)
    outer.addWidget(frame)
    frame.closeRequested.connect(dlg.reject)
    body = QLabel(text, frame)
    body.setObjectName("KitDlgMessage")
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
    frame.add_widget(body)
    picked = [escape]
    for index, (label, variant) in enumerate(actions):
        button = frame.add_action(label, variant=variant)
        button.setAutoDefault(False)
        if variant in ("primary", "danger"):
            button.setDefault(True)
            button.setFocus()
        button.clicked.connect(lambda _=False, i=index: (picked.__setitem__(0, i), dlg.accept()))
    dlg.exec()
    return picked[0]


_SB = QMessageBox.StandardButton
# Footer order (left to right) and label of each standard button; the accepting ones sit on the right.
_STANDARD = [
    (_SB.Help, "Help"), (_SB.Reset, "Reset"), (_SB.Discard, "Discard"), (_SB.Abort, "Abort"),
    (_SB.Ignore, "Ignore"), (_SB.Cancel, "Cancel"), (_SB.Close, "Close"), (_SB.NoToAll, "No to all"),
    (_SB.No, "No"), (_SB.Retry, "Retry"), (_SB.Apply, "Apply"), (_SB.Open, "Open"),
    (_SB.YesToAll, "Yes to all"), (_SB.Save, "Save"), (_SB.SaveAll, "Save all"), (_SB.Ok, "OK"),
    (_SB.Yes, "Yes"),
]
_ESCAPE_ORDER = (_SB.Cancel, _SB.No, _SB.Close, _SB.Abort, _SB.Ignore)


def _standard_box(parent, title, text, level, buttons, default, danger):
    try:
        flags = int(buttons.value) if hasattr(buttons, "value") else int(buttons)
    except (TypeError, ValueError):
        flags = int(_SB.Ok.value)
    shown = [(b, label) for b, label in _STANDARD if flags & int(b.value)] or [(_SB.Ok, "OK")]
    kinds = [b for b, _ in shown]
    if default is None or default == _SB.NoButton or default not in kinds:
        default = kinds[-1]
    escape = next((b for b in _ESCAPE_ORDER if b in kinds), kinds[0] if len(kinds) == 1 else _SB.NoButton)
    actions = [(label, ("danger" if danger else "primary") if b == default else "secondary")
               for b, label in shown]
    index = _choose(parent, title, text, level, actions, None)
    return escape if index is None else kinds[index]


class MessageBox:
    """Drop-in for the QMessageBox statics, drawn as a kit dialog (see the module docstring)."""

    @staticmethod
    def information(parent, title, text, buttons=_SB.Ok, defaultButton=_SB.NoButton, *, danger=False):
        return _standard_box(parent, title, text, "info", buttons, defaultButton, danger)

    @staticmethod
    def warning(parent, title, text, buttons=_SB.Ok, defaultButton=_SB.NoButton, *, danger=False):
        return _standard_box(parent, title, text, "warning", buttons, defaultButton, danger)

    @staticmethod
    def critical(parent, title, text, buttons=_SB.Ok, defaultButton=_SB.NoButton, *, danger=False):
        return _standard_box(parent, title, text, "critical", buttons, defaultButton, danger)

    @staticmethod
    def question(parent, title, text, buttons=_SB.Yes | _SB.No, defaultButton=_SB.NoButton, *,
                 danger=False):
        return _standard_box(parent, title, text, "question", buttons, defaultButton, danger)

    @staticmethod
    def choose(parent, title, text, choices, *, level="question", escape=None):
        return _choose(parent, title, text, level, list(choices), escape)


def show_message(parent, title, text, level="info"):
    """Kit replacement for QMessageBox.information / warning / critical: one OK."""
    _run_message(parent, title, text, level, [("OK", "primary", True)])


def ask_confirm(parent, title, text, *, yes="Yes", no="No", level="question", danger=False):
    """Kit replacement for QMessageBox.question: True when the user picks yes."""
    yes_variant = "danger" if danger else "primary"
    return _run_message(parent, title, text, level, [(no, "secondary", False), (yes, yes_variant, True)])


class Scrim(QWidget):
    closeRequested = Signal()

    def __init__(self, parent, dialog=None, *, desk=False):
        super().__init__(parent)
        self.setObjectName("KitScrim")
        self.setStyleSheet("QWidget#KitScrim { background: transparent; }")
        self.setFocusPolicy(Qt.StrongFocus)
        self.desk = bool(desk)
        self._dialog = None
        self._lay = QVBoxLayout(self)
        self.hide()
        if parent is not None:
            parent.installEventFilter(self)
        if dialog is not None:
            self.set_dialog(dialog)

    def dialog(self):
        return self._dialog

    def set_dialog(self, dialog):
        if self._dialog is not None:
            self._lay.removeWidget(self._dialog)
            self._dialog.closeRequested.disconnect(self.closeRequested)
            self._dialog.setParent(None)
        self._dialog = dialog
        dialog.setParent(self)
        dialog.closeRequested.connect(self.closeRequested)
        if dialog.is_full():
            self._lay.setContentsMargins(0, 0, 0, 0)
            self._lay.addWidget(dialog)
        else:
            gap = K["gap_scrim"]
            self._lay.setContentsMargins(gap, gap, gap, gap)
            self._lay.addWidget(dialog, 0, Qt.AlignCenter)

    def cover_parent(self):
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())

    def open(self):
        self.cover_parent()
        self.show()
        self.raise_()
        if self._dialog is not None:
            self._dialog.setFocus()

    def dismiss(self):
        self.hide()

    def eventFilter(self, obj, event):
        if QCoreApplication.closingDown():
            return False
        if obj is self.parentWidget() and event.type() == QEvent.Resize and self.isVisible():
            self.cover_parent()
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        p = QPainter(self)
        if self.desk:
            p.fillRect(self.rect(), QColor(K["scrim_desk"]))
        else:
            p.fillRect(self.rect(), QColor(0, 0, 0, K["scrim_alpha"]))
        p.end()

    def mousePressEvent(self, event):
        event.accept()
        if self._dialog is None or not self._dialog.geometry().contains(event.position().toPoint()):
            self.closeRequested.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            event.accept()
            self.closeRequested.emit()
            return
        super().keyPressEvent(event)


@lru_cache(maxsize=None)
def _page_hd_qss(compact, title_px=None):
    size = title_px or (T["f_xl"] if compact else T["f_xxl"])
    return (
        "QFrame#KitPageHeader, QWidget#KitPageHeadText { background: transparent; border: none; }"
        f"QLabel#KitPageTitle {{ color: {T['text']}; background: transparent; border: none;"
        f" font-size: {size}px; font-weight: 700; }}"
        f"QLabel#KitPageCount {{ color: {T['muted']}; background: {T['card']};"
        f" border: 1px solid {T['line']}; border-radius: {K['r_count']}px;"
        f" padding: 1px {K['pad_count_h']}px; font-size: {T['f_s']}px; }}"
        f"QLabel#KitPageLead {{ color: {T['muted']}; background: transparent; border: none;"
        f" font-size: {T['f_s']}px; }}"
    )


class PageHeader(QFrame):
    def __init__(self, title="", parent=None, *, count="", lead="", title_px=None):
        super().__init__(parent)
        self._title_px = title_px
        self.setObjectName("KitPageHeader")
        self.setMinimumHeight(K["h_page_hd"])
        self._compact = False
        self._leading = 0
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(K["gap_page_hd"])
        text = QWidget(self)
        text.setObjectName("KitPageHeadText")
        col = QVBoxLayout(text)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(K["gap_page_hd"])
        self.title_label = _ElideLabel(title, text)
        self.title_label.setObjectName("KitPageTitle")
        row.addWidget(self.title_label)
        self.count_label = QLabel(str(count), text)
        self.count_label.setObjectName("KitPageCount")
        self.count_label.setVisible(bool(count))
        self.count_label.setFixedHeight(K["h_count"])
        row.addWidget(self.count_label, 0, Qt.AlignVCenter)
        row.addStretch(1)
        col.addLayout(row)
        self.lead_label = _ElideLabel(lead, text)
        self.lead_label.setObjectName("KitPageLead")
        self.lead_label.setVisible(bool(lead))
        col.addWidget(self.lead_label)
        self._lay.addWidget(text, 1)
        self.setStyleSheet(_page_hd_qss(False, self._title_px))

    def set_title_px(self, px):
        """The title's pixel size (Settings pages use 19 px; None goes back to the default)."""
        self._title_px = px
        self.setStyleSheet(_page_hd_qss(self._compact, self._title_px))

    def title(self):
        return self.title_label.text()

    def set_title(self, title):
        self.title_label.setText(title)

    def count(self):
        return self.count_label.text()

    def set_count(self, count):
        self.count_label.setText(str(count) if count not in (None, "") else "")
        self.count_label.setVisible(count not in (None, ""))

    def lead(self):
        return self.lead_label.text()

    def set_lead(self, lead):
        self.lead_label.setText(lead)
        self.lead_label.setVisible(bool(lead) and not self._compact)

    def add_leading(self, widget):
        self._lay.insertWidget(self._leading, widget)
        self._leading += 1
        return widget

    def add_action(self, widget):
        self._lay.addWidget(widget)
        return widget

    def is_compact(self):
        return self._compact

    def set_compact(self, on):
        self._compact = bool(on)
        self.setStyleSheet(_page_hd_qss(self._compact, self._title_px))
        self.lead_label.setVisible(bool(self.lead_label.text()) and not self._compact)

    def apply_width_mode(self, mode):
        self.set_compact(_is_compact_mode(mode))


_TILE_TONES = {
    None: T["text"],
    "emerald": T["mint"],
    "amber": T["warn"],
    "red": T["dangertx"],
    "blue": K["blue_tx"],
    "orange": K["orange"],
}


class Tile(_ReasonMixin, QAbstractButton):
    TONES = tuple(_TILE_TONES)

    def __init__(self, value="", label="", parent=None, *, tone=None, checked=False, tooltip=""):
        super().__init__(parent)
        if tone not in _TILE_TONES:
            raise ValueError(f"unknown Tile tone: {tone}")
        self._value = str(value)
        self._label = label
        self._tone = tone
        self._tip = tooltip
        self._compact = False
        self._hover = False
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._refresh()

    def value(self):
        return self._value

    def set_value(self, value):
        self._value = str(value)
        self._refresh()

    def label(self):
        return self._label

    def set_label(self, label):
        self._label = label
        self._refresh()

    def tone(self):
        return self._tone

    def set_tone(self, tone):
        if tone not in _TILE_TONES:
            raise ValueError(f"unknown Tile tone: {tone}")
        self._tone = tone
        self.update()

    def is_compact(self):
        return self._compact

    def set_compact(self, on):
        self._compact = bool(on)
        self._refresh()

    def apply_width_mode(self, mode):
        self.set_compact(_is_compact_mode(mode))

    def is_elided(self):
        return QFontMetrics(self._label_font()).horizontalAdvance(self._label) > self._text_width()

    def _value_font(self):
        return _px_font(self, K["f_tile_num_sm"] if self._compact else K["f_tile_num"], QFont.Bold)

    def _label_font(self):
        return _px_font(self, T["f_s"], QFont.Normal)

    def _pad(self):
        return ((K["pad_tile_h_sm"], K["pad_tile_v_sm"]) if self._compact
                else (K["pad_tile_h"], K["pad_tile_v"]))

    def _text_width(self):
        return max(0, self.width() - 2 * self._pad()[0])

    def _value_height(self):
        return K["h_tile_num_sm"] if self._compact else K["h_tile_num"]

    def _height(self):
        floor = K["h_tile_sm"] if self._compact else K["h_tile"]
        need = 2 * self._pad()[1] + self._value_height() + K["h_tile_lbl"]
        return max(floor, need)

    def _refresh(self):
        self.setFixedHeight(self._height())
        self.setAccessibleName(f"{self._value} {self._label}".strip())
        self._sync_tip()
        self.updateGeometry()
        self.update()

    def _sync_tip(self):
        if self.disabled_reason:
            return
        self.setToolTip(self._tip or (self._label if self.is_elided() else ""))

    def sizeHint(self):
        w = max(QFontMetrics(self._value_font()).horizontalAdvance(self._value),
                QFontMetrics(self._label_font()).horizontalAdvance(self._label))
        return QSize(w + 2 * self._pad()[0], self._height())

    def minimumSizeHint(self):
        return QSize(2 * self._pad()[0] + 24, self._height())

    def changeEvent(self, event):
        super().changeEvent(event)
        # the app sheet's font arrives at polish, after __init__ measured the height
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_tip()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        alpha = 1.0 if self.isEnabled() else _DISABLED_ALPHA
        line = T["em"] if self.isChecked() else (T["line2"] if self._hover and self.isEnabled() else T["line"])
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(_qcolor(line, alpha), 1.0))
        p.setBrush(QBrush(_qcolor(T["card"], alpha)))
        p.drawRoundedRect(r, K["r_tile"], K["r_tile"])
        if self.hasFocus() and self.isEnabled():
            p.setPen(QPen(QColor(T["mint"]), 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), K["r_tile"] - 1, K["r_tile"] - 1)
        pad_h, pad_v = self._pad()
        width = self._text_width()
        vfont = self._value_font()
        p.setFont(vfont)
        p.setPen(_qcolor(_TILE_TONES[self._tone], alpha))
        vh = self._value_height()
        p.drawText(QRectF(pad_h, pad_v, width, vh), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(vfont).elidedText(self._value, Qt.ElideRight, width))
        lfont = self._label_font()
        p.setFont(lfont)
        p.setPen(_qcolor(T["muted"], alpha))
        p.drawText(QRectF(pad_h, pad_v + vh, width, QFontMetrics(lfont).height()),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(lfont).elidedText(self._label, Qt.ElideRight, width))
        p.end()


_LOG_TAGS = {"guard": "amber", "sync": "emerald", "err": "red", "peer": "blue", "net": "purple"}
_LOG_TONES = {
    "neutral": T["text2"],
    "amber": T["warn"],
    "emerald": T["mint"],
    "red": T["dangertx"],
    "blue": K["blue_tx"],
    "purple": T["purple"],
}


class LogView(QPlainTextEdit):
    TONES = tuple(_LOG_TONES)

    def __init__(self, parent=None, *, max_lines=500):
        super().__init__(parent)
        self.setObjectName("KitLog")
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.document().setMaximumBlockCount(max_lines)
        font = QFont(_MONO)
        font.setStyleHint(QFont.Monospace)
        font.setPixelSize(K["f_log"])
        self.setFont(font)
        self.setStyleSheet(
            f"QPlainTextEdit#KitLog {{ background: {K['log_bg']}; color: {T['text2']};"
            f" border: 1px solid {K['log_line']}; border-radius: {K['r_log']}px;"
            f" padding: {K['pad_log_v']}px {K['pad_log_h']}px; selection-background-color: {T['emdim']}; }}")
        self._started = False
        self._stick = False
        self.verticalScrollBar().rangeChanged.connect(self._follow_range)
        self.verticalScrollBar().valueChanged.connect(self._track_value)
        self._block = QTextBlockFormat()
        self._block.setLineHeight(165.0, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)

    def _fmt(self, colour, bold=False):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(colour))
        fmt.setFontWeight(QFont.Bold if bold else QFont.Normal)
        return fmt

    def add_line(self, message, tag="", *, tone=None, ts=""):
        if tone is not None and tone not in _LOG_TONES:
            raise ValueError(f"unknown LogView tone: {tone}")
        bar = self.verticalScrollBar()
        self._stick = bar.value() >= bar.maximum() - 2
        cur = QTextCursor(self.document())
        cur.movePosition(QTextCursor.End)
        if self._started:
            cur.insertBlock(self._block)
        else:
            cur.setBlockFormat(self._block)
            self._started = True
        if ts:
            cur.insertText(ts + " ", self._fmt(K["log_ts"]))
        if tag:
            tone = tone or _LOG_TAGS.get(tag.lower(), "neutral")
            cur.insertText(tag.ljust(K["w_log_tag"]) + " ", self._fmt(_LOG_TONES[tone], bold=True))
        cur.insertText(message, self._fmt(T["text2"]))
        if self._stick:
            bar.setValue(bar.maximum())

    def _follow_range(self, _low, high):
        # the scroll range grows after the layout catches up with the new line, not inside add_line
        if self._stick:
            self.verticalScrollBar().setValue(high)

    def _track_value(self, value):
        self._stick = value >= self.verticalScrollBar().maximum() - 2

    def lines(self):
        return self.toPlainText().split("\n") if self._started else []

    def line_count(self):
        return len(self.lines())

    def clear_log(self):
        self.clear()
        self._started = False


# ---------------------------------------------------------------- Shell sidebar (R-2)

@lru_cache(maxsize=None)
def _nav_label_qss():
    return (
        f"QLabel {{ background: transparent; color: {T['faint']}; font-size: {K['f_nav_label']}px;"
        f" font-weight: 600; padding: {K['pad_nav_h']}px {T['s_2']}px 4px {T['s_2']}px; }}"
    )


class NavLabel(QLabel):
    """Upper-case group label of the sidebar (Clients / Tools / Admin)."""

    def __init__(self, text, parent=None):
        super().__init__(text.upper(), parent)
        font = self.font()
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
        self.setFont(font)
        self.setStyleSheet(_nav_label_qss())


class NavItem(QPushButton):
    """Sidebar entry: icon + text (+ optional Key hint), drawn by the widget. set_active(on) marks the
    page that is showing (mint wash and a bar on the left edge). edge_inset: the sidebar passes 10, so the
    bar sits on the sidebar's edge and the wash and text start inside it, as the mockup's .nav::before."""

    def __init__(self, text, parent=None, *, icon=None, hint=None, tooltip="", edge_inset=0):
        super().__init__(text, parent)
        self._icon_spec = icon
        self._icons = {}
        self._active = False
        self._inset = int(edge_inset)
        self.setFixedHeight(K["h_nav"])
        # paints itself; the app sheet's QDialog QPushButton min-height would make it 40 px in a dialog
        self.setStyleSheet(f"QPushButton {{ min-height: {K['h_nav']}px; max-height: {K['h_nav']}px; padding: 0px;"
                           " border: none; background: transparent; }")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(text)
        if tooltip:
            self.setToolTip(tooltip)
        self._key = None
        if hint:
            self._key = Key(hint, self)
            self._key.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._place_key()

    def set_active(self, on):
        on = bool(on)
        if on != self._active:
            self._active = on
            self.setProperty("active", on)
            self.update()

    def is_active(self):
        return self._active

    def _place_key(self):
        if self._key is not None:
            self._key.adjustSize()
            self._key.move(self.width() - K["pad_nav_h"] - self._key.width(),
                           (self.height() - self._key.height()) // 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_key()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def _nav_icon(self, colour):
        icon = self._icons.get(colour)
        if icon is None:
            icon = self._icons[colour] = _icon(self._icon_spec, colour)
        return icon

    def paintEvent(self, event):
        hover = self.underMouse() and self.isEnabled()
        if self._active:
            bg, fg = T["emdim"], T["text"]
        elif hover:
            bg, fg = T["raise"], T["text"]
        else:
            bg, fg = None, K["nav_tx"]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self._inset, 0, self.width() - self._inset, self.height()).adjusted(0.5, 0.5, -0.5, -0.5)
        if bg:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(rect, T["r_m"], T["r_m"])
        if self._active:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["em"]))
            bar = QRectF(0, 8, K["w_nav_bar"], self.height() - 16)
            p.drawRoundedRect(bar, K["w_nav_bar"], K["w_nav_bar"])
        if self.hasFocus():
            p.setPen(QPen(QColor(T["mint"]), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), T["r_m"], T["r_m"])
        x = self._inset + K["pad_nav_h"]
        icon = self._nav_icon(fg) if self._icon_spec else None
        if icon is not None and not icon.isNull():
            side = 16
            icon.paint(p, x, (self.height() - side) // 2, side, side)
            x += side + K["gap_nav"]
        font = QFont(self.font())
        font.setPixelSize(K["f_nav"])
        font.setWeight(QFont.DemiBold if self._active else QFont.Medium)
        p.setFont(font)
        p.setPen(QColor(fg))
        right = self.width() - K["pad_nav_h"]
        if self._key is not None:
            right -= self._key.width() + K["gap_nav"]
        text = QFontMetrics(font).elidedText(self.text(), Qt.ElideRight, max(right - x, 0))
        p.drawText(QRect(x, 0, max(right - x, 0), self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()


@lru_cache(maxsize=None)
def sidebar_qss():
    """Style sheet of the shell sidebar frame (#Sidebar): surface, brand, admin row, staff row, version.
    The app theme paints every plain QWidget, so each container carries its own transparent rule."""
    transparent = ("QWidget#SidebarBrand, QWidget#SidebarAdminRow, QWidget#SidebarProfileRow,"
                   " QWidget#SidebarPadRow,"
                   " QWidget#SidebarScrollContent, QWidget#SidebarGroup,"
                   " QScrollArea#SidebarScroll, QScrollArea#SidebarScroll > QWidget > QWidget"
                   " { background: transparent; border: none; }")
    return (
        f"QFrame#Sidebar {{ background: {T['side']}; border: none; border-right: 1px solid {T['line']}; }}"
        + transparent +
        f"QLabel#SidebarLogo {{ background: transparent; border: none; }}"
        f"QLabel#SidebarTitle {{ background: transparent; color: {T['text']}; font-size: {K['f_btn']}px;"
        f" font-weight: 700; }}"
        f"QLabel#SidebarSub {{ background: transparent; color: {T['muted']}; font-size: {T['f_xs']}px;"
        f" font-weight: 500; }}"
        f"QLabel#SidebarSection {{ background: transparent; color: {K['sb_tx']}; font-size: {T['f_s']}px; }}"
        f"QFrame#SidebarDivider {{ background: {T['line']}; border: none; min-height: 1px; max-height: 1px; }}"
        f"QLabel#SidebarProfile {{ background: {T['em']}; border-radius: {K['d_avatar'] // 2}px; }}"
        f"QLabel#SidebarProfileName {{ background: transparent; color: {K['me_tx']}; font-size: {T['f_s']}px;"
        f" font-weight: 600; }}"
        f"QLabel#SidebarVersion {{ background: transparent; color: {T['faint']}; font-size: {K['f_sb_ver']}px; }}"
    )
