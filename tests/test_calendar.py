import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from generate import Generator, load_config


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config([], [])
        self.cfg["scale"].update(n_teachers=8, n_schools=1)
        self.cfg["output"]["export_panel_csv"] = False

    def test_calendar_boundaries_and_seasonality(self):
        g = Generator(self.cfg)
        self.assertEqual((g.start, g.end), (date(2023, 1, 1), date(2026, 5, 24)))
        self.assertEqual((g.n_days, g.n_weeks), (1240, 178))
        self.assertEqual(g.monday(0), date(2022, 12, 26))
        self.assertEqual(g.monday(177), date(2026, 5, 18))
        self.assertEqual(g.weeks[0], [g.start])
        self.assertEqual(g.week_idx(date(2023, 1, 2)), 1)
        self.assertIn(date(2026, 5, 4), g.survey_days[g.week_idx(date(2026, 5, 4))])
        for day in [date(2023, 2, 24), date(2024, 4, 30), date(2025, 5, 8), date(2026, 3, 30)]:
            self.assertIn(day, g.holidays)
        for year in (2023, 2024, 2025):
            july = g.day_idx(date(year, 7, 10))
            august = g.day_idx(date(year, 8, 24))
            self.assertLess(g.s_act[july], g.s_act[august])
            self.assertGreater(g.s_jour[g.day_idx(date(year, 12, 15))], 1)
        self.assertAlmostEqual(g.w_stress[-1], 0.4)
        self.assertEqual(g.weeks[g.week_idx(date(2024, 2, 29))][3], date(2024, 2, 29))

    def test_midweek_template_change(self):
        teacher = {"templates": [
            (date(2023, 1, 1), date(2023, 9, 1), [(0, 0, 1), (4, 0, 1)]),
            (date(2023, 9, 1), date(2024, 1, 1), [(0, 1, 2), (4, 1, 2)]),
        ]}
        self.assertEqual(list(Generator._lessons(teacher, date(2023, 8, 28))), [
            (date(2023, 8, 28), 0, 1), (date(2023, 9, 1), 1, 2),
        ])

    def test_closed_days_and_sql_week_alignment(self):
        self.cfg["groups"]["burnout_share"] = 1.0
        self.cfg["burnout_dynamics"]["initial_share"] = 0.0
        self.cfg["seasonality"]["school_shocks"]["weekly_prob"] = 1.0
        g = Generator(self.cfg)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "year.db"
            g.run(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                for table, field in [
                    ("user_act_schedule", "dttm_from"), ("survey_act", "calendar_dt"),
                    ("user_activity_log", "activity_dttm"), ("teacher_staffing", "started_on"),
                    ("user_absence", "date_from"), ("user_absence", "date_to"),
                ]:
                    days = {date.fromisoformat(r[0]) for r in db.execute(
                        f"SELECT DISTINCT date({field}) FROM {table}"
                    )}
                    self.assertTrue(days.issubset(g.days), table)
                    if table in ("user_act_schedule", "survey_act"):
                        self.assertTrue(days)
                        self.assertTrue(days.isdisjoint(g.holidays))
                self.assertEqual(db.execute("""
                    SELECT COUNT(*) FROM teacher_burnout_panel p
                    LEFT JOIN _gen_teacher_week_truth t USING (user_id, week_dt)
                    WHERE t.user_id IS NULL OR t.employed != 1
                """).fetchone()[0], 0)
        for t in g.teachers:
            self.assertTrue(g.survey_days[t["onset"]])
        for w, days in enumerate(g.survey_days):
            if not days:
                self.assertFalse(g.shock[1]["active"][w])
        g.cfg["survey"].update(mode="weekly", weekly_prob=1.0)
        weekly = g.gen_surveys()
        self.assertTrue(weekly)
        for _, day, _ in weekly:
            day = date.fromisoformat(day)
            self.assertTrue(g.start <= day <= g.end and day.weekday() < 5)
            self.assertNotIn(day, g.holidays)

    def test_reversed_dates(self):
        self.cfg["period"]["end_date"] = "2022-12-31"
        with self.assertRaisesRegex(ValueError, "end_date"):
            Generator(self.cfg)
