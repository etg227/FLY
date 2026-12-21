"""Offline tests for the selective TUN watchdog. No controller, OS proxy or timed sleeps."""

import threading
import unittest
from unittest.mock import Mock

from backend.selective_watch import SelectiveWatch
from backend.mihomo_api import JapanNodeSelector, MihomoApiError


A, B, C = "[S1] Japan 01", "[S1] JP 02", "[S1] 香港"
ONE, TWO, OPTIONAL = "https://a.test/", "https://b.test/", "https://optional.test/"


class Api:
    def __init__(self):
        self.current = "REJECT"
        self.nodes = ["REJECT", A, C, B, "DIRECT", "JP 残余流量"]
        self.delays = {A: 70, B: 50, C: 5, "DIRECT": 1, "REJECT": 2}
        self.attempts = []
        self.probed = []

    def get_group(self, group):
        if group != "FLY-JP":
            raise AssertionError(group)
        return {"now": self.current, "all": list(self.nodes)}

    def delay(self, node, url, timeout):
        self.probed.append(node)
        value = self.delays.get((node, url), self.delays.get(node))
        if value is None:
            raise MihomoApiError("timeout")
        return value

    def select(self, name, group):
        self.attempts.append(name)
        if group != "FLY-JP" or name not in self.nodes:
            raise MihomoApiError("unknown candidate")
        self.current = name


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.api = Api()
        self.cancel = threading.Event()
        self.wake = threading.Event()
        self.published, self.stopped, self.paused = Mock(), Mock(), Mock()
        self.selector = JapanNodeSelector(
            self.api, lambda _: None, keywords=["jp", "Japan"],
            required_urls=[ONE, TWO], optional_urls=[OPTIONAL], cancel_event=self.cancel,
        )
        self.watch = SelectiveWatch(
            self.selector, self.published, self.stopped, self.wake,
            threading.Lock(), on_pause=self.paused,
        )

    def test_start_ignores_previous_node_and_unrelated_countries(self):
        self.api.current = A
        self.api.delays[(B, OPTIONAL)] = 700
        self.assertEqual(self.watch.start(), (B, 50))
        self.assertEqual(set(self.api.probed), {A, B})
        self.assertEqual(self.api.attempts, [B])

    def test_start_compares_worst_required_target_and_prefers_fewer_optional_failures_on_tie(self):
        self.api.delays[(B, ONE)] = 110
        self.assertEqual(self.watch.start(), (A, 70))
        self.api.delays[(B, ONE)] = 70
        self.api.delays[(A, OPTIONAL)] = None
        self.assertEqual(self.watch.start(), (B, 70))

    def test_start_never_activates_a_failed_node(self):
        self.api.delays.update({(A, ONE): None, (B, TWO): None})
        with self.assertRaises(MihomoApiError):
            self.watch.start()
        self.assertEqual(self.api.attempts, [])
        self.assertEqual(self.api.current, "REJECT")

    def test_switch_requires_absolute_and_relative_improvement(self):
        self.api.current = A
        for old, best, expected in [(100, 81, A), (200, 171, A), (200, 170, B)]:
            with self.subTest(old=old, best=best):
                self.api.delays.update({A: old, B: best})
                self.watch._check(False)
                self.assertEqual(self.api.current, expected)
                self.published.assert_called_with(expected, self.api.delays[expected])
        self.assertEqual(self.api.attempts, [B])

    def test_failed_current_is_replaced_even_by_slower_node(self):
        self.api.current = B
        self.api.delays[(B, ONE)] = None
        self.watch._check(False)
        self.assertEqual(self.api.attempts, [A])

    def test_all_down_pauses_once_then_recovers(self):
        self.api.current = B
        self.api.delays.update({A: None, B: None})
        self.watch._check(False)
        self.watch._check(False)
        self.assertEqual(self.api.attempts, ["REJECT"])
        self.paused.assert_called_once_with()
        self.published.assert_not_called()
        self.api.delays[B] = 150
        self.watch._check(False)
        self.assertEqual(self.api.attempts, ["REJECT", B])
        self.published.assert_called_once_with(B, 150)

    def test_healthy_watchdog_checks_current_and_five_rotating_backups(self):
        names = [f"JP {i}" for i in range(10)]
        self.api.current, self.api.nodes = A, [A, *names]
        self.api.delays.update(dict.fromkeys(names, 100))
        self.watch._check(False)
        self.assertEqual(set(self.api.probed), {A, *names[:5]})
        self.api.probed.clear()
        self.watch._check(False)
        self.assertEqual(set(self.api.probed), {A, *names[5:]})
        self.assertFalse(self.api.attempts)

    def test_failure_checks_later_batches_before_rejecting(self):
        for urgent in (False, True):
            with self.subTest(urgent=urgent):
                self.api.current = A
                self.api.nodes = [A, *(f"JP {i}" for i in range(5)), B, "REJECT"]
                self.api.delays[A] = 12 if urgent else None
                self.watch._cursor = 0
                self.watch._check(urgent)
                self.assertEqual(self.api.current, B)
                self.paused.assert_not_called()

    def test_single_site_dial_errors_do_not_disable_the_only_healthy_route(self):
        self.api.current = A
        self.api.nodes = [A, "REJECT"]
        self.watch._check(True)
        self.assertEqual(self.api.current, A)
        self.paused.assert_not_called()
        self.api.delays[A] = None
        self.watch._check(True)
        self.assertEqual(self.api.current, "REJECT")
        self.api.delays[A] = 40
        self.watch._check(False)
        self.assertEqual(self.api.current, A)

    def test_removed_provider_leaves_direct_traffic_and_watchdog_running(self):
        # After a provider reload the core can reset its group to the first member.
        self.api.current = "REJECT"
        self.api.nodes = ["REJECT", C, "DIRECT"]
        self.watch._check(False)
        self.watch._check(False)
        self.assertEqual(self.api.attempts, ["REJECT"])
        self.assertFalse(self.api.probed)
        self.paused.assert_called_once_with()
        self.stopped.assert_not_called()
        self.api.nodes.append(A)
        self.watch._check(False)
        self.assertEqual(self.api.attempts, ["REJECT", A])
        self.published.assert_called_once_with(A, 70)

    def test_wake_moves_off_node_with_dial_errors(self):
        self.api.current = B
        self.wake.set()
        self.published.side_effect = lambda *_: self.cancel.set()
        self.watch.run()
        self.assertEqual(self.api.attempts, [A])
        self.stopped.assert_not_called()

    def test_periodic_recheck_is_scheduled_and_cancellable(self):
        self.watch.wake = Mock()

        def stop_wait(seconds):
            self.cancel.set()
            return False

        self.watch.wake.wait.side_effect = stop_wait
        self.watch.run()
        self.watch.wake.wait.assert_called_once_with(60)
        self.assertEqual(self.api.attempts, [])

    def test_controller_failure_stops_if_reject_cannot_be_confirmed(self):
        self.api.current = A
        self.api.select = Mock()  # API silently ignores every selection.
        self.wake.set()
        self.watch.run()
        self.stopped.assert_called_once()
        self.published.assert_not_called()
        self.paused.assert_not_called()

    def test_manual_switch_never_uses_direct_or_nonmatching_node(self):
        self.api.current = A
        self.selector.keywords.extend(["direct", "reject"])
        self.assertEqual(self.selector.cycle_next(), (B, 50))
        self.api.delays[A] = None
        with self.assertRaises(MihomoApiError):
            self.selector.cycle_next()
        self.assertEqual(self.api.attempts, [B])

    def test_cancellation_during_probe_cannot_later_switch(self):
        def cancel_on_probe(*_):
            self.cancel.set()
            return 5

        self.api.delay = cancel_on_probe
        with self.assertRaises(MihomoApiError):
            self.watch.start()
        self.assertEqual(self.api.attempts, [])
