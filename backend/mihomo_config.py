from pathlib import Path
import hashlib, re
from .config import (Paths, _clean_rule_values, copy_local_provider, load_app_settings,
                     load_node_source, load_profile_rules, needs_tun, profile_has_effect)
from .selective import SelectivePlan
from .subscription import provider_cache_name, select_usable_subscriptions

def q(v): return "'" + str(v).replace("'", "''") + "'"

FAKE_IP_FILTER = [
    "*.lan", "*.local", "+.home.arpa", "+.msftconnecttest.com", "+.msftncsi.com",
    "time.windows.com", "+.pool.ntp.org", "+.ntp.org",
    "+.qq.com", "+.steamserver.net",
]
DNS_NAMESERVERS = ["https://doh.pub/dns-query", "https://dns.alidns.com/dns-query"]
DNS_BOOTSTRAP = ["223.5.5.5", "119.29.29.29"]

# Full-browser mode is implemented through TUN process matching, not IN-PORT.
# This makes "full browser" mean browsers rather than every application that
# happens to honour the Windows system proxy.
BROWSER_PROCESSES = [
    "msedge.exe", "chrome.exe", "firefox.exe", "brave.exe",
    "opera.exe", "opera_gx.exe", "vivaldi.exe", "arc.exe", "chromium.exe",
    "librewolf.exe", "waterfox.exe", "floorp.exe",
]

PRIVATE_DIRECT_RULES = [
    "IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
    "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
    "IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
    "IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
    "IP-CIDR,169.254.0.0/16,DIRECT,no-resolve",
    "IP-CIDR6,::1/128,DIRECT,no-resolve",
    "IP-CIDR6,fc00::/7,DIRECT,no-resolve",
    "IP-CIDR6,fe80::/10,DIRECT,no-resolve",
    "DOMAIN-SUFFIX,local,DIRECT",
    "DOMAIN-SUFFIX,home.arpa,DIRECT",
]

def _dedup(items):
    out, seen = [], set()
    for x in items:
        s = str(x).strip()
        if s and s.casefold() not in seen:
            seen.add(s.casefold()); out.append(s)
    return out

def _safe_processes(values, log):
    ok, bad = _clean_rule_values("processes", values)
    for value in bad:
        log(f"[RULE] 进程名 {value!r} 含不安全字符，已忽略。")
    return ok

def build_runtime_config(paths: Paths, profile_ids, log=None, with_digest=False, cancel_event=None,
                         *, selective: SelectivePlan | None = None):
    """Build one Mihomo instance for any number of routing profiles.

    Selective TUN uses only app identities and browser domains. Both modes:
    - unmatched traffic ends at MATCH,DIRECT;
    - local/private networks are always DIRECT;
    - full-browser profiles use TUN process matching rather than IN-PORT.
    """
    log = log or (lambda m: None)
    if isinstance(profile_ids, str):
        profile_ids = [profile_ids]
    profiles = load_profile_rules(paths, profile_ids)
    if not profiles:
        raise RuntimeError("没有可用的分流配置。")
    for pid, profile in zip(profile_ids, profiles):
        for bad in profile.get("invalid_values", []):
            log(f"[RULE] 配置 {pid} 中的 {bad} 不符合分流规则语法，已忽略。")
        if not profile_has_effect(profile):
            raise RuntimeError(f"配置「{profile.get('name', pid)}」没有任何有效分流规则，已拒绝启动。")

    settings = load_app_settings(paths)
    source = load_node_source(paths)
    home = paths.runtime / "mihomo"
    home.mkdir(parents=True, exist_ok=True)

    if selective is not None:
        if SelectivePlan.compile(profiles, settings) != selective:
            raise RuntimeError("分流规则或端口已变化，请刷新配置后重试。")
        lines = _selective_options(settings, selective)
        direct = ["DST-PORT,53,DIRECT", "DST-PORT,853,DIRECT", *PRIVATE_DIRECT_RULES,
                  "IP-CIDR,100.64.0.0/10,DIRECT,no-resolve"]
        rules = [f"  - {rule}" for rule in (*direct, *selective.rules(BROWSER_PROCESSES))] + [""]
    else:
        lines, rules = _compatibility_options(settings, profile_ids, profiles, log)

    provider_options = [
        "    health-check:",
        "      enable: true",
        "      url: https://www.gstatic.com/generate_204",
        "      interval: 300",
        "      timeout: 5000",
        "      lazy: true",
    ]
    if selective is not None:
        # A proxy provider can include a DIRECT pseudo-node named "Japan".
        provider_options = ["    exclude-type: 'direct|reject|pass'"] + provider_options
    mode = str(source.get("mode","file")).strip().lower()
    lines += ["proxy-providers:"]
    provider_names = []
    sensitive_urls = []
    if mode == "subscription":
        provider_dir = home / "provider"
        provider_dir.mkdir(parents=True, exist_ok=True)
        usable = select_usable_subscriptions(source.get("subscription_urls", []), provider_dir, log,
                                             cancel_event=cancel_event)
        if not usable:
            raise RuntimeError("所有订阅都无法访问且没有本地缓存，请检查网络或订阅链接。")
        for i, u in enumerate(usable, 1):
            name = f"USER{i}"
            prefix = f"[S{i}] "
            provider_names.append(name)
            sensitive_urls.append(u)
            lines += [
                f"  {name}:",
                "    type: http",
                f"    url: {q(u)}",
                f"    path: ./provider/{provider_cache_name(u)}",
                "    interval: 3600",
                "    override:",
                f"      additional-prefix: {q(prefix)}",
            ] + provider_options
    else:
        copy_local_provider(paths, home)
        provider_names = ["USER"]
        lines += ["  USER:", "    type: file", "    path: ./provider/nodes.yaml"] + provider_options

    lines += [
        "",
        "proxy-groups:",
        "  - name: FLY-JP",
        "    type: select",
        "    proxies:",
        "      - REJECT",
        "    use:",
    ]
    lines += [f"      - {n}" for n in provider_names]
    lines += ["", "rules:"]
    lines.extend(rules)

    cfg = home / "config.yaml"
    config_text = "\n".join(lines)
    config_bytes = config_text.encode("utf-8")
    config_digest = hashlib.sha256(config_bytes).hexdigest()
    # Write exact bytes instead of text mode so Windows cannot translate LF
    # to CRLF between the in-memory digest and the locked launch file.
    cfg.write_bytes(config_bytes)
    if with_digest:
        return home, cfg, sensitive_urls, config_digest
    return home, cfg, sensitive_urls

def _common_options(settings):
    return [
        "allow-lan: false",
        "bind-address: 127.0.0.1",
        "mode: rule",
        "log-level: warning",
        "ipv6: true",
        "unified-delay: true",
        "tcp-concurrent: true",
        "keep-alive-interval: 30",
        f"external-controller: 127.0.0.1:{settings['controller_port']}",
        f"secret: {q(settings['api_secret'])}",
        "find-process-mode: always",
        "",
        "profile:",
        "  store-selected: false",
    ]


def _selective_options(settings, plan):
    # On Windows, dns-hijack alone does not prevent auto-route from setting
    # DNS servers on the virtual adapter. The pinned core supports dns-mode.
    lines = [
        *_common_options(settings),
        "  store-fake-ip: false",
        "dns:",
        "  enable: false",
        "tun:",
        "  enable: true",
        "  stack: system",
        "  auto-route: true",
        "  auto-detect-interface: true",
        "  strict-route: false",
        "  dns-mode: disabled",
        "  dns-hijack: []",
        "",
    ]
    if plan.domains:
        # Read the destination hostname only when website profiles are active.
        # Preserve the original IP even on unmatched, direct connections.
        lines += [
            "sniffer:",
            "  enable: true",
            "  parse-pure-ip: true",
            "  override-destination: false",
            "  sniff:",
            "    TLS: {ports: [443, 8443], override-destination: false}",
            "    HTTP: {ports: [80, 8080], override-destination: false}",
            "    QUIC: {ports: [443, 8443], override-destination: false}",
            "",
        ]
    return lines


def _compatibility_options(settings, profile_ids, profiles, log):
    mixed = int(settings["mixed_port"])

    configured_processes = []
    for pid, profile in zip(profile_ids, profiles):
        exe = str(settings.get("game_exes", {}).get(pid, "")).strip()
        if exe:
            configured_processes.append(Path(exe).name)
        configured_processes.extend(profile.get("processes", []))
    processes = _dedup(_safe_processes(configured_processes, log))
    domains = _dedup(str(d).lower().lstrip("*.") for p in profiles for d in p.get("domains", []))
    keywords = _dedup(str(k).lower() for p in profiles for k in p.get("keywords", []))
    cidrs = _dedup(c for p in profiles for c in p.get("ip_cidrs", []))
    ports = _dedup(p for profile in profiles for p in profile.get("ports", []))
    full_browser = any(bool(p.get("full_browser")) for p in profiles)

    # full_browser must be process-aware; system-proxy IN-PORT cannot identify
    # which application sent the request and previously proxied unrelated apps.
    tun_mode = bool(processes) or any(needs_tun(p) for p in profiles)

    lines = [
        f"mixed-port: {mixed}",
        *_common_options(settings),
        "  store-fake-ip: true",
        "",
        "dns:",
        "  enable: true",
        "  ipv6: true",
        "  use-system-hosts: true",
        "  enhanced-mode: fake-ip",
        "  fake-ip-range: 198.18.0.1/16",
        "  fake-ip-range6: fdfe:dcba:9876::1/64",
        "  fake-ip-filter:",
    ]
    lines += [f"    - {q(x)}" for x in FAKE_IP_FILTER]
    lines += ["  default-nameserver:"]
    lines += [f"    - {x}" for x in DNS_BOOTSTRAP]
    lines += ["  nameserver:"]
    lines += [f"    - {x}" for x in DNS_NAMESERVERS]
    lines += ["  direct-nameserver:", "    - system", "  direct-nameserver-follow-policy: false"]
    lines += ["  proxy-server-nameserver:"]
    lines += [f"    - {x}" for x in DNS_BOOTSTRAP]
    lines += [""]

    if tun_mode:
        lines += [
            "tun:",
            "  enable: true",
            "  stack: system",
            "  auto-route: true",
            "  auto-detect-interface: true",
            "  strict-route: false",
            "  dns-hijack:",
            "    - any:53",
            "    - tcp://any:53",
            "",
            "sniffer:",
            "  enable: true",
            "  sniff:",
            "    TLS:",
            "      ports: [443]",
            "    HTTP:",
            "      ports: [80]",
            "",
        ]
    else:
        lines += ["tun:", "  enable: false", ""]

    rules_start = len(lines)
    for rule in PRIVATE_DIRECT_RULES:
        lines.append(f"  - {rule}")

    if tun_mode:
        for d in domains:
            lines.append(f"  - AND,((NETWORK,udp),(DST-PORT,443),(DOMAIN-SUFFIX,{d})),REJECT")
        for k in keywords:
            lines.append(f"  - AND,((NETWORK,udp),(DST-PORT,443),(DOMAIN-KEYWORD,{k})),REJECT")
        # Cached IPs can lack a host at routing time. Keep Spotify's QUIC
        # on the same TCP fallback policy as its known domains.
        if any(p.get("id") == "spotify" and p.get("source") == "builtin" for p in profiles):
            lines.append("  - AND,((NETWORK,udp),(DST-PORT,443),(PROCESS-NAME,Spotify.exe)),REJECT")
        if full_browser:
            for b in BROWSER_PROCESSES:
                lines.append(f"  - AND,((NETWORK,udp),(DST-PORT,443),(PROCESS-NAME,{b})),REJECT")

    for proc in processes:
        lines.append(f"  - PROCESS-NAME,{proc},FLY-JP")
    for d in domains:
        lines.append(f"  - DOMAIN-SUFFIX,{d},FLY-JP")
    for k in keywords:
        lines.append(f"  - DOMAIN-KEYWORD,{k},FLY-JP")
    for c in cidrs:
        family = "IP-CIDR6" if ":" in c else "IP-CIDR"
        lines.append(f"  - {family},{c},FLY-JP,no-resolve")
    for port in ports:
        lines.append(f"  - DST-PORT,{port},FLY-JP")

    if full_browser:
        for b in BROWSER_PROCESSES:
            lines.append(f"  - PROCESS-NAME,{b},FLY-JP")

    lines.append("  - MATCH,DIRECT")
    lines.append("")

    rule_lines = [x.strip() for x in lines[rules_start:] if x.strip()]
    matches = [x for x in rule_lines if x.upper().startswith("- MATCH,")]
    if len(matches) != 1 or rule_lines[-1] != "- MATCH,DIRECT":
        raise RuntimeError(
            "生成的分流规则未通过安全校验（MATCH,DIRECT 兜底规则异常），已拒绝启动。"
            "请检查自定义配置里的 domains / keywords / ip_cidrs / ports / processes。"
        )

    return lines[:rules_start], lines[rules_start:]


def redact_runtime_config(cfg: Path, sensitive_urls):
    """Remove subscription credentials from the diagnostic copy on disk.

    Mihomo has already parsed the live configuration before this is called, so
    provider refresh continues from its in-memory configuration while runtime/
    no longer contains subscription tokens.
    """
    try:
        text = Path(cfg).read_text(encoding="utf-8")
        for idx, url in enumerate(sensitive_urls or (), 1):
            text = text.replace(str(url), f"<redacted-subscription-{idx}>")
        text = re.sub(
            r"(?m)^secret:\s*.*$",
            "secret: '<redacted-api-secret>'",
            text,
        )
        Path(cfg).write_text(text, encoding="utf-8", newline="\n")
    except OSError:
        pass
