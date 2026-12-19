"""Deterministic ActionHub forecast. Does not change schedules or project files."""
import datetime as dt
from collections import defaultdict

DAILY_MINUTES = 360
MAX_DAYS = 1095
RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}


def date_or_none(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        day = dt.date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except ValueError:
        return None


def minutes(value, fallback):
    try:
        return int(value) if 0 < int(value) <= 1440 else fallback
    except (ValueError, TypeError, OverflowError):
        return fallback


def forecast(plans, deskflow, custom_tasks, today):
    by_id = {p["id"]: p for p in plans}
    active = [p for p in plans if p.get("status") not in {"archived", "closed", "done"} and p.get("progress") != 100]
    active_ids = {p["id"] for p in active}
    used = defaultdict(int)
    for item in deskflow.get("all_tasks", []):
        day = date_or_none(item.get("due_date"))
        if (day and day >= today and not item.get("is_completed") and not item.get("is_held")
                and item.get("linked_plan_id") not in active_ids):
            used[day] += minutes(item.get("duration_minutes"), 60)
    for item in custom_tasks:
        day = date_or_none(item.get("due_date"))
        if day and day >= today and not item.get("done"):
            used[day] += minutes(item.get("duration_minutes"), 45)

    # A future @date is the earliest the step can start, not an assertion it will finish then.
    weekend_days = {day for p in active for t in p.get("tasks", [])
                    if not t.get("done") and (day := date_or_none(t.get("scheduled_date"))) and day >= today}
    limit = today + dt.timedelta(days=MAX_DAYS)
    one = dt.timedelta(days=1)
    results = {}

    def make_result(state, due=None, finish=None, remaining=0):
        return {"status": state, "due": due.isoformat() if due else "",
                "finish": finish.isoformat() if finish else "",
                "delta_days": (finish - due).days if finish and due else None,
                "remaining_minutes": remaining}

    def evaluate(pid, pending):
        if pid in results:
            return results[pid]
        p = by_id.get(pid)
        if p is None or pid in pending:
            return make_result("dependency")
        due = date_or_none(p.get("due"))
        if p.get("status") == "done" or p.get("progress") == 100:
            return make_result("done", due)
        if p.get("status") in {"archived", "closed"}:
            return make_result("inactive", due)
        tasks = [t for t in p.get("tasks", []) if not t.get("done")]
        remaining = sum(minutes(t.get("est_minutes"), 60) for t in tasks)

        def result(status, finish=None):
            results[pid] = make_result(status, due, finish, remaining)
            return results[pid]

        if p.get("status") in {"paused", "blocked"}:
            return result(p["status"])
        if not remaining:
            return result("no_steps")
        earliest = today
        for dep in p.get("depends_on") or []:
            prior = evaluate(dep, pending | {pid})
            if prior["status"] == "done":
                continue
            finish = date_or_none(prior["finish"])
            if not finish:
                return result("dependency")
            earliest = max(earliest, finish)

        # Allocate a project against shared daily capacity; roll back incomplete projections.
        allocations = defaultdict(int)
        day = earliest
        for item in tasks:
            planned = date_or_none(item.get("scheduled_date"))
            if planned:
                day = max(day, planned)
            left = minutes(item.get("est_minutes"), 60)
            while left:
                if day > limit:
                    return result("beyond_horizon")
                if day.weekday() < 5 or day in weekend_days:
                    slot = min(left, max(0, DAILY_MINUTES - used.get(day, 0) - allocations.get(day, 0)))
                    allocations[day] += slot
                    left -= slot
                if left:
                    day += one
        for booked_day, amount in allocations.items():
            used[booked_day] += amount
        return result("estimated" if due else "no_due", day)

    for p in sorted(active, key=lambda p: (RANK.get(p.get("priority"), 9),
                                            date_or_none(p.get("due")) or dt.date.max, p["id"])):
        evaluate(p["id"], frozenset())
    for p in plans:
        if p["id"] not in results:
            results[p["id"]] = evaluate(p["id"], frozenset())

    measured = [p for p in active if results[p["id"]]["delta_days"] is not None]
    worst = max(measured, key=lambda p: results[p["id"]]["delta_days"]) if measured else None
    status = "estimated" if worst else ("pending" if active else "no_active")
    return results, {
        "status": status,
        "delta_days": results[worst["id"]]["delta_days"] if worst else None,
        "worst_project": worst["title"] if worst else "",
        "covered": len(measured),
        "total": len(active),
        "day_minutes": DAILY_MINUTES,
    }
