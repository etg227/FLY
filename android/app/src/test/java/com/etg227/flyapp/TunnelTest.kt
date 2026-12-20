package com.etg227.flyapp

import org.junit.Assert.*
import org.junit.Test
import org.yaml.snakeyaml.Yaml
import java.io.File

class TunnelTest {
    private val chrome = "com.android.chrome"

    private fun catalogPlan(wholeBrowser: Boolean): RoutePlan {
        val entries = Yaml().load<List<Map<String, Any>>>(File("src/main/assets/profiles.json").readText())
        val ids = if (wholeBrowser) setOf("dmm", "dmm_full", "nikke") else setOf("dmm", "nikke")
        val profiles = entries.filter { it["id"] in ids || it["always_on"] == true }.map { e ->
            fun list(key: String) = (e[key] as? List<*>)?.map { it.toString() }.orEmpty()
            Profile(id = e["id"].toString(), name = e["id"].toString(), domains = list("domains"),
                keywords = list("keywords"), fullBrowser = e["full_browser"] == true, builtin = true,
                common = e["always_on"] == true, testUrls = list("latency_test_urls"))
        }
        return RoutePlan(emptySet(), profiles, chrome)
    }

    @Test fun directUsesTheConfiguredResolversEvenWithNoAndroidDnsCallback() {
        val raw = MihomoConfigBuilder.yaml(mapOf("USER1" to "sub_1.yaml"), catalogPlan(true).rules)
        val config = Yaml().load<Map<String, Any>>(raw)
        val dns = config["dns"] as Map<*, *>
        assertFalse("direct-nameserver" in dns)
        assertFalse("direct-nameserver-follow-policy" in dns)
        assertEquals(listOf("https://doh.pub/dns-query", "https://dns.alidns.com/dns-query"), dns["nameserver"])
        assertEquals(listOf("223.5.5.5", "119.29.29.29"), dns["proxy-server-nameserver"])
        assertEquals("fake-ip", dns["enhanced-mode"])
        assertEquals(false, (config["tun"] as Map<*, *>)["enable"]) // JNI owns the only TUN.
    }

    @Test fun screenshotSelectionKeepsChromeAndDmmOnTheProxyWithADirectDefault() {
        val plan = catalogPlan(true)
        val proxy = "PROCESS-NAME,$chrome,FLY-JP"
        assertTrue(chrome in plan.allowedPackages)
        assertTrue(proxy in plan.rules)
        assertTrue("DOMAIN-SUFFIX,dmm.com,FLY-JP" in plan.rules)
        assertTrue("DOMAIN-SUFFIX,nikke-jp.com,FLY-JP" in plan.rules)
        assertEquals("MATCH,DIRECT", plan.rules.last())
        assertFalse(proxy in catalogPlan(false).rules)
        assertEquals(setOf("https://games.dmm.com/", "https://nikke-jp.com/"), plan.required.toSet())
    }

    @Test fun webCheckDoesNotAttributeGoogleServicesToChrome() {
        val sample = TunnelSample(chrome)
        sample.record(6, "com.google.android.gms")
        sample.record(17, "com.google.android.gms")
        sample.record(6, chrome)
        sample.record(6, "$chrome:privileged_process0")
        sample.record(17, chrome)
        sample.record(17, "")
        assertEquals("浏览器归属查询 TCP=2 UDP=1 · 来源未知=1", sample.summary())
        assertFalse(sample.summary().contains("com."))
        assertEquals("浏览器归属查询 TCP=0 UDP=0 · 来源未知=0", TunnelSample(chrome).summary())
    }
}
