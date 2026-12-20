package com.etg227.flyapp

import java.net.IDN
import java.net.InetAddress
import java.net.URI

data class Profile(
    val id: String,
    val name: String,
    val description: String = "",
    val launchUrl: String? = null,
    val domains: List<String> = emptyList(),
    val keywords: List<String> = emptyList(),
    val ipCidrs: List<String> = emptyList(),
    val packages: List<String> = emptyList(),
    val ports: List<String> = emptyList(),
    val testUrls: List<String> = emptyList(),
    val fullBrowser: Boolean = false,
    val builtin: Boolean = false,
    val common: Boolean = false
)

object Routing {
    val packagePattern = Regex("[a-zA-Z][a-zA-Z0-9_]*(?:\\.[a-zA-Z][a-zA-Z0-9_]*)+")
    private val ipv4 = Regex("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}")
    private val ipv6 = Regex("[0-9a-fA-F:.]+")
    private val keyword = Regex("[a-zA-Z0-9_.-]{2,128}")
    private val tenants = setOf("github.io", "pages.dev", "blogspot.com", "appspot.com", "workers.dev",
        "vercel.app", "netlify.app", "web.app", "firebaseapp.com", "herokuapp.com", "azurewebsites.net",
        "onrender.com", "railway.app", "surge.sh", "amazonaws.com", "cloudfront.net", "notion.site",
        "githubusercontent.com", "storage.googleapis.com", "azureedge.net")

    fun domain(input: String): String {
        val host = IDN.toASCII(input.trimEnd('.'), IDN.USE_STD3_ASCII_RULES).lowercase()
        require(host.length <= 253 && '.' in host && host.any { it in 'a'..'z' }) { "域名格式无效" }
        return host
    }

    fun cidr(value: String): String {
        val ip = value.substringBefore('/')
        val max = if (':' in ip) {
            require(ipv6.matches(ip) && runCatching { InetAddress.getByName(ip).address.size }.getOrNull() == 16) {
                "IPv6 地址无效"
            }
            128
        } else {
            require(ipv4.matches(ip) && ip.split('.').all { it.toInt() <= 255 && it.toInt().toString() == it }) {
                "IPv4 地址无效"
            }
            32
        }
        val mask = value.substringAfter('/', max.toString()).toIntOrNull()
        require(mask != null && mask in 1..max) { "请输入 1 到 $max 之间的前缀长度" }
        return "$ip/$mask"
    }

    fun url(value: String): URI {
        val uri = URI(value)
        require(uri.scheme?.lowercase() in setOf("http", "https") && uri.host != null &&
            uri.rawUserInfo == null && (uri.port == -1 || uri.port in 1..65535)) { "请输入有效的 HTTP 或 HTTPS 网址" }
        return uri
    }

    fun site(value: String, name: String, id: String): Profile {
        val input = value.trim()
        require(input.isNotBlank()) { "请填写网址、域名或 IP" }
        val literal = input.substringBefore('/')
        if (ipv4.matches(literal) || (literal.count { it == ':' } >= 2 && ipv6.matches(literal))) {
            val range = cidr(input)
            return Profile(id, name.ifBlank { input }, range, ipCidrs = listOf(range))
        }
        val uri = url(if ("://" in input) input else "https://$input")
        val host = uri.host.lowercase().removeSurrounding("[", "]")
        val root = URI(uri.scheme, null, host, uri.port, "/", null, null).toASCIIString()
        if (ipv4.matches(host) || ':' in host) {
            return Profile(id, name.ifBlank { host }, host, root, ipCidrs = listOf(cidr(host)))
        }
        val domain = domain(host)
        val suffix = if (domain.startsWith("www.") && domain.count { it == '.' } >= 2 &&
            tenants.none { domain.endsWith(".$it") }) domain.removePrefix("www.") else domain
        return Profile(id, name.ifBlank { suffix }, suffix, root, domains = listOf(suffix))
    }

    fun validPort(raw: String): Boolean {
        if (!raw.matches(Regex("[0-9]{1,5}(-[0-9]{1,5})?"))) return false
        val min = raw.substringBefore('-').toInt()
        val max = raw.substringAfter('-').toInt()
        return min in 1..65535 && max in min..65535
    }

    fun validate(p: Profile) {
        require(p.name.isNotBlank() && p.name.length <= 120) { "名称应为 1 到 120 个字符" }
        require(p.domains.isNotEmpty() || p.ipCidrs.isNotEmpty() || p.keywords.isNotEmpty() ||
            p.ports.isNotEmpty() || p.packages.isNotEmpty() || p.fullBrowser) { "至少填写一项匹配条件" }
        p.domains.forEach { require(domain(it) == it) { "请使用小写域名" } }
        p.ipCidrs.forEach { require(cidr(it) == it) { "请使用 IP/前缀长度 格式" } }
        require(p.keywords.all { keyword.matches(it) && it.any(Char::isLetterOrDigit) }) { "关键词至少两位，限英文、数字、点、下划线或短横线" }
        require(p.packages.all(packagePattern::matches)) { "进程请填写 Android 包名，例如 com.discord" }
        require(p.ports.all(::validPort)) { "端口应在 1 到 65535 之间" }
        p.launchUrl?.let(::url)
        p.testUrls.forEach(::url)
    }

    fun rules(profiles: List<Profile>, apps: Set<String>, browser: String?): List<String> {
        profiles.forEach(::validate)
        val packages = apps + profiles.filterNot { it.common }.flatMap { it.packages } +
            if (profiles.any { it.fullBrowser }) setOf(requireNotNull(browser) { "整浏览器模式需要选择浏览器" }) else emptySet()
        require(packages.all(packagePattern::matches)) { "应用包名无效" }
        require(packages.isNotEmpty() || profiles.isNotEmpty()) { "请先选择分流目标" }
        val sites = profiles.flatMap { it.domains }.distinct().map { "DOMAIN-SUFFIX,$it" } +
            profiles.flatMap { it.keywords }.distinct().map { "DOMAIN-KEYWORD,$it" }
        return buildList {
            // Mihomo skips a proxy rule for UDP when the active node only supports TCP.
            // Keep HTTP/3 from falling through to DIRECT. Never block UDP/443 phone-wide.
            val webMatches = if (browser != null && browser in packages)
                sites + "PROCESS-NAME,$browser" else sites
            webMatches.forEach { add("AND,((NETWORK,udp),(DST-PORT,443),($it)),REJECT") }
            packages.forEach { add("PROCESS-NAME,$it,FLY-JP") }
            sites.forEach { add("$it,FLY-JP") }
            profiles.flatMap { it.ipCidrs }.distinct().forEach {
                val family = if (':' in it) "IP-CIDR6" else "IP-CIDR"
                add("$family,$it,FLY-JP,no-resolve")
            }
            profiles.flatMap { it.ports }.distinct().forEach { add("DST-PORT,$it,FLY-JP") }
            add("MATCH,DIRECT")
        }.distinct()
    }
}

data class RoutePlan(val apps: Set<String>, val profiles: List<Profile>, val browser: String?) {
    val allowedPackages: Set<String> = apps + profiles.flatMap { it.packages } + listOfNotNull(browser)
    val rules get() = Routing.rules(profiles, apps, browser)
    val required = profiles.filter { it.builtin && !it.common }.flatMap { it.testUrls }.distinct()
        .ifEmpty { listOf("https://www.gstatic.com/generate_204") }
    val optional = profiles.filterNot { it.builtin }.flatMap { it.testUrls.ifEmpty { listOfNotNull(it.launchUrl) } }
        .distinct().filterNot { it in required }
}
