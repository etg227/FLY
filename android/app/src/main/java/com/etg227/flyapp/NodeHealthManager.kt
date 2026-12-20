package com.etg227.flyapp

import android.content.Context
import java.util.concurrent.Callable
import java.util.concurrent.CancellationException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

data class Probe(val name: String, val delay: Int, val missed: Int = 0)

object NodeHealthManager {
    fun measure(plan: RoutePlan, name: String, test: (String, String) -> Int): Probe =
        measure(plan, name, test, System.nanoTime() + TimeUnit.SECONDS.toNanos(28))

    private fun measure(plan: RoutePlan, name: String, test: (String, String) -> Int,
                        optionalDeadlineNs: Long): Probe {
        var worst = 0
        var misses = 0
        for (url in plan.required + plan.optional) {
            if (Thread.currentThread().isInterrupted) throw CancellationException()
            if (url in plan.optional && System.nanoTime() >= optionalDeadlineNs) {
                misses++
                continue
            }
            val ms = try { test(name, url) } catch (e: InterruptedException) { throw e } catch (_: Exception) { -1 }
            if (ms <= 0) {
                check(url !in plan.required) { "节点未通过服务检测" }
                misses++
            } else worst = maxOf(worst, ms)
        }
        return Probe(name, worst, misses)
    }

    fun best(results: List<Probe>) = results.minWithOrNull(compareBy<Probe>({ it.missed }, { it.delay }))

    fun choose(c: Context, plan: RoutePlan, exclude: String? = null, requested: String? = null,
               cancelled: () -> Boolean): Probe {
        val nodes = MihomoApi.candidates().filter { it != exclude && (requested == null || it == requested) }
        check(nodes.isNotEmpty()) { if (exclude == null) "未找到日本节点，请检查订阅" else "暂无其他日本节点" }
        fun checkActive() {
            if (cancelled() || Thread.currentThread().isInterrupted) throw CancellationException()
        }
        fun select(result: Probe): Probe {
            checkActive()
            MihomoApi.change(result.name)
            NodePreferenceStore.rememberNode(c, result.name)
            FlyLog.i("NODE", "已确认节点 ${result.name} · ${result.delay} ms")
            return result
        }
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(28)
        val last = NodePreferenceStore.getLastNode(c)
        if (exclude == null && last != null && last in nodes && NodePreferenceStore.isStickyEnabled(c)) {
            val previous = runCatching { measure(plan, last, MihomoApi::test, deadline) }.getOrNull()
            if (previous != null && previous.missed == 0 && previous.delay <= NodePreferenceStore.getStickyMaxDelayMs(c))
                return select(previous)
        }
        checkActive()
        val pool = Executors.newFixedThreadPool(minOf(6, nodes.size))
        try {
            val tasks = nodes.map { name ->
                Callable {
                    checkActive()
                    measure(plan, name, MihomoApi::test, deadline)
                }
            }
            val healthy = pool.invokeAll(tasks, 35, TimeUnit.SECONDS).mapNotNull { runCatching { it.get() }.getOrNull() }
            FlyLog.i("NODE", "日本节点测速通过 ${healthy.size} / ${nodes.size}")
            return select(best(healthy) ?: error("没有通过服务检测的日本节点"))
        } finally {
            pool.shutdownNow()
        }
    }
}

class DialFailures {
    private val times = ArrayDeque<Long>()
    private var last: Long? = null

    @Synchronized fun feed(line: String, now: Long): Boolean {
        if ("dial FLY-JP" !in line || "error:" !in line) return false
        while (times.isNotEmpty() && now - times.first() >= 20_000) times.removeFirst()
        times.addLast(now)
        if (times.size < 5 || last?.let { now - it <= 15_000 } == true) return false
        times.clear()
        last = now
        return true
    }
}
