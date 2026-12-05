"""core/insights - Sera Insights, the attention recommender.

Plan: docv2/Blueprint/attention-recommender-blueprint.md. Pieces:

  periods.py   model forms, cadence and deadlines (from the LTT rules; Insights keeps no due dates)
  dataset.py   Part B: one row per client x form x period, features computed AS OF a day
  models.py    Parts C and D: timing (discrete-time hazard) and forgetting (P(slip)) models, numpy only
  rank.py      Part E: one ordered list per portal, each entry with its reasons
  learn.py     Part F: back-test, baseline, monthly retrain with champion / challenger
  service.py   background runner: backfill, retrain (admin PC), scoring into the cache (every PC)
  hook.py      notify_autofill(): the autofill path reads the ready cache, never waits

No AI service, no new dependency, nothing leaves the PC, no secrets read or held.
"""
