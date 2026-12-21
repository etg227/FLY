from __future__ import annotations
import json, queue, re, threading, time, urllib.parse, urllib.request, urllib.error

class MihomoApiError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

def _not_found(err):
    return getattr(err, "status", None) == 404

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward the local controller token to a redirected URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class MihomoApi:
    def __init__(self, port=19090, secret=""):
        self.base = f"http://127.0.0.1:{int(port)}"
        self.secret = str(secret or "")
        self._provider_by_node = None
        self._provider_ok = False
        self._provider_at = 0.0
        self._provider_lock = threading.Lock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def open_response(self, method, path, data=None, timeout=8):
        body = None
        headers = {}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        return self._opener.open(req, timeout=timeout)

    def _request(self, method, path, data=None, timeout=8):
        try:
            with self.open_response(method, path, data, timeout) as resp:
                raw = resp.read()
                return None if not raw else json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            raise MihomoApiError(f"HTTP {e.code}: {detail or e.reason}", status=e.code) from e
        except Exception as e:
            raise MihomoApiError(str(e)) from e

    def get_group(self, group="FLY-JP"):
        return self._request("GET", f"/proxies/{urllib.parse.quote(group, safe='')}")

    def active_config(self):
        return self._request("GET", "/configs", timeout=0.7)

    def connections(self):
        return self._request("GET", "/connections", timeout=5)

    def select(self, node_name, group="FLY-JP"):
        self._request("PUT", f"/proxies/{urllib.parse.quote(group, safe='')}", {"name": node_name})

    def _refresh_provider_index(self):
        mapping = {}
        data = self._request("GET", "/providers/proxies", timeout=5)
        providers = data.get("providers", {}) if isinstance(data, dict) else {}
        if not isinstance(providers, dict):
            providers = {}
        for provider_name, provider in providers.items():
            proxies = provider.get("proxies", []) if isinstance(provider, dict) else []
            for proxy in proxies:
                name = str(proxy.get("name", "") if isinstance(proxy, dict) else proxy).strip()
                if name:
                    # Config gives each provider an additional-prefix, so names
                    # are unique across providers. Keep setdefault as a safe
                    # fallback for old cached configs.
                    mapping.setdefault(name, str(provider_name))
        self._provider_by_node = mapping
        return mapping

    def provider_for_node(self, node_name, refresh=False, _retry_after=2.0):
        with self._provider_lock:
            now = time.time()
            need = refresh or self._provider_by_node is None or not self._provider_ok
            blocked = (not self._provider_ok and self._provider_by_node is not None
                       and (now - self._provider_at) < _retry_after)
            if need and not blocked:
                self._provider_at = now
                try:
                    self._refresh_provider_index()
                    self._provider_ok = True
                except Exception:
                    self._provider_ok = False
                    if self._provider_by_node is None:
                        self._provider_by_node = {}
            return self._provider_by_node.get(node_name)

    @staticmethod
    def _delay_value(data):
        delay = data.get("delay") if isinstance(data, dict) else None
        if isinstance(delay, int) and delay > 0:
            return delay
        raise MihomoApiError("No usable latency result")

    def delay(self, node_name, test_url, timeout_ms=5000):
        name = urllib.parse.quote(node_name, safe="")
        qs = urllib.parse.urlencode({"url": test_url, "timeout": int(timeout_ms)})
        req_timeout = (int(timeout_ms) / 1000) + 3

        def probe_provider(provider):
            p = urllib.parse.quote(provider, safe="")
            return self._delay_value(self._request(
                "GET", f"/providers/proxies/{p}/{name}/healthcheck?{qs}", timeout=req_timeout))

        provider = self.provider_for_node(node_name)
        if provider:
            try:
                return probe_provider(provider)
            except MihomoApiError as e:
                if not _not_found(e):
                    raise
                provider = self.provider_for_node(node_name, refresh=True)
                if provider:
                    try:
                        return probe_provider(provider)
                    except MihomoApiError as retry_error:
                        if not _not_found(retry_error):
                            raise

        try:
            return self._delay_value(self._request(
                "GET", f"/proxies/{name}/delay?{qs}", timeout=req_timeout))
        except MihomoApiError as e:
            if not _not_found(e):
                raise
            provider = self.provider_for_node(node_name, refresh=True)
            if not provider:
                raise
            return probe_provider(provider)

META_HINTS = ("traffic","expire","expiry","reset","remaining","剩余","流量","到期","套餐","官网","公告")
DEFAULT_JP = ("japan","jpn","日本","tokyo","osaka","東京","东京","大阪","🇯🇵")

def looks_like_japan(name, keywords=None):
    if not name:
        return False
    lower = name.lower()
    if any(x in lower for x in META_HINTS):
        return False
    words = keywords if isinstance(keywords, (list,tuple)) and keywords else DEFAULT_JP
    for word in words:
        w = str(word).strip()
        if len(w) < 2:
            continue
        wl = w.lower()
        if wl == "jp":
            if re.search(r"(^|[^a-z])jp([^a-z]|$)", lower):
                return True
        elif wl in lower:
            return True
    return False

class JapanNodeSelector:
    def __init__(self, api, log, keywords=None, test_urls=None, required_urls=None,
                 test_url="https://www.gstatic.com/generate_204", timeout_ms=5000,
                 light_url="https://www.gstatic.com/generate_204",
                 cancel_event=None, total_timeout_s=35, optional_urls=None, fallback_url=None):
        self.api, self.log = api, log
        self.keywords = keywords
        source = required_urls if required_urls is not None else test_urls
        self.required_urls = list(dict.fromkeys(
            str(x).strip() for x in (source or []) if str(x).strip()))
        self.light_url = str(light_url or test_url or "https://www.gstatic.com/generate_204").strip()
        self.test_urls = self.required_urls or [self.light_url]
        self.test_url = self.test_urls[0]
        self.fallback_url = fallback_url
        # 用户自己添加的网站：首页是否响应测速请求不可控（只支持 http、慢、
        # 屏蔽探测……）。这类目标只用来给节点排序，测不通不会让节点判为不可用，
        # 否则一个不响应探测的首页就能让加速永远无法启动。
        self.optional_urls = [u for u in dict.fromkeys(
            str(x).strip() for x in (optional_urls or []) if str(x).strip())
            if u not in self.test_urls]
        self.timeout_ms = max(1000, min(30000, int(timeout_ms)))
        self.cancel_event = cancel_event
        self.total_timeout_s = max(5, int(total_timeout_s))

    def _cancelled(self):
        return bool(self.cancel_event and self.cancel_event.is_set())

    def _check_cancelled(self):
        if self._cancelled():
            raise MihomoApiError("Node selection cancelled")

    def candidates(self, group="FLY-JP"):
        self._check_cancelled()
        data = self.api.get_group(group)
        nodes = data.get("all", []) if isinstance(data, dict) else []
        out, seen = [], set()
        for n in nodes:
            if (isinstance(n, str) and n not in seen
                    and n.upper() not in {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"}
                    and looks_like_japan(n, self.keywords)):
                out.append(n); seen.add(n)
        return out

    def wait_for_candidates(self, group="FLY-JP", wait_s=20):
        deadline = time.time() + max(1, wait_s)
        waiting_logged = False
        last_err = None
        while True:
            self._check_cancelled()
            try:
                nodes = self.candidates(group)
            except MihomoApiError as e:
                nodes = []; last_err = str(e)
            else:
                last_err = None
            if nodes:
                return nodes
            if time.time() >= deadline:
                if last_err:
                    raise MihomoApiError(f"Provider not ready: {last_err}")
                raise MihomoApiError("No Japan node found (Japan / JPN / JP / 日本 / Tokyo / Osaka).")
            if not waiting_logged:
                self.log("[JP] Waiting for node provider to load...")
                waiting_logged = True
            if self.cancel_event:
                if self.cancel_event.wait(0.5):
                    self._check_cancelled()
            else:
                time.sleep(0.5)

    def measure(self, node):
        """A node is healthy only if every selected service target succeeds.

        The generic gstatic endpoint is used only when no profile supplied a
        service-specific latency target.
        """
        return self.measure_detail(node)[0]

    def measure_detail(self, node, *, required_delay_only=False, deadline=None):
        """Return (delay, failed_optional_urls); required targets raise on failure."""
        self._check_cancelled()
        urls = self.required_urls or [self.light_url]
        delays = []
        for url in urls:
            self._check_cancelled()
            try:
                delays.append(self.api.delay(node, url, self.timeout_ms))
            except Exception as e:
                # Only multi-service selective routing sets this. Legacy mode
                # and a lone service still require the original service URL.
                if self.fallback_url and len(urls) == 1:
                    self._check_cancelled()
                    if deadline is None or time.monotonic() < deadline:
                        return self.api.delay(node, self.fallback_url, self.timeout_ms), []
                raise MihomoApiError(f"{url}: {e}") from e
        if not delays:
            raise MihomoApiError("No latency target")
        required_delay = max(delays)
        missed = []
        for url in self.optional_urls:
            self._check_cancelled()
            try:
                delays.append(self.api.delay(node, url, self.timeout_ms))
            except MihomoApiError:
                if self._cancelled():
                    raise
                missed.append(url)
            except Exception:
                missed.append(url)
        return (required_delay if required_delay_only else max(delays)), missed

    def measure_light(self, node):
        # Keep watchdog/sticky service-aware. A target service being blocked is
        # a real failure even when Google's 204 endpoint still answers.
        return self.measure(node)

    def _measure(self, node, *, required_delay_only=False, deadline=None):
        try:
            delay, missed = self.measure_detail(
                node, required_delay_only=required_delay_only, deadline=deadline)
            return node, delay, missed
        except Exception as e:
            return node, None, str(e)

    def commit_selection(self, chosen, group):
        self._check_cancelled()
        self.api.select(chosen, group)
        now = self.api.get_group(group).get("now")
        if now != chosen:
            raise MihomoApiError(f"Switch failed: expected {chosen!r}, got {now!r}")

    def probe_candidates(self, nodes, *, report=True, required_delay_only=False, deadline=None):
        """Return healthy (name, delay, optional misses) tuples without changing the group."""
        self._check_cancelled()
        extra = f" + {len(self.optional_urls)} optional target(s)" if self.optional_urls else ""
        if report:
            self.log(f"[JP] Found {len(nodes)} Japan candidate(s); testing {len(self.test_urls)} required target(s){extra}.")
        results = []
        jobs = queue.Queue()
        output = queue.Queue()
        for n in nodes:
            jobs.put(n)

        if deadline is None:
            deadline = time.monotonic() + self.total_timeout_s

        def worker():
            while not self._cancelled() and time.monotonic() < deadline:
                try:
                    n = jobs.get_nowait()
                except queue.Empty:
                    return
                output.put(self._measure(n, required_delay_only=required_delay_only, deadline=deadline))

        # Daemon workers are deliberate: urllib/socket calls cannot be forcibly
        # cancelled. Stop/close must not be held hostage by a stuck probe.
        workers = [threading.Thread(target=worker, daemon=True)
                   for _ in range(min(6, len(nodes)))]
        for t in workers:
            t.start()

        completed = 0
        while completed < len(nodes) and time.monotonic() < deadline:
            self._check_cancelled()
            try:
                n, d, err = output.get(timeout=min(0.25, max(0.01, deadline-time.monotonic())))
            except queue.Empty:
                continue
            completed += 1
            if d is not None:
                if report:
                    note = f" (optional probe failed: {len(err)})" if err else ""
                    self.log(f"[JP TEST {completed}/{len(nodes)}] {n}: {d} ms{note}")
                results.append((n, d, len(err)))
            elif report:
                self.log(f"[JP TEST {completed}/{len(nodes)}] {n}: unavailable ({err})")
        if completed < len(nodes):
            self.log(f"[JP] 测速总时限 {self.total_timeout_s}s 已到；剩余探测线程将作为 daemon 自行结束。")

        self._check_cancelled()
        return results

    def auto_select(self, group="FLY-JP", wait_s=20, preferred=None,
                    sticky_max_delay_ms=1000, exclude=None):
        excluded = set(exclude or ())
        nodes = [n for n in self.wait_for_candidates(group, wait_s) if n not in excluded]
        if not nodes:
            raise MihomoApiError("No eligible Japan nodes remain after excluding failed nodes.")

        if preferred and preferred in nodes:
            try:
                d, missed = self.measure_detail(preferred)
                if missed:
                    self.log("[JP] Last node did not answer an optional probe; re-selecting.")
                elif d <= int(sticky_max_delay_ms):
                    self.commit_selection(preferred, group)
                    self.log(f"[JP STICKY] {preferred} ({d} ms) — verified against selected service.")
                    return preferred, d
                else:
                    self.log(f"[JP] Last node degraded ({d} ms > {sticky_max_delay_ms} ms); re-selecting.")
            except Exception as e:
                self.log(f"[JP] Last node unavailable ({e}); re-selecting.")

        results = self.probe_candidates(nodes)
        # 先比“可选目标测速通过几个”，再比延迟。
        healthy = sorted(results, key=lambda x: (x[2], x[1]))
        if not healthy:
            raise MihomoApiError("没有任何通过所选服务健康检查的日本节点；保持加速未启动。")

        chosen, delay, missed = healthy[0]
        if missed:
            self.log("[JP] 所选节点部分可选目标未响应，已按通过数量和延迟选线。")
        self.commit_selection(chosen, group)
        self.log(f"[JP SELECT] {chosen} ({delay} ms)")
        return chosen, delay

    def cycle_next(self, group="FLY-JP"):
        data = self.api.get_group(group)
        current = data.get("now")
        nodes = self.candidates(group)
        if not nodes:
            raise MihomoApiError("No Japan nodes available.")
        start = (nodes.index(current) + 1) % len(nodes) if current in nodes else 0
        ordered = nodes[start:] + nodes[:start]
        errors = []
        for chosen in ordered:
            if chosen == current:
                continue
            try:
                delay = self.measure(chosen)  # validate before changing traffic
                self.commit_selection(chosen, group)
                self.log(f"[JP SWITCH] {current or '(none)'} -> {chosen} ({delay} ms)")
                return chosen, delay
            except Exception as e:
                errors.append(f"{chosen}: {e}")
                self.log(f"[JP SWITCH] 跳过不可用节点 {chosen}: {e}")
        raise MihomoApiError(
            "没有找到可切换的健康日本节点；当前节点保持不变。" +
            (" " + "; ".join(errors[:3]) if errors else ""))
