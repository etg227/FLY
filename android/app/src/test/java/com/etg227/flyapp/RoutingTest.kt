package com.etg227.flyapp

import org.junit.Assert.*
import org.junit.Test
import org.yaml.snakeyaml.Yaml
import java.io.File

class RoutingTest {
    @Test fun dayKeysIncludeLeapDayAndHandleDaylightSavings() {
        val time = java.util.Calendar.getInstance(java.util.TimeZone.getTimeZone("America/New_York"))
        time.set(2024, 2, 1, 0, 10)
        assertEquals(listOf("2024-02-28", "2024-02-29", "2024-03-01"), dayKeys(3, time))
        time.set(2024, 2, 11, 0, 10)
        assertEquals(listOf("2024-03-09", "2024-03-10", "2024-03-11"), dayKeys(3, time))
    }

    private fun site(value: String) = Routing.site(value, "", "custom")
    private val browser = "org.mozilla.firefox"
    private val game = Profile("gbf", "GBF", domains = listOf("granbluefantasy.jp"),
        testUrls = listOf("https://a.test/", "https://b.test/"), builtin = true)
    private val common = Profile("twitter", "X", domains = listOf("x.com"), packages = listOf("com.twitter.android"),
        testUrls = listOf("https://x.com/"), builtin = true, common = true)

    @Test fun siteKeepsNarrowScope() {
        assertEquals(listOf("example.jp"), site("www.example.jp/path?a=b").domains)
        assertEquals(listOf("game.example.jp"), site("game.example.jp").domains)
        assertEquals(listOf("www.github.io"), site("www.github.io").domains)
        assertEquals("http://game.example.jp:8080/", site("http://game.example.jp:8080/abc?token=secret").launchUrl)
        assertEquals(listOf("abc.de"), site("abc.de").domains)
    }

    @Test fun literalIpIsNeverADomain() {
        assertEquals(listOf("203.0.113.3/32"), site("https://203.0.113.3:88/").ipCidrs)
        assertEquals(listOf("2001:db8::1/128"), site("https://[2001:db8::1]/").ipCidrs)
        assertEquals(listOf("2001:db8::/64"), site("2001:db8::/64").ipCidrs)
    }

    @Test fun rejectsUnsafeSelectors() {
        listOf("0.0.0.0/0", "192.168.1.1/33", "10.1.1.999", "ff00::/129", "abc.com/31,REJECT").forEach {
            assertTrue(it, runCatching { Routing.cidr(it) }.isFailure)
        }
        listOf(game.copy(keywords = listOf("x),DIRECT")), game.copy(ports = listOf("0")),
            game.copy(domains = listOf("com")), game.copy(packages = listOf("x.y,MATCH")),
            game.copy(launchUrl = "file:///tmp"), game.copy(testUrls = listOf("https://pass@x.com")))
            .forEach { assertTrue(runCatching { Routing.validate(it) }.isFailure) }
        assertTrue(runCatching { Routing.rules(emptyList(), emptySet(), null) }.isFailure)
    }

    @Test fun onlyExplicitWholeBrowserCoversEveryTab() {
        val plan = RoutePlan(setOf("com.game"), listOf(common, game), browser)
        assertTrue("com.twitter.android" in plan.allowedPackages)
        assertTrue("PROCESS-NAME,com.game,FLY-JP" in plan.rules)
        assertFalse(plan.rules.any { browser in it || "com.twitter.android" in it })
        val full = plan.copy(profiles = listOf(game.copy(fullBrowser = true)))
        assertTrue("PROCESS-NAME,$browser,FLY-JP" in full.rules)
        assertTrue(runCatching { full.copy(browser = null).rules }.isFailure)
    }

    @Test fun advancedSelectorsAndLanOrder() {
        val profile = game.copy(keywords = listOf("testcdn"), ports = listOf("4567", "5000-5010"),
            ipCidrs = listOf("2001:db8::/32"), packages = listOf("com.discord"))
        val rules = Routing.rules(listOf(profile), emptySet(), browser)
        val config = MihomoConfigBuilder.yaml(mapOf("USER2" to "sub_abc.yaml", "LOCAL" to "local.yaml"), rules)
        val root = Yaml().load<Map<String, Any>>(config)
        val parsed = root.getValue("rules") as List<*>
        assertTrue(parsed.first().toString().contains("DIRECT"))
        assertEquals("MATCH,DIRECT", parsed.last())
        assertEquals(1, parsed.count { it.toString().startsWith("MATCH,") })
        assertTrue("IP-CIDR6,2001:db8::/32,FLY-JP,no-resolve" in parsed)
        assertTrue("DST-PORT,4567,FLY-JP" in parsed)
        assertTrue("DST-PORT,5000-5010,FLY-JP" in parsed)
        assertFalse(Routing.validPort("5001-5000"))
        assertFalse(Routing.validPort("80,443"))
        assertTrue("DOMAIN-KEYWORD,testcdn,FLY-JP" in parsed)
        assertTrue("PROCESS-NAME,com.discord,FLY-JP" in parsed)
        assertTrue("[S2]" in config)
        assertEquals(false, root["allow-lan"])
        assertFalse("external-controller" in root)
    }

    @Test fun builtinCatalogMatchesDesktop() {
        val file = File("src/main/assets/profiles.json")
        val catalog = Yaml().load<List<Map<String, Any>>>(file.readText())
        assertEquals(13, catalog.size)
        assertEquals(setOf("twitter", "youtube", "google", "telegram", "pixiv"),
            catalog.filter { it["always_on"] == true }.map { it["id"] }.toSet())
        assertEquals(listOf("dmm_full"), catalog.filter { it["full_browser"] == true }.map { it["id"] })
        assertEquals(13, catalog.map { it["id"] }.toSet().size)
        for (entry in catalog) {
            fun list(key: String) = (entry.getValue(key) as List<*>).map { it.toString() }
            Routing.validate(Profile(entry["id"].toString(), entry["name"].toString(), domains = list("domains"),
                keywords = list("keywords"), ipCidrs = list("ip_cidrs"), testUrls = list("latency_test_urls")))
        }
    }

    @Test fun slowestRequiredProbeWinsAndOptionalFailureDoesNotBlock() {
        val plan = RoutePlan(emptySet(), listOf(game, common, site("optional.example")), browser)
        assertEquals(game.testUrls, plan.required)
        val probe = NodeHealthManager.measure(plan, "JP") { _, url ->
            when (url) { game.testUrls.first() -> 60; game.testUrls.last() -> 180; else -> -1 }
        }
        assertEquals(Probe("JP", 180, 1), probe)
        assertEquals("JP2", NodeHealthManager.best(listOf(probe, Probe("JP2", 200)))?.name)
        assertTrue(runCatching { NodeHealthManager.measure(plan, "JP") { _, url -> if (url.contains("b.test")) -1 else 8 } }.isFailure)
        assertTrue(plan.copy(profiles = listOf(common)).required.single().endsWith("generate_204"))
    }

    @Test fun failuresRequireFiveRecentMatchingErrorsAndCooldown() {
        val tracker = DialFailures()
        val message = "[TCP] dial FLY-JP (match DomainSuffix/foo.com) error: timeout"
        repeat(6) { assertFalse(tracker.feed("dial DIRECT error:", it.toLong())) }
        assertFalse(tracker.feed(message, 0))
        repeat(4) { assertFalse(tracker.feed(message, 21_000L + it)) }
        assertTrue(tracker.feed(message, 21_100))
        repeat(5) { assertFalse(tracker.feed(message, 25_000L + it)) }
        assertTrue(tracker.feed(message, 39_000))
    }

    @Test fun meterDoesNotDoubleCount() {
        val meter = ConnectionMeter()
        val first = listOf(Flow("a", 8, 2, true), Flow("b", 5, 7, false))
        assertEquals(Bytes(10, 12), meter.feed(first))
        assertEquals(Bytes(), meter.feed(first))
        assertEquals(Bytes(4, 1), meter.feed(listOf(Flow("a", 10, 4, true), Flow("b", 0, 1, false))))
        meter.feed(emptyList())
        assertEquals(Bytes(10, 12), meter.feed(first))
    }

    @Test fun japanNamesAndQuota() {
        assertTrue(NodeSourceManager.isJapanNode("[S2] JP-01"))
        assertTrue(NodeSourceManager.isJapanNode("東京"))
        assertFalse(NodeSourceManager.isJapanNode("JP 剩余流量"))
        assertFalse(NodeSourceManager.isJapanNode("SG 01"))
        val info = NodeSourceManager.parseUserInfo("upload=10; download=81; total=100; expire=1850000000000")
        assertEquals(1850000000L, info?.expire)
        assertTrue(NodeSourceManager.describeUserInfo(info).contains("不足 10%"))
    }

    @Test fun selectedGameWebsitesCoverLaunchAndProbeHosts() {
        val catalog = Yaml().load<List<Map<String, Any>>>(File("src/main/assets/profiles.json").readText())
        val selected = listOf("dmm", "nikke").map { id ->
            val entry = catalog.single { it["id"] == id }
            assertNotEquals(true, entry["always_on"])
            val url = entry["url"] as String
            val domains = (entry["domains"] as List<*>).map { it.toString() }
            val endpoints = (entry["latency_test_urls"] as List<*>).map { it.toString() }
            assertTrue(url in endpoints)
            val host = Routing.url(url).host
            assertTrue(domains.any { host == it || host.endsWith(".$it") })
            Profile(id, id, launchUrl = url, domains = domains, testUrls = endpoints, builtin = true)
        }
        val plan = RoutePlan(emptySet(), selected + common, browser)
        assertTrue(browser in plan.allowedPackages)
        assertEquals(setOf("https://games.dmm.com/", "https://nikke-jp.com/"), plan.required.toSet())
        assertTrue("DOMAIN-SUFFIX,dmm.com,FLY-JP" in plan.rules)
        assertTrue("DOMAIN-SUFFIX,nikke-jp.com,FLY-JP" in plan.rules)
    }

    @Test fun webRulesRejectOnlyTargetedQuicBeforeProxy() {
        val dmm = Profile("dmm", "DMM", domains = listOf("dmm.com", "dmm.co.jp"))
        val nikke = Profile("nikke", "NIKKE", domains = listOf("nikke-jp.com", "nikke-en.com"),
            packages = listOf("com.proximabeta.nikke"))
        val plan = RoutePlan(emptySet(), listOf(dmm, nikke), browser)
        val rules = plan.rules
        for (suffix in dmm.domains + nikke.domains) {
            val selector = "DOMAIN-SUFFIX,$suffix"
            val block = rules.indexOf("AND,((NETWORK,udp),(DST-PORT,443),($selector)),REJECT")
            assertTrue(block >= 0 && block < rules.indexOf("$selector,FLY-JP"))
        }
        assertFalse(rules.any { it.endsWith(",REJECT") && !it.contains("DOMAIN-SUFFIX") })
        assertFalse(rules.any { it.contains(browser) })
        assertEquals("MATCH,DIRECT", rules.last())
        val full = plan.copy(profiles = listOf(dmm.copy(fullBrowser = true)))
        assertTrue("AND,((NETWORK,udp),(DST-PORT,443),(PROCESS-NAME,$browser)),REJECT" in full.rules)
        assertFalse(Routing.rules(emptyList(), setOf("com.game"), null).any { it.endsWith(",REJECT") })
    }

    @Test fun browserSnifferPreservesLocalAndExplicitIpRules() {
        val plan = RoutePlan(emptySet(), listOf(game, site("203.0.113.18")), browser)
        val raw = MihomoConfigBuilder.yaml(mapOf("LOCAL" to "local.yaml"), plan.rules)
        val config = Yaml().load<Map<String,Any>>(raw)
        val sniffer = config["sniffer"] as Map<*, *>
        assertEquals(true, sniffer["enable"])
        assertEquals(true, sniffer["parse-pure-ip"])
        val skip = sniffer["skip-dst-address"] as List<*>
        assertTrue("203.0.113.18/32" in skip && "192.168.0.0/16" in skip && "fc00::/7" in skip)
        val protocols = sniffer["sniff"] as Map<*, *>
        assertEquals(setOf("QUIC", "HTTP", "TLS"), protocols.keys)
        val final = config["rules"] as List<*>
        assertTrue(final.indexOf("IP-CIDR,10.0.0.0/8,DIRECT,no-resolve") < final.indexOf(plan.rules.first()))
        assertEquals(plan.rules, final.takeLast(plan.rules.size))
    }
}
