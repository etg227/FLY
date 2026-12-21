"""Compile a per-session allowlist. Process profiles never contribute web rules."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PureWindowsPath
import re

from .config import needs_tun

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _domain(name):
    name = str(name).lower().rstrip(".")
    labels = name.split(".")
    if (len(labels) < 2 or len(name) > 253 or not all(_LABEL.fullmatch(s) for s in labels)
            or labels[-1].isdigit() or labels[-1] in ("localhost", "local", "lan")
            or name == "home.arpa" or name.endswith(".home.arpa")):
        raise ValueError("请使用有效的公网域名。")
    return name


def _process(name):
    name = str(name)
    if (not name.lower().endswith(".exe") or len(name) > 255
            or re.search(r'[\\/,"()#<>:|?*\x00-\x1f\x7f\x85\u2028\u2029]', name)):
        raise ValueError("请检查应用的 EXE 文件名。")
    return name


def _targets(profile):
    if profile.get("full_browser"):
        return []
    if needs_tun(profile):
        return [_process(name) for name in profile.get("processes") or ()]
    return [_domain(host) for host in profile.get("domains") or ()]


def available(profile):
    """Exclude incompatible custom rules before selecting defaults."""
    try:
        return bool(_targets(profile))
    except ValueError:
        return False


@dataclass(frozen=True)
class SelectivePlan:
    ids: tuple[str, ...]
    domains: tuple[str, ...]
    processes: tuple[str, ...]

    @property
    def spotify(self):
        return any(name.lower() == "spotify.exe" for name in self.processes)

    @classmethod
    def compile(cls, profiles, settings):
        ids, domains, processes = [], {}, {}
        for profile in profiles:
            targets = _targets(profile)
            if not targets:
                raise ValueError(f"「{profile['name']}」没有可用的进程或网站规则。")
            ids.append(profile["id"])
            if needs_tun(profile):
                # The old EXE picker may also contain a helper for a game.
                # Spotify is always limited to Spotify.exe, not a browser or launcher.
                extra = settings.get("game_exes", {}).get(profile["id"])
                if extra and profile["id"] != "spotify":
                    targets.append(_process(PureWindowsPath(extra).name))
                for name in targets:
                    processes.setdefault(name.casefold(), name)
            else:
                for host in targets:
                    domains[host] = None
        if not domains and not processes:
            raise ValueError("请勾选应用或网站。")
        return cls(tuple(ids), tuple(domains), tuple(processes.values()))

    def rules(self, browsers):
        if self.spotify:
            # Preserve the desktop client's TCP fallback for nodes without QUIC.
            yield "AND,((NETWORK,udp),(DST-PORT,443),(PROCESS-NAME,Spotify.exe)),REJECT"
        for process in self.processes:
            yield f"PROCESS-NAME,{process},FLY-JP"
        for host in self.domains:
            for name in browsers:
                yield f"AND,((PROCESS-NAME,{name}),(DOMAIN-SUFFIX,{host})),FLY-JP"
        yield "MATCH,DIRECT"
