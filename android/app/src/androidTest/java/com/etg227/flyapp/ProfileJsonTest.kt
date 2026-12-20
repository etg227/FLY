package com.etg227.flyapp

import org.junit.Assert.*
import org.junit.Test

class ProfileJsonTest {
    @Test fun advancedRoundTrip() {
        val value = Profile("site", "测试", launchUrl = "https://example.jp/",
            domains = listOf("example.jp"), keywords = listOf("gamecdn"),
            packages = listOf("com.example.game"), ipCidrs = listOf("2001:db8::/64"),
            ports = listOf("443", "8100-8102"), testUrls = listOf("https://example.jp/ping"))
        assertEquals(value, WebTargetStore.parse(WebTargetStore.encode(value).toString(), value.id))
    }

    @Test fun legacyAndUnsafeInput() {
        val json = """{"id":"dmm","name":"test","ipCidrs":["203.0.113.6/32"],"launchUrl":"https://sample.example/","ports":[9090]}"""
        val parsed = WebTargetStore.parse(json, "local")
        assertEquals("local", parsed.id)
        assertEquals("https://sample.example/", parsed.launchUrl)
        assertEquals(listOf("203.0.113.6/32"), parsed.ipCidrs)
        assertEquals(listOf("9090"), parsed.ports)
        listOf("""{"name":"App","processes":["Spotify.exe,REJECT"]}""",
            """{"name":"bad","keywords":["test,MATCH"]}""",
            """{"name":"bad","ports":["0-443"]}""").forEach {
            assertTrue(runCatching { WebTargetStore.parse(it, "new") }.isFailure)
        }
    }

    private fun snapshot(host: String, pkg: String = "org.browser", chain: String = "FLY-JP",
                         bytes: Int = 20, type: String = "Tun") = org.json.JSONObject("""
        {"connections":[{"id":"1","metadata":{"type":"$type","sniffHost":"$host","process":"$pkg",
        "destinationPort":"443"},"chains":["$chain"],"upload":10,"download":$bytes}]}
    """)

    @Test fun browserCheckFiltersIdleAndUnrelatedConnections() {
        val probe = WebObservations("org.browser", listOf("dmm.com"))
        val existing = snapshot("games.dmm.com")
        probe.accept(existing, initial = true)
        probe.accept(existing)
        probe.accept(snapshot("notdmm.com", bytes = 100))
        probe.accept(snapshot("dmm.com", pkg = "com.another", bytes = 100))
        probe.accept(snapshot("dmm.com", type = "Inner", bytes = 100))
        assertFalse(probe.viaJapan)
        probe.accept(snapshot("games.dmm.com", bytes = 21))
        assertTrue(probe.viaJapan && probe.received && probe.confirmedBrowser)
        assertFalse(probe.direct)
    }

    @Test fun browserCheckDistinguishesDirectAndUnresolved() {
        val probe = WebObservations("org.browser", listOf("nikke-jp.com"))
        probe.accept(snapshot("", chain = "DIRECT"))
        assertTrue(probe.unidentified)
        assertFalse(probe.direct)
        probe.accept(snapshot("nikke-jp.com", chain = "DIRECT"))
        assertTrue(probe.direct)
        assertFalse(probe.viaJapan)
        probe.accept(snapshot("nikke-jp.com", chain = "REJECT"))
        assertFalse(probe.viaJapan)
    }
}
