package com.etg227.flyapp

import java.util.concurrent.atomic.AtomicInteger

/** Count owner lookups only while a web check is open. These are not packet or page counts. */
class TunnelSample(private val browser: String) {
    private val tcp = AtomicInteger()
    private val udp = AtomicInteger()
    private val unknown = AtomicInteger()

    fun record(protocol: Int, pkg: String) {
        when {
            pkg.isBlank() -> unknown.incrementAndGet()
            pkg.substringBefore(':') != browser -> return
            protocol == 6 -> tcp.incrementAndGet()
            protocol == 17 -> udp.incrementAndGet()
        }
    }

    fun summary() = "浏览器归属查询 TCP=${tcp.get()} UDP=${udp.get()} · 来源未知=${unknown.get()}"
}
