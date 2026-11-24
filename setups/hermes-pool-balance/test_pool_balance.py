import time
import unittest

from pool_balance import rank

H = 3600


def row(label, prio, five=0.0, week=0.0, week_in_h=100.0, five_in_h=2.0, blocked_until=None, usage=True, locked=False):
    now = time.time()
    u = {"five": five, "five_reset": now + five_in_h * H, "week": week,
         "week_reset": now + week_in_h * H, "locked": locked} if usage else None
    return {"id": label, "label": label, "priority": prio, "blocked_until": blocked_until, "usage": u}


def labels(rows):
    return [r["label"] for r in rows]


class RankTest(unittest.TestCase):
    def test_real_snapshot_24_11(self):
        # Medido em 24/11/2026 ~11h45: dev estava na frente da VM, mas e a que reseta por ultimo.
        rows = [row("dev", 0, 5, 31, 109), row("modulos", 1, 8, 84, 12.2), row("academy", 2, 0, 70, 23.2)]
        self.assertEqual(labels(rank(rows, time.time())), ["modulos", "academy", "dev"])

    def test_hysteresis_keeps_head_when_close(self):
        rows = [row("academy", 0, 0, 70, 23.2), row("modulos", 1, 8, 84, 12.2)]
        self.assertEqual(labels(rank(rows, time.time())), ["academy", "modulos"])

    def test_five_hour_near_limit_goes_last(self):
        rows = [row("a", 0, 90, 50, 10), row("b", 1, 10, 10, 150)]
        self.assertEqual(labels(rank(rows, time.time())), ["b", "a"])

    def test_week_exhausted_and_dead_go_last_soonest_first(self):
        now = time.time()
        rows = [row("dead", 0, blocked_until=float("inf"), usage=False),
                row("week", 1, 0, 99, 5), row("cool", 2, blocked_until=now + 1 * H, usage=False),
                row("ok", 3, 0, 20, 100)]
        self.assertEqual(labels(rank(rows, now)), ["ok", "cool", "week", "dead"])

    def test_unknown_usage_keeps_relative_position(self):
        rows = [row("x", 0, usage=False), row("a", 1, 0, 50, 100), row("b", 2, 0, 90, 10)]
        self.assertEqual(labels(rank(rows, time.time())), ["x", "b", "a"])

    def test_expired_cooldown_is_usable_again(self):
        now = time.time()
        rows = [row("a", 0, 0, 10, 160), row("b", 1, 0, 50, 10, blocked_until=now - 60)]
        self.assertEqual(labels(rank(rows, now)), ["b", "a"])


if __name__ == "__main__":
    unittest.main()
