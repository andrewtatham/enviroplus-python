import datetime
import unittest

from helper import heating_rules

TODAY = datetime.date(2026, 11, 13)


def fc(high, low, date="2026-11-13"):
    return {"date": date, "high_c": high, "low_c": low}


class PlanForTestCase(unittest.TestCase):
    def test_no_forecast_returns_none(self):
        self.assertIsNone(heating_rules.plan_for(None, TODAY))
        self.assertIsNone(heating_rules.plan_for({}, TODAY))

    def test_stale_forecast_returns_none(self):
        self.assertIsNone(heating_rules.plan_for(fc(5, 0, date="2026-11-12"), TODAY))

    def test_missing_fields_returns_none(self):
        self.assertIsNone(heating_rules.plan_for({"date": "2026-11-13", "high_c": 5.0}, TODAY))

    def test_warm_day_no_heat(self):
        for high in (16.0, 16.1, 25.0):
            plan = heating_rules.plan_for(fc(high, 12), TODAY)
            self.assertFalse(plan["heat"])
            self.assertEqual(plan["preheat_minutes"], 0)

    def test_setpoints_by_high(self):
        cases = [
            (-2.0, 23.0, 25.0),
            (2.9, 23.0, 25.0),
            (3.0, 22.0, 24.0),
            (5.6, 22.0, 24.0),
            (7.9, 22.0, 24.0),
            (8.0, 21.5, 23.0),
            (11.9, 21.5, 23.0),
            (12.0, 20.0, 22.0),
            (15.9, 20.0, 22.0),
        ]
        for high, on, off in cases:
            plan = heating_rules.plan_for(fc(high, 0), TODAY)
            self.assertTrue(plan["heat"], high)
            self.assertEqual((plan["on_below"], plan["off_above"]), (on, off), high)

    def test_hysteresis(self):
        # two degrees, except the 8 to 12 degree band, which is one and a half
        for high in range(-10, 16):
            plan = heating_rules.plan_for(fc(float(high), 0), TODAY)
            self.assertEqual(plan["off_above"] - plan["on_below"], 1.5 if 8 <= high < 12 else 2.0)

    def test_preheat_by_low(self):
        cases = [(-1.9, 45), (-0.1, 45), (0.0, 30), (2.9, 30), (3.0, 15), (7.9, 15), (8.0, 0), (12.0, 0)]
        for low, minutes in cases:
            plan = heating_rules.plan_for(fc(5.0, low), TODAY)
            self.assertEqual(plan["preheat_minutes"], minutes, low)

    def test_todays_logged_forecast(self):
        plan = heating_rules.plan_for(fc(5.6, -1.9), TODAY)
        self.assertEqual((plan["on_below"], plan["off_above"], plan["preheat_minutes"]), (22.0, 24.0, 45))

    def test_without_today_skips_staleness_check(self):
        self.assertTrue(heating_rules.plan_for(fc(5, 0, date="2020-01-01"))["heat"])


class AfternoonTestCase(unittest.TestCase):
    def test_morning_unchanged(self):
        self.assertEqual(heating_rules.afternoon_targets(21.5, 23.0, 11), (21.5, 23.0))

    def test_afternoon_raised(self):
        cases = [((21.5, 23.0), (22.5, 23.5)),   # cool
                 ((20.0, 22.0), (22.5, 23.5)),   # mild
                 ((22.0, 24.0), (22.5, 24.0)),   # cold
                 ((23.0, 25.0), (23.0, 25.0))]   # very cold
        for before, after in cases:
            self.assertEqual(heating_rules.afternoon_targets(before[0], before[1], 12), after)
            self.assertEqual(heating_rules.afternoon_targets(before[0], before[1], 23), after)

    def test_table_describes_it(self):
        t = heating_rules.tables()
        self.assertEqual(t["afternoon"]["on_below"], 22.5)
        self.assertEqual([r["afternoon"] for r in t["by_high"]],
                         [(23.0, 25.0), (22.5, 24.0), (22.5, 23.5), (22.5, 23.5), None])


class TablesTestCase(unittest.TestCase):
    def marked(self, rows):
        return [r["name"] for r in rows if r["today"]]

    def test_names_and_bounds(self):
        t = heating_rules.tables()
        self.assertEqual([(r["name"], r["from"], r["to"]) for r in t["by_high"]],
                         [("Very cold", None, 3.0), ("Cold", 3.0, 8.0), ("Cool", 8.0, 12.0),
                          ("Mild", 12.0, 16.0), ("Warm", 16.0, None)])
        self.assertEqual([(r["name"], r["minutes"]) for r in t["by_low"]],
                         [("Freezing", 45), ("Frosty", 30), ("Chilly", 15), ("Mild", 0)])
        self.assertIsNone(t["forecast"])
        self.assertEqual(self.marked(t["by_high"] + t["by_low"]), [])

    def test_table_agrees_with_the_plan(self):
        for tenths in range(-100, 250):
            temperature = tenths / 10.0
            plan = heating_rules.plan_for(fc(temperature, temperature), TODAY)
            t = heating_rules.tables(fc(temperature, temperature), TODAY)
            row, = [r for r in t["by_high"] if r["today"]]
            self.assertEqual((row["on_below"], row["off_above"]),
                             (plan["on_below"], plan["off_above"]), temperature)
            early = [r["minutes"] for r in t["by_low"] if r["today"]]
            self.assertEqual(early, [plan["preheat_minutes"]] if plan["heat"] else [], temperature)

    def test_stale_forecast_marks_nothing(self):
        t = heating_rules.tables(fc(5, 0, date="2026-11-11"), TODAY)
        self.assertIsNone(t["forecast"])
        self.assertEqual(self.marked(t["by_high"]), [])

    def test_yesterdays_forecast_is_marked_and_labelled(self):
        t = heating_rules.tables(fc(5, 0, date="2026-11-12"), TODAY)
        self.assertEqual(t["forecast"]["day"], "yesterday")
        self.assertEqual(self.marked(t["by_high"]), ["Cold"])
        self.assertEqual(heating_rules.tables(fc(5, 0), TODAY)["forecast"]["day"], "today")

    def test_choose_forecast(self):
        self.assertEqual(heating_rules.choose_forecast(fc(5, 0), TODAY)[1], "today")
        self.assertEqual(heating_rules.choose_forecast(fc(5, 0, "2026-11-12"), TODAY)[1], "yesterday")
        self.assertEqual(heating_rules.choose_forecast(fc(5, 0, "2026-11-11"), TODAY), (None, None))
        self.assertEqual(heating_rules.choose_forecast(None, TODAY), (None, None))


if __name__ == "__main__":
    unittest.main()
