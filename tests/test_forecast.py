import datetime as dt
import unittest

from plan_forecast import forecast


def plan(pid, due="2026-12-15", jobs=(), priority="P2", deps=(), status="active"):
    return {"id": pid, "title": pid, "due": due, "priority": priority, "status": status,
            "depends_on": list(deps), "tasks": [
                {"est_minutes": size, "scheduled_date": day, "done": done} for size, day, done in jobs
            ]}


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.today = dt.date(2026, 12, 14)
        self.job = (360, "", False)

    def test_capacity_deadlines_and_worst_not_average(self):
        p = [plan("early", "2026-12-20", [self.job], "P1"),
             plan("late", "2026-12-14", [self.job]),
             plan("unknown", "", [self.job])]
        rates, total = forecast(p, {}, [], self.today)
        self.assertEqual(rates["early"]["delta_days"], -6)
        self.assertEqual(rates["late"]["delta_days"], 1)
        self.assertEqual(rates["unknown"]["status"], "no_due")
        self.assertEqual((total["delta_days"], total["covered"], total["total"]), (1, 2, 3))

    def test_dependencies_shared_capacity_explicit_future_day(self):
        p = [plan("first", jobs=[(360, "2026-12-16", False), (360, "", True)]),
             plan("second", jobs=[self.job], priority="P1", deps=["first"]),
             plan("free", jobs=[self.job])]
        rates, _ = forecast(p, {}, [], self.today)
        self.assertEqual(rates["first"]["finish"], "2026-12-16")
        self.assertEqual(rates["first"]["remaining_minutes"], 360)
        self.assertEqual(rates["second"]["finish"], "2026-12-17")
        self.assertEqual(rates["free"]["finish"], "2026-12-14")

    def test_weekend_and_deskflow(self):
        friday = dt.date(2026, 12, 18)
        p = [plan("task", "2026-12-21", [self.job])]
        external = {"all_tasks": [
            {"due_date": friday.isoformat(), "duration_minutes": 30},
            {"due_date": "2026-12-21", "duration_minutes": 480, "linked_plan_id": "task"},
            {"due_date": "2026-12-21", "duration_minutes": 480, "is_held": True},
        ]}
        rates, _ = forecast(p, external, [], friday)
        self.assertEqual(rates["task"]["finish"], "2026-12-21")
        self.assertEqual(rates["task"]["delta_days"], 0)
        p[0]["tasks"][0]["scheduled_date"] = "2026-12-19"
        self.assertEqual(forecast(p, {}, [], friday)[0]["task"]["finish"], "2026-12-19")

    def test_no_invented_forecast_for_paused_unknown_or_cycle(self):
        p = [plan("missing", jobs=[self.job], deps=["nonexistent"]),
             plan("pause", jobs=[self.job], status="paused"),
             plan("cycle1", jobs=[self.job], deps=["cycle2"]),
             plan("cycle2", jobs=[self.job], deps=["cycle1"]),
             plan("invalid", "2026-02-31", [self.job]),
             plan("completed", jobs=[self.job], status="done")]
        rates, total = forecast(p, {}, [], self.today)
        for k in ("missing", "cycle1", "cycle2"):
            self.assertEqual(rates[k]["status"], "dependency")
        self.assertEqual(rates["invalid"]["status"], "no_due")
        self.assertEqual(rates["pause"]["status"], "paused")
        self.assertEqual(rates["completed"]["status"], "done")
        self.assertEqual((total["status"], total["covered"], total["total"]), ("pending", 0, 5))

    def test_p0_outranks_p1(self):
        p = [plan("p1_task", "2026-12-15", [self.job], "P1"),
             plan("p0_sprint", "2026-12-16", [self.job], "P0")]
        rates, _ = forecast(p, {}, [], self.today)
        self.assertEqual(rates["p0_sprint"]["finish"], "2026-12-14")
        self.assertEqual(rates["p1_task"]["finish"], "2026-12-15")


if __name__ == "__main__":
    unittest.main()
