package com.etg227.flyapp

import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import androidx.lifecycle.Lifecycle
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/**
 * Only retain counters for the selected service. Never store a browsing history.
 * Ignore existing idle connections, core URL tests, and traffic from other apps.
 */
class WebObservations(private val browser: String, private val domains: List<String>) {
    private val baseline = mutableMapOf<String, Pair<Long, Long>>()
    var viaJapan = false
        private set
    var received = false
        private set
    var direct = false
        private set
    var confirmedBrowser = false
        private set
    var unidentified = false
        private set

    fun accept(data: JSONObject, initial: Boolean = false) {
        val rows = data.optJSONArray("connections") ?: return
        for (i in 0 until rows.length()) {
            val row = rows.optJSONObject(i) ?: continue
            val meta = row.optJSONObject("metadata") ?: continue
            if (!meta.optString("type").equals("Tun", true)) continue
            val pkg = meta.optString("process")
            if (pkg.isNotBlank() && pkg.substringBefore(':') != browser) continue
            val id = row.optString("id")
            if (id.isBlank()) continue
            val up = row.optLong("upload")
            val down = row.optLong("download")
            if (initial) {
                baseline[id] = up to down
                continue
            }
            val old = baseline[id]
            if (old != null && up <= old.first && down <= old.second) continue
            val host = meta.optString("sniffHost").ifBlank { meta.optString("host") }.trimEnd('.').lowercase()
            if (host.isBlank() && pkg == browser && meta.optInt("destinationPort") == 443) unidentified = true
            if (domains.none { host == it || host.endsWith(".$it") }) continue
            val chain = row.optJSONArray("chains") ?: continue
            fun has(name: String) = (0 until chain.length()).any { chain.optString(it) == name }
            if (pkg.isNotBlank()) confirmedBrowser = true
            if (has("FLY-JP")) {
                viaJapan = true
                if (down > (old?.second ?: 0L)) received = true
            } else if (has("DIRECT")) direct = true
        }
    }

    fun describe(): String {
        val detail = when {
            direct && viaJapan -> "目标同时出现直连和日本线路，请查看诊断日志"
            direct -> "检测到目标直连，请检查分流规则并重新连接"
            received -> "目标经过日本线路，已收到数据。若未加载完成，可换节点并检查页面依赖"
            viaJapan -> "目标经过日本线路，暂未观测到返回数据，建议换节点重试"
            unidentified -> "浏览器存在未识别域名的连接，未捕获目标。请检查浏览器安全 DNS 或重试"
            else -> "未捕获目标连接，可能命中缓存、连接过短或未进入 VPN。尝试关闭旧标签页后重测"
        }
        return if ((direct || viaJapan) && !confirmedBrowser) "应用来源未识别 · $detail" else detail
    }
}

object WebCheck {
    private val generation = AtomicInteger()
    private val sample = AtomicReference<TunnelSample?>()

    fun recordOwner(protocol: Int, pkg: String) {
        sample.get()?.record(protocol, pkg)
    }

    @Volatile var summary = ""
        private set

    @Synchronized fun clear() {
        generation.incrementAndGet()
        sample.set(null)
        summary = ""
    }

    @Synchronized private fun publish(token: Int, text: String) {
        if (generation.get() == token) summary = text
    }

    fun open(activity: MainActivity, browser: String, profile: Profile) {
        val status = VpnRuntimeManager.getStatus()
        val node = status.nodeName ?: return
        val url = profile.launchUrl ?: return
        val token = generation.incrementAndGet()
        sample.set(null)
        val target = if (profile.builtin) profile.name else "自定义网站"
        val observations = WebObservations(browser, profile.domains)
        publish(token, "正在准备网页检测…")
        activity.background({ runCatching { MihomoApi.snapshot() }.getOrNull() }) { before ->
            if (token != generation.get()) return@background
            if (!activity.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED) ||
                !VpnRuntimeManager.isRunning() || browser !in VpnRuntimeManager.getStatus().packages ||
                FlyVpnService.activeSignature != FlyVpnService.signature(activity)) {
                publish(token, "连接或分流配置已改变，请重试")
                return@background
            }
            if (before == null) {
                publish(token, "读取内核连接失败，请重新连接")
                return@background
            }
            observations.accept(before, initial = true)
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).setPackage(browser)
                .addCategory(Intent.CATEGORY_BROWSABLE)
            publish(token, "正在检测 $target · 请保持网页打开约 12 秒，再回到这里查看")
            activity.toast("请等待约 12 秒，再回到 FLY 查看结果")
            val counters = TunnelSample(browser)
            sample.set(counters)
            runCatching { activity.startActivity(intent) }.onSuccess {
                // Do not replay custom paths, signed URLs or query strings in the core probe.
                val probeUrl = if (profile.builtin) url else Routing.url(url).resolve("/").toASCIIString()
                observe(token, observations, node, target, probeUrl, counters)
            }.onFailure {
                sample.compareAndSet(counters, null)
                publish(token, "浏览器无法打开链接，请重新选择浏览器")
            }
        }
    }

    private fun observe(token: Int, observations: WebObservations, node: String, target: String, url: String, counters: TunnelSample) {
        Thread({
            val deadline = SystemClock.elapsedRealtime() + 12_000
            var sampled = false
            while (SystemClock.elapsedRealtime() < deadline && token == generation.get()) {
                runCatching { MihomoApi.snapshot() }.onSuccess {
                    observations.accept(it)
                    sampled = true
                }
                Thread.sleep(300)
            }
            if (token != generation.get()) return@Thread
            sample.compareAndSet(counters, null)
            FlyLog.i("TUN", "网页检测期间 · ${counters.summary()}")
            publish(token, "$target · 正在单独检测节点到网站的连通性…")
            val delay = runCatching { MihomoApi.test(node, url) }.getOrDefault(-1)
            if (token != generation.get()) return@Thread
            val probe = if (delay > 0) "节点探测 $delay ms" else "节点探测失败"
            val route = when {
                VpnRuntimeManager.getStatus().nodeName != node -> "检测期间节点发生变化，请重测"
                !sampled -> "内核连接采样失败"
                else -> observations.describe()
            }
            val result = "$target · $probe\n$route"
            publish(token, result)
            FlyLog.i("WEB", result.replace('\n', ' '))
        }, "fly-web-check").start()
    }
}
