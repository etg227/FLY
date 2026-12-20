package com.etg227.flyapp

import android.content.Context
import java.io.File

object MihomoConfigBuilder {
    fun build(context: Context, plan: RoutePlan): String {
        val rules = plan.rules
        val dir = File(context.filesDir, "mihomo/providers")
        dir.mkdirs()
        val providers = linkedMapOf<String, String>()
        val results = SubscriptionResilienceManager.refresh(context)
        results.forEachIndexed { index, result ->
            if (result.success) {
                val sub = result.subscription
                val file = "sub_${sub.id}.yaml"
                val copied = runCatching {
                    NodeSourceManager.replace(File(dir, file), NodeSourceManager.cache(context, sub).readBytes())
                }
                if (copied.isSuccess) providers["USER${index + 1}"] = file
                else FlyLog.w("SUB", "订阅 ${index + 1} 缓存不可用，已跳过")
            }
        }
        if (NodeSourceManager.loadLocalYamlNodes(context).isNotEmpty()) {
            NodeSourceManager.replace(File(dir, "local.yaml"), NodeSourceManager.local(context).readBytes())
            providers["LOCAL"] = "local.yaml"
        }
        check(providers.isNotEmpty()) { "没有可用的节点来源，请刷新订阅或导入 YAML" }
        return yaml(providers, rules)
    }

    private val lanV4 = listOf("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")
    private val lanV6 = listOf("::1/128", "fc00::/7", "fe80::/10")

    // File providers use the exact snapshot checked above. Never import a subscription's listeners or rules.
    fun yaml(providers: Map<String, String>, rules: List<String>): String = buildString {
        // A browser using its own resolver can present a real IP to the TUN. Recover
        // the hostname for routing, preserving explicit IP selectors and LAN addresses.
        val skipSniff = lanV4 + lanV6 + rules.filter { it.startsWith("IP-CIDR,") || it.startsWith("IP-CIDR6,") }
            .map { Routing.cidr(it.split(',')[1]) }
        // This Android bridge does not populate Mihomo's system DNS list.
        // Omit direct-nameserver so DIRECT uses the same configured DoH resolvers.
        appendLine("""
            allow-lan: false
            bind-address: 127.0.0.1
            mode: rule
            log-level: warning
            ipv6: true
            unified-delay: true
            tcp-concurrent: true
            keep-alive-interval: 30
            find-process-mode: always
            profile:
              store-selected: false
              store-fake-ip: true
            dns:
              enable: true
              ipv6: true
              use-system-hosts: true
              enhanced-mode: fake-ip
              fake-ip-range: 198.18.0.1/16
              fake-ip-range6: fdfe:dcba:9876::1/64
              fake-ip-filter: ['*.lan', '*.local', '+.home.arpa', '+.msftconnecttest.com', '+.msftncsi.com', 'time.windows.com', '+.pool.ntp.org', '+.ntp.org', '+.qq.com', '+.steamserver.net']
              default-nameserver: [223.5.5.5, 119.29.29.29]
              nameserver: ['https://doh.pub/dns-query', 'https://dns.alidns.com/dns-query']
              proxy-server-nameserver: [223.5.5.5, 119.29.29.29]
            tun:
              enable: false
            sniffer:
              enable: true
              parse-pure-ip: true
              force-dns-mapping: true
              override-destination: true
              skip-dst-address: [${skipSniff.distinct().joinToString { "'$it'" }}]
              sniff:
                HTTP:
                  ports: [80, 8080]
                TLS:
                  ports: [443, 8443]
                QUIC:
                  ports: [443]
            proxy-providers:
        """.trimIndent())
        providers.forEach { (key, file) ->
            require(key.matches(Regex("USER[0-9]+|LOCAL")) && file.matches(Regex("[a-zA-Z0-9_-]+[.]yaml")))
            appendLine("  $key:")
            appendLine("    type: file")
            appendLine("    path: ./providers/$file")
            if (key != "LOCAL") {
                appendLine("    override:")
                appendLine("      additional-prefix: '[S${key.removePrefix("USER")}] '")
            }
        }
        appendLine("proxy-groups:")
        appendLine("  - name: FLY-JP")
        appendLine("    type: select")
        appendLine("    proxies: [REJECT]")
        appendLine("    use: [${providers.keys.joinToString()}]")
        appendLine("rules:")
        lanV4
            .forEach { appendLine("  - IP-CIDR,$it,DIRECT,no-resolve") }
        lanV6.forEach { appendLine("  - IP-CIDR6,$it,DIRECT,no-resolve") }
        listOf("lan", "local", "home.arpa").forEach { appendLine("  - DOMAIN-SUFFIX,$it,DIRECT") }
        require(rules.last() == "MATCH,DIRECT" && rules.count { it.startsWith("MATCH,") } == 1)
        rules.forEach { appendLine("  - $it") }
    }
}
