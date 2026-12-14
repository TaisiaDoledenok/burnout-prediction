import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from behavior import Episode, apply_effects, plan_episodes
from generate import Generator, load_config


class BehaviorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config([], [])
        self.b = self.cfg["behavior"]
        self.cfg["scale"].update(n_teachers=10, n_schools=1)
        self.cfg["output"]["export_panel_csv"] = False

    def test_calendar_leads_and_first_positive(self):
        leads = dict(substitutions=[8, 12], workload=[6, 10], evening=[4, 8], weekend=[4, 6],
                     clubs=[3, 6], short_messages=[2, 4], journal_delay=[2, 4], diversity=[1, 3])
        self.assertEqual(self.b["leads"], leads)
        teachers = [dict(user_id=i, hire_week=0, profile="burnout_overload") for i in range(50)]
        answers = [(i, w, level) for i in range(50) for w, level in [(28, 3), (2, 1), (20, 2)]]
        plans = plan_episodes(teachers, answers, set(range(40)), self.b, 42)
        self.assertEqual(len(plans), 50)
        self.assertGreater(len({p.leads["clubs"] for p in plans.values()}), 1)
        for ep in plans.values():
            self.assertEqual(ep.anchor, 20)
            for key, (lo, hi) in leads.items():
                lag = ep.leads[key]
                self.assertTrue(lo <= lag <= hi)
                self.assertEqual(ep.effects(19 - lag, self.b)[key], 0)
                self.assertGreater(ep.effects(20 - lag, self.b)[key], 0)
                self.assertGreater(ep.effects(20, self.b)[key], ep.effects(20 - lag, self.b)[key])

    def test_false_episodes_are_rare_and_recover(self):
        teachers = [dict(user_id=i, hire_week=0, employed=[True]*40, profile="healthy")
                    for i in range(101)]
        answers = [(i, 25, 0) for i in range(101)] + [(100, 25, 2)]
        plans = plan_episodes(teachers, answers, set(range(40)), self.b, 42)
        self.assertEqual(len(plans), 4)
        self.assertNotIn(100, plans)
        for ep in plans.values():
            self.assertTrue(2 <= max(ep.leads.values()) + 1 <= 4)
            self.assertTrue(any(ep.effects(ep.anchor, self.b).values()))
            self.assertFalse(any(ep.effects(ep.anchor + 1, self.b).values()))

    def test_mechanisms_and_isolated_spike(self):
        ep = Episode("survey", 20, {k: v[0] for k, v in self.b["leads"].items()},
                     1.0, autopilot=True, loss=True, anomaly=18, spike=2.5)
        def at(w):
            m = dict(subs=1, events=1, evening=0.15, weekend=1, chars=1, delay=0, routine=0,
                     autopilot=0, optional=1, msgs=1, clubs=1, actions=1)
            apply_effects(m, ep, w, self.b)
            return m
        self.assertEqual([at(w)["actions"] for w in (17, 18, 19)], [1, 2.5, 1])
        self.assertEqual(at(20)["autopilot"], 1)
        for key in ("clubs", "msgs", "chars", "optional"):
            self.assertLess(at(20)[key], at(0)[key])
        for key in ("subs", "events", "evening", "weekend", "delay", "routine"):
            self.assertGreater(at(20)[key], at(0)[key])

    def test_clubs_do_not_change_other_events(self):
        self.cfg["period"].update(start_date="2025-09-01", end_date="2025-10-19")
        self.cfg["events"] = [dict(e, rate=8) if e["name"] == "Кружок" else e
                              for e in self.cfg["events"]]
        self.cfg["absence"]["enabled"] = self.cfg["churn"]["enabled"] = False
        def observations(on):
            self.b["club_withdrawal"]["enabled"] = on
            g = Generator(self.cfg)
            g.build_dictionaries()
            g.build_school_shocks()
            g.build_teachers()
            t = g.teachers[0]
            t["episode"] = Episode("survey", 5, {"clubs": 5}, 1.0)
            schedule, actions = [], []
            g.gen_teacher(t, schedule, actions)
            other = [r for r in schedule if r[2] != g.event_id["Кружок"]]
            return len(schedule) - len(other), other, actions
        on, off = observations(True), observations(False)
        self.assertLess(on[0], off[0])
        self.assertEqual(on[1:], off[1:])

    def test_sql_anchor_and_observations(self):
        self.cfg["groups"]["burnout_share"] = 1.0
        self.cfg["burnout_dynamics"].update(initial_share=0, onset_week_range=[30, 40],
                                             peak_level_range=[3, 3])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "smoke.db"
            Generator(self.cfg).run(path)
            with closing(sqlite3.connect(path)) as db:
                rows = db.execute("""
                    SELECT b.anchor_week, b.start_week, b.lead_weeks,
                           MIN(date(s.calendar_dt, '-6 days', 'weekday 1'))
                    FROM _gen_behavior_truth b JOIN survey_act s USING(user_id)
                    JOIN burnout_type_dic USING(burnout_type)
                    WHERE burnout_level >= 2 GROUP BY b.user_id, b.factor
                """).fetchall()
                self.assertTrue(rows)
                for anchor, start, lead, first in rows:
                    self.assertEqual(first, anchor)
                    self.assertEqual((date.fromisoformat(anchor) - date.fromisoformat(start)).days, lead * 7)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertGreater(db.execute("SELECT SUM(clubs) FROM teacher_behavior_week").fetchone()[0], 0)
                for name in ("teacher_behavior_week", "teacher_burnout_panel"):
                    sql = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
                    self.assertNotIn("_gen_", sql)
