"""Manage the Japan outbound group without disturbing unmatched direct traffic."""

from __future__ import annotations

import time

from .mihomo_api import MihomoApiError


_GROUP = "FLY-JP"
_INTERVAL_S = 60
_BACKUPS_PER_CHECK = 5


def _choose(results, current=None):
    """Compare worst required-target latency; optional probes only break ties."""
    best, delay, _ = min(results, key=lambda row: (row[1], row[2], row[0]))
    old = next((ms for name, ms, _ in results if name == current), None)
    # Keep a healthy connection unless switching wins both 20 ms and 15%.
    if old is not None and (old - delay < 20 or (old - delay) * 100 < old * 15):
        return current, old
    return best, delay


class SelectiveWatch:
    """Runs on the session's watchdog thread. Shares its switch lock and stop event."""

    def __init__(self, selector, publish, stop, wake, selection, on_pause=None):
        self.selector = selector
        self.cancel = selector.cancel_event
        self.log = selector.log
        self.publish = publish
        self.stop = stop
        self.wake = wake
        self.selection = selection
        self.on_pause = on_pause
        self.paused = False
        self._cursor = 0

    def start(self):
        """Never inherit the last session's node or expose traffic before a probe."""
        nodes = self.selector.wait_for_candidates(_GROUP, 20)
        results = self.selector.probe_candidates(nodes, required_delay_only=True)
        if not results:
            raise MihomoApiError("日本节点均未通过测速，白名单加速未启动。")
        name, delay = _choose(results)
        self.selector.commit_selection(name, _GROUP)
        self.log(f"[JP SELECT] {name} ({delay} ms)")
        return name, delay

    def _pause(self):
        # REJECT is the first static member. Wait for recovery without a DIRECT fallback.
        self.selector.commit_selection("REJECT", _GROUP)
        self.paused = True
        self.log("[WATCH] 暂无可用日本节点，已拒绝命中白名单的新连接，其他流量照常直连。")
        if self.on_pause:
            self.on_pause()

    def _probe(self, current, urgent):
        """Rotate through alternatives. Expand the search only on failure."""
        candidates = self.selector.candidates(_GROUP)
        active = [current] if current in candidates else []
        backups = [name for name in candidates if name != current]
        if backups:
            start = self._cursor % len(backups)
            backups = backups[start:] + backups[:start]
            self._cursor = start + _BACKUPS_PER_CHECK

        deadline = time.monotonic() + self.selector.total_timeout_s
        # If a single site caused a burst of dial errors, prefer another
        # healthy route but do not reject an otherwise responsive sole node.
        active_result = []
        while (active or backups) and time.monotonic() < deadline:
            batch = active + backups[:_BACKUPS_PER_CHECK]
            active, backups = [], backups[_BACKUPS_PER_CHECK:]
            results = self.selector.probe_candidates(
                batch, report=False, required_delay_only=True, deadline=deadline)
            if urgent:
                active_result.extend(row for row in results if row[0] == current)
                results = [row for row in results if row[0] != current]
            if results:
                return results
        return active_result

    def _check(self, urgent):
        current = self.selector.api.get_group(_GROUP).get("now")
        results = self._probe(current, urgent)
        if self.cancel.is_set():
            return

        if not results:
            if current != "REJECT" or not self.paused:
                self._pause()
            return

        name, delay = _choose(results, current)
        if name != current:
            self.selector.commit_selection(name, _GROUP)
            self.log(f"[WATCH] 已切换到 {name} ({delay} ms)")
        self.paused = False
        if not self.cancel.is_set():
            self.publish(name, delay)

    def run(self):
        while not self.cancel.is_set():
            urgent = self.wake.wait(_INTERVAL_S)
            self.wake.clear()
            with self.selection:
                if self.cancel.is_set():
                    return
                try:
                    self._check(urgent)
                except Exception as exc:
                    if self.cancel.is_set():
                        return
                    self.log(f"[WATCH] 节点检查失败：{exc}")
                    try:
                        self._pause()
                    except Exception as err:
                        if not self.cancel.is_set():
                            self.stop(f"无法确认白名单流量已暂停：{err}")
                        return
