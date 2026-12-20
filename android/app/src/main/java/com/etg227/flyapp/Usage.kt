package com.etg227.flyapp

import android.content.Context
import android.content.SharedPreferences
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

data class Bytes(val jp: Long = 0, val direct: Long = 0) {
    operator fun plus(b: Bytes) = Bytes(jp + b.jp, direct + b.direct)
}

data class Flow(val id: String, val up: Long, val down: Long, val jp: Boolean)

class ConnectionMeter {
    private var seen = emptyMap<String, Long>()

    fun feed(flows: List<Flow>): Bytes {
        val next = mutableMapOf<String, Long>()
        var result = Bytes()
        for (flow in flows) {
            if (flow.id.isBlank() || flow.id in next) continue
            val total = flow.up.coerceAtLeast(0) + flow.down.coerceAtLeast(0)
            val old = seen[flow.id] ?: 0
            val delta = if (total >= old) total - old else total
            next[flow.id] = total
            result += if (flow.jp) Bytes(jp = delta) else Bytes(direct = delta)
        }
        seen = next
        return result
    }
}

data class Rate(val down: Long = 0, val up: Long = 0)
data class Stats(val rate: Rate, val history: List<Rate>, val session: Bytes, val today: Bytes,
                 val month: Bytes, val week: List<Pair<String, Bytes>>, val since: Long)

fun dayKeys(count: Int, current: Calendar = Calendar.getInstance()): List<String> {
    val day = current.clone() as Calendar
    val formatter = SimpleDateFormat("yyyy-MM-dd", Locale.US).apply { timeZone = day.timeZone }
    day.add(Calendar.DATE, 1 - count)
    return List(count) {
        formatter.format(day.time).also { day.add(Calendar.DATE, 1) }
    }
}

object Usage {
    private lateinit var prefs: SharedPreferences
    private val days = mutableMapOf<String, Bytes>()
    private var meter = ConnectionMeter()
    private var session = Bytes()
    private var since = 0L
    private val rates = ArrayDeque<Rate>()
    private var lastSave = 0L

    fun init(context: Context) {
        prefs = context.getSharedPreferences("fly_usage", 0)
        prefs.all.forEach { (key, raw) ->
            runCatching {
                val values = raw.toString().split(',')
                days[key] = Bytes(values[0].toLong(), values[1].toLong())
            }
        }
    }

    @Synchronized fun begin() {
        session = Bytes()
        meter = ConnectionMeter()
        rates.clear()
        since = android.os.SystemClock.elapsedRealtime()
    }

    fun sample() {
        val data = MihomoApi.snapshot().optJSONArray("connections")
        val rate = MihomoApi.traffic()
        val flows = if (data == null) emptyList() else (0 until data.length()).mapNotNull { i ->
            val item = data.optJSONObject(i) ?: return@mapNotNull null
            val chains = item.optJSONArray("chains")
            val jp = chains != null && (0 until chains.length()).any { chains.optString(it) == "FLY-JP" }
            Flow(item.optString("id"), item.optLong("upload"), item.optLong("download"), jp)
        }
        synchronized(this) {
            if (since == 0L) return
            val delta = meter.feed(flows)
            session += delta
            val day = dayKeys(1).last()
            days[day] = (days[day] ?: Bytes()) + delta
            rates.addLast(Rate(rate.optLong("down"), rate.optLong("up")))
            if (rates.size > 30) rates.removeFirst()
            if (android.os.SystemClock.elapsedRealtime() - lastSave > 20_000) save()
        }
    }

    @Synchronized fun end() {
        since = 0
        rates.clear()
        save()
    }

    private fun save() {
        val cutoff = dayKeys(62).first()
        days.keys.removeAll { it < cutoff }
        val edit = prefs.edit().clear()
        days.forEach { (date, b) -> edit.putString(date.toString(), "${b.jp},${b.direct}") }
        edit.apply()
        lastSave = android.os.SystemClock.elapsedRealtime()
    }

    @Synchronized fun stats(): Stats {
        val dates = dayKeys(7)
        val prefix = dates.last().take(7)
        val month = days.filterKeys { it.startsWith(prefix) }.values.fold(Bytes(), Bytes::plus)
        val week = dates.map { it to (days[it] ?: Bytes()) }
        return Stats(rates.lastOrNull() ?: Rate(), rates.toList(), session, week.last().second, month, week, since)
    }
}

fun bytes(amount: Long): String {
    var value = amount.coerceAtLeast(0).toDouble()
    for (unit in listOf("B", "KB", "MB", "GB", "TB")) {
        if (value < 1024 || unit == "TB") return String.format(Locale.US,
            if (unit == "B" || value >= 100) "%.0f %s" else "%.1f %s", value, unit)
        value /= 1024
    }
    return "0 B"
}
