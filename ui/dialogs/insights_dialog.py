"""
ui/dialogs/insights_dialog.py
-----------------------------
Tracker Dump -> Preferences -> "Insights…" (blueprint Part F step 5): how well Sera Insights is doing,
measured on the office's own history, and its few settings.

  * status: the champion model, when it was trained, whether it beats the baseline (the card's gate)
  * settings: show the card (automatic / always / never), how many clients the card lists
  * accuracy trend: recall@k per month and per form, model against the baseline
  * retrain decisions: every monthly champion / challenger decision with both scores
  * data: filing events by source (exact vs. backfilled)
  * not applicable: client x form pairs taken out of the recommendations (Part D.3)

Reads app_settings and a few counts only: nothing heavy runs on the UI thread. "Retrain now" and
"Refresh lists" ask the background service (core/insights/service.py) to run.
"""

import json

from PySide6.QtWidgets import QDialog, QHBoxLayout, QTableWidgetItem, QVBoxLayout, QWidget

from core.insights import learn
from core.insights import periods as P
from core.insights import service as insights_service
from ui.components.kit import (
    Banner, Card, DarkListTable, DialogFrame, FieldLabel, Input, LabelledAction, Select, SettingRow, show_message,
)
from ui.utils.tokens import TOKENS

ENABLE_CHOICES = (("auto", "Automatically, once it beats the simple baseline"),
                  ("1", "Always"), ("0", "Never"))


def _pct(v) -> str:
    return "–" if v is None else f"{v * 100:.0f}%"


def _grid(headers: list) -> DarkListTable:
    g = DarkListTable(0, len(headers))
    g.setHorizontalHeaderLabels(headers)
    g.setMinimumHeight(150)
    g.setEditTriggers(DarkListTable.NoEditTriggers)
    return g


def _fill(grid: DarkListTable, rows: list) -> None:
    grid.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            grid.setItem(r, c, QTableWidgetItem(str(v)))
    for c in range(grid.columnCount()):                 # every column at least as wide as its text
        grid.set_column(c, minimum=grid.content_width(c), stretch=1)
    grid.fit_columns()


class InsightsDialog(QDialog):
    def __init__(self, db, parent=None, actor: str = ""):
        super().__init__(parent)
        self.db = db
        self.actor = actor
        self.setWindowTitle("Sera Insights")
        self.setMinimumSize(860, 640)
        self._clients = {c["id"]: c for c in db.insights_client_registry()}
        self._build()
        self.reload()

    # ---------------- layout ----------------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = DialogFrame("Sera Insights", "Which clients need attention, and how well that is predicted",
                            self, icon="mdi.lightbulb-on-outline", full=True, scroll=True)
        outer.addWidget(frame)
        frame.closeRequested.connect(self.reject)
        self.frame = frame

        self.banner = Banner("", "i")
        frame.add_widget(self.banner)

        settings = Card("Card")
        self.sel_enabled = Select(items=[t for _k, t in ENABLE_CHOICES])
        self.sel_enabled.currentIndexChanged.connect(self._save_settings)
        settings.add_row(SettingRow("Show the Insights card under autofill cards",
                                    "Lists other clients on the same portal that need attention", self.sel_enabled,
                                    width="wide"))
        self.sel_max = Select(items=[str(n) for n in range(1, 9)])
        self.sel_max.currentIndexChanged.connect(self._save_settings)
        settings.add_row(SettingRow("Clients on the card", "At most this many", self.sel_max))
        frame.add_widget(settings)

        trend = Card("Accuracy by month")
        trend.add_widget(Banner(
            f"Of the returns that ended late or missed while most of the office was on time: the share "
            f"that were in the top {learn.RECALL_K} of their portal's list {learn.MAIN_OFFSET} days "
            f"before the deadline. The baseline lists clients by days to the deadline only.", "i"))
        self.grid_month = _grid(["Month", "Model", "Baseline", "Returns that slipped"])
        trend.add_widget(self.grid_month)
        frame.add_widget(trend)

        forms = Card("Accuracy by form")
        self.grid_form = _grid(["Form", "Model", "Baseline", "Returns that slipped"])
        forms.add_widget(self.grid_form)
        frame.add_widget(forms)

        decisions = Card("Monthly retrain")
        self.grid_hist = _grid(["Month", "Decision", "Why", "Challenger", "Champion", "Baseline", "Version"])
        decisions.add_widget(self.grid_hist)
        frame.add_widget(decisions)

        data = Card("Filing timeline")
        self.grid_data = _grid(["Source", "Events", "Kind"])
        data.add_widget(self.grid_data)
        frame.add_widget(data)

        na = Card("Not applicable")
        na.add_widget(Banner("A client who no longer files a form (closed, moved to another firm, form "
                             "dropped) is taken out of the list and out of training from that period.", "i"))
        self.grid_na = _grid(["Client", "Form", "From", "Set by"])
        na.add_widget(self.grid_na)
        row_w = QWidget()
        row = QHBoxLayout(row_w)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(TOKENS["s_2"])
        self.sel_client = Select(items=[])
        for cid, c in sorted(self._clients.items(), key=lambda kv: (kv[1].get("name") or "").lower()):
            self.sel_client.addItem(c.get("name") or f"Client {cid}", cid)
        self.inp_form = Input()
        self.inp_form.setPlaceholderText("Form, e.g. GSTR-3B")
        self.inp_from = Input()
        self.inp_from.setPlaceholderText("From YYYY-MM (blank: always)")
        btn_add = LabelledAction("Mark", variant="secondary", icon="mdi.plus")
        btn_add.clicked.connect(self._add_na)
        btn_del = LabelledAction("Remove selected", variant="secondary", icon="mdi.delete-outline")
        btn_del.clicked.connect(self._remove_na)
        for w in (FieldLabel("Client"), self.sel_client, self.inp_form, self.inp_from, btn_add, btn_del):
            row.addWidget(w)
        na.add_widget(row_w)
        frame.add_widget(na)

        self.btn_retrain = frame.add_action("Retrain now", variant="secondary", icon="mdi.school-outline")
        self.btn_retrain.clicked.connect(self._retrain)
        btn_refresh = frame.add_action("Refresh lists", variant="secondary", icon="mdi.refresh")
        btn_refresh.clicked.connect(self._refresh)
        frame.add_footer_spacer()
        btn_close = frame.add_action("Close", variant="primary")
        btn_close.clicked.connect(self.accept)

    # ---------------- data ----------------
    def reload(self):
        model = learn.load_champion(self.db)
        cfg = insights_service.settings_of(self.db)
        if model is None:
            n = self.db.count_filing_events()
            text = (f"No model yet. {n} filing event(s) recorded so far; the admin PC trains the first "
                    f"model once two months of periods have closed. Until it beats the baseline, no card shows.")
        else:
            gate = "beats the baseline" if model.beats_baseline else "does not beat the baseline yet"
            shown = {"auto": "the card shows" if model.beats_baseline else "the card stays off",
                     "1": "the card always shows", "0": "the card is switched off"}.get(cfg["enabled"], "")
            text = (f"Model v{model.version}, trained through {model.trained_through} ({model.trained_at[:10]}). "
                    f"It {gate}: {shown}.")
        self.banner.set_text(text)

        keys = [k for k, _t in ENABLE_CHOICES]
        self.sel_enabled.blockSignals(True)
        self.sel_enabled.setCurrentIndex(keys.index(cfg["enabled"]) if cfg["enabled"] in keys else 0)
        self.sel_enabled.blockSignals(False)
        self.sel_max.blockSignals(True)
        self.sel_max.setCurrentIndex(max(0, min(cfg["card_max"], 8) - 1))
        self.sel_max.blockSignals(False)

        bt = (model.scores.get("backtest") if model else None) or {}
        bm = (bt.get("by_month") or {})
        months = sorted(set((bm.get("model") or {})) | set((bm.get("baseline") or {})), reverse=True)
        _fill(self.grid_month, [(m, _pct(((bm.get("model") or {}).get(m) or {}).get("recall")),
                                 _pct(((bm.get("baseline") or {}).get(m) or {}).get("recall")),
                                 ((bm.get("model") or {}).get(m) or {}).get("targets", 0)) for m in months])
        bf = (bt.get("by_form") or {})
        forms = sorted(set((bf.get("model") or {})) | set((bf.get("baseline") or {})))
        _fill(self.grid_form, [(P.display_form(f), _pct(((bf.get("model") or {}).get(f) or {}).get("recall")),
                                _pct(((bf.get("baseline") or {}).get(f) or {}).get("recall")),
                                ((bf.get("model") or {}).get(f) or {}).get("targets", 0)) for f in forms])

        rows = []
        for h in reversed(learn.load_history(self.db)):
            ch, cp = h.get("challenger") or {}, h.get("champion") or {}
            rows.append((h.get("month", ""), h.get("decision", ""), h.get("why", ""), _pct(ch.get("recall")),
                         _pct(cp.get("recall")) if cp else "–", _pct(h.get("baseline")), h.get("version", "")))
        _fill(self.grid_hist, rows)

        from sera_db.insights import EXACT_SOURCES
        with self.db._connect_raw() as conn:
            counts = conn.execute("SELECT at_source, COUNT(*) FROM filing_events GROUP BY at_source").fetchall()
        _fill(self.grid_data, [(src, n, "exact day" if src in EXACT_SOURCES else "no later than")
                               for src, n in sorted(counts, key=lambda r: -r[1])])

        self._marks = self.db.list_not_applicable()
        _fill(self.grid_na, [((self._clients.get(m["client_id"]) or {}).get("name") or f"Client {m['client_id']}",
                              P.display_form(m["form"]), m.get("from_period") or "always", m.get("set_by") or "")
                             for m in self._marks])

        from sera_sync import admin as sync_admin
        try:
            self.btn_retrain.setEnabled(bool(sync_admin.is_admin_pc(self.db.app_dir)))
            self.btn_retrain.setToolTip("Retraining runs on the admin PC")
        except Exception:
            pass

    # ---------------- actions ----------------
    def _save_settings(self, *_):
        key = ENABLE_CHOICES[self.sel_enabled.currentIndex()][0]
        self.db.set_setting("insights_enabled", key)
        self.db.set_setting("insights_card_max", str(self.sel_max.currentIndex() + 1))
        svc = insights_service.get()
        if svc is not None:
            svc.refresh_soon()
        self.reload()

    def _add_na(self):
        cid = self.sel_client.currentData()
        form = P.model_form("", self.inp_form.text())
        frm = self.inp_from.text().strip()
        if cid is None or not form:
            show_message(self, "Not applicable", "Pick a client and type the form (for example GSTR-3B).", "warning")
            return
        if frm and not (len(frm) == 7 and frm[4] == "-" and frm[:4].isdigit() and frm[5:].isdigit()):
            show_message(self, "Not applicable", "Type the first period as YYYY-MM, or leave it blank.", "warning")
            return
        self.db.set_not_applicable(cid, form, frm, True, self.actor)
        self.inp_form.clear()
        self.inp_from.clear()
        self._refresh()

    def _remove_na(self):
        r = self.grid_na.currentRow()
        if r < 0 or r >= len(self._marks):
            return
        m = self._marks[r]
        self.db.set_not_applicable(m["client_id"], m["form"], m.get("from_period") or "", False, self.actor)
        self._refresh()

    def _retrain(self):
        svc = insights_service.get()
        if svc is None:
            show_message(self, "Sera Insights", "The Insights service is not running.", "warning")
            return
        svc.refresh_soon(retrain=True)
        show_message(self, "Sera Insights", "Retraining in the background. Open this window again in a "
                                            "minute to see the result.")

    def _refresh(self):
        svc = insights_service.get()
        if svc is not None:
            svc.refresh_soon()
        self.reload()
