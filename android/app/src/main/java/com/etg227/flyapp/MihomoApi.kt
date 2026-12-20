package com.etg227.flyapp

import io.github.oviron.libmihomo.Clash
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

object MihomoApi {
    private val requestId = AtomicLong()

    fun startLogs(consumer: (String) -> Unit) {
        Clash.setEventListener { raw: String? ->
            runCatching {
                val event = JSONObject(raw ?: return@runCatching).getJSONObject("data")
                if (event.optString("type") == "log") {
                    val log = event.getJSONObject("data")
                    val line = log.optString("payload", log.optString("Payload"))
                    if (line.isNotBlank()) consumer(line)
                }
            }
            Unit
        }
        invokeAction("startLog")
    }

    fun stopLogs() { invokeAction("stopLog", timeoutMs = 1000) }

    fun snapshot() = JSONObject(invokeAction("getConnections", timeoutMs = 2500).toString())
    fun traffic() = JSONObject(Clash.getTraffic())

    private fun group() = JSONObject(invokeAction("getProxies").toString())
        .getJSONObject("proxies").getJSONObject("FLY-JP")

    fun candidates(): List<String> {
        repeat(12) { attempt ->
            val all = group().getJSONArray("all")
            if (all.length() > 1) return (0 until all.length()).map { all.getString(it) }
                .filter(NodeSourceManager::isJapanNode).distinct()
            if (attempt < 11) Thread.sleep(300)
        }
        return emptyList()
    }

    fun test(name: String, url: String): Int {
        val args = JSONObject().put("proxy-name", name).put("test-url", url).put("timeout", 5000)
        return invokeAction("testDelay", args.toString(), 6500).toString().toIntOrNull() ?: -1
    }

    fun change(name: String) {
        val params = JSONObject().put("group-name", "FLY-JP").put("proxy-name", name)
        invokeAction("changeProxy", params.toString())
        check(group().optString("now") == name) { "内核没有确认切换，请重试" }
    }

    private fun invokeAction(method: String, data: Any? = null, timeoutMs: Long = 5000): Any? {
        check(Clash.isLoaded() && MihomoManager.isReady()) { "内核尚未就绪" }
        val request = JSONObject().put("id", "fly-${requestId.incrementAndGet()}")
            .put("method", method).put("data", data ?: JSONObject.NULL)
        val latch = CountDownLatch(1)
        val response = AtomicReference<String?>()
        Clash.invokeAction(request.toString()) { result: String? ->
            response.set(result)
            latch.countDown()
        }
        check(latch.await(timeoutMs, TimeUnit.MILLISECONDS)) { "内核响应超时 · $method" }
        val json = JSONObject(checkNotNull(response.get()) { "内核响应为空" })
        check(json.optInt("code", -1) == 0) { "内核操作失败 · $method" }
        return json.opt("data")
    }
}
