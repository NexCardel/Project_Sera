"""Regression tests for six SCK bugs (2026-11-30):

1. Credential Keeper switched off still showed cards (the host also runs for SCC-U).
2. A card that could not be shown left the failure pending for 15 minutes.
3. get_client_by_pan matched a PAN held in another client's column (wrong client saved).
4. A dashboard link set to the site's home page hid every refusal on the login page.
5. The same refusal text after a reload onto another address was ignored.
6. The typed user ID was upper-cased.
"""

import os
import shutil
import tempfile
import types
import unittest

from core.rotation.watcher import SckWatcher, dashboard_wins, page_user_id
from core.scc.scc_rules import Outcome


class _Rules:
    TABLE = {"Invalid password": "wrong_password", "Welcome": "worked"}

    def classify(self, lines, url, portal):
        for line in lines:
            if line in self.TABLE:
                return Outcome(self.TABLE[line], "r", line=line)
        return None


def _obs(url, lines=(), profile=None):
    return types.SimpleNamespace(url=url, lines=list(lines), profile=profile or {}, result={}, portal="Fict")


LOGIN = "https://x.example.test/login"
SVC = {"id": 7, "name": "Fict", "login_page_link": LOGIN}


def _watcher(on_failure, svc=SVC, **kw):
    return SckWatcher(lambda: [svc], resolve_client=lambda s, o: (5, "Client"), on_failure=on_failure,
                      rules=lambda: _Rules(), **kw)


class TestEnabledSwitch(unittest.TestCase):
    def test_off_shows_nothing_and_on_applies_live(self):
        fired, on = [], [False]
        w = _watcher(fired.append, enabled=lambda: on[0])
        self.assertIsNone(w.observe(_obs(LOGIN, ["Invalid password"]), 1))
        self.assertEqual(fired, [])
        on[0] = True
        self.assertEqual(w.observe(_obs(LOGIN, ["Invalid password"]), 1), "wrong_password")
        self.assertEqual(len(fired), 1)


class TestCardNotShown(unittest.TestCase):
    def test_unshown_card_does_not_block_the_next_refusal(self):
        calls = []

        def show(f):
            calls.append(f)
            return len(calls) > 1          # the first card could not be shown

        w = _watcher(show)
        self.assertIsNone(w.observe(_obs(LOGIN, ["Invalid password"]), 1))
        self.assertEqual(w.pending(), [])
        # the same refusal still on screen: not retried on every read
        self.assertIsNone(w.observe(_obs(LOGIN, ["Invalid password"]), 1))
        self.assertEqual(len(calls), 1)
        # a new refusal (the page changed in between) fires again
        w.observe(_obs(LOGIN, ["Enter your password"]), 1)
        self.assertEqual(w.observe(_obs(LOGIN, ["Invalid password"]), 1), "wrong_password")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(w.pending()), 1)

    def test_shown_card_none_return_still_counts_as_shown(self):
        w = _watcher(lambda f: None)
        w.observe(_obs(LOGIN, ["Invalid password"]), 1)
        self.assertEqual(len(w.pending()), 1)


class TestRootDashboard(unittest.TestCase):
    def test_root_dashboard_does_not_cover_the_login_page(self):
        svc = dict(SVC, dashboard_page_link="https://x.example.test/")
        fired = []
        w = _watcher(fired.append, svc=svc)
        self.assertEqual(w.observe(_obs(LOGIN, ["Invalid password"]), 1), "wrong_password")
        self.assertEqual(len(fired), 1)

    def test_specificity(self):
        self.assertFalse(dashboard_wins(LOGIN, "https://x.example.test/", LOGIN))
        self.assertTrue(dashboard_wins("https://x.example.test/home", "https://x.example.test/", LOGIN))
        # a dashboard below a root login link still wins on its own pages
        self.assertTrue(dashboard_wins("https://x.example.test/dash", "https://x.example.test/dash",
                                       "https://x.example.test/"))
        self.assertTrue(dashboard_wins(LOGIN + "/x", LOGIN, ""))


class TestSameLineNewAddress(unittest.TestCase):
    def test_same_refusal_on_a_new_address_is_reported(self):
        outs, t = [], [0.0]
        w = SckWatcher(lambda: [SVC], resolve_client=lambda s, o: (5, "C"), on_failure=lambda f: None,
                       on_outcome=lambda *a: outs.append(a[1]), rules=lambda: _Rules(), monotonic=lambda: t[0])
        w.observe(_obs(LOGIN, ["Invalid password"]), 1)
        w.reset_outcome_throttle(7)
        t[0] = 30.0
        w.observe(_obs(LOGIN, ["Invalid password"]), 1)            # the old line still shown
        self.assertEqual(outs, [])
        w.observe(_obs(LOGIN + "/password", ["Invalid password"]), 1)   # reloaded onto a new step
        self.assertEqual(outs, ["wrong_password"])


class TestUserIdCase(unittest.TestCase):
    def test_user_id_keeps_its_case(self):
        self.assertEqual(page_user_id(_obs(LOGIN, profile={"username": " ramesh.Kumar01 "})), "ramesh.Kumar01")


class TestClientByPan(unittest.TestCase):
    def setUp(self):
        from database import SeraDatabase
        self.tmp = tempfile.mkdtemp()
        self.db = SeraDatabase(os.path.join(self.tmp, "t.db"), "0" * 64,
                               raw_db_path=os.path.join(self.tmp, "raw.db"))
        cols = self.db.get_mcl_columns()
        self.pk = next(c["id"] for c in cols if c.get("is_internal_pk"))
        self.name = next(c["id"] for c in cols if c["label"] == "NAME OF COMPANY")
        self.other = next(c["id"] for c in cols if c["id"] not in (self.pk, self.name)
                          and "pass" not in c["label"].lower())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, **values):
        return self.db.add_client(values={int(k): v for k, v in values.items()}, notes="", service_ids=[], actor="t")

    def test_own_pk_wins_over_another_clients_column(self):
        firm = self.add(**{str(self.pk): "AAAAA1111A", str(self.name): "Firm", str(self.other): "BBBBB2222B"})
        person = self.add(**{str(self.pk): "BBBBB2222B", str(self.name): "Person"})
        self.assertNotEqual(firm, person)
        self.assertEqual(self.db.get_client_by_pan("bbbbb2222b")["id"], person)

    def test_unique_value_in_another_column_still_found(self):
        firm = self.add(**{str(self.pk): "AAAAA1111A", str(self.other): "CCCCC3333C"})
        self.assertEqual(self.db.get_client_by_pan("CCCCC3333C")["id"], firm)

    def test_ambiguous_other_column_names_no_client(self):
        self.add(**{str(self.pk): "AAAAA1111A", str(self.other): "DDDDD4444D"})
        self.add(**{str(self.pk): "EEEEE5555E", str(self.other): "DDDDD4444D"})
        self.assertIsNone(self.db.get_client_by_pan("DDDDD4444D"))


if __name__ == "__main__":
    unittest.main()
