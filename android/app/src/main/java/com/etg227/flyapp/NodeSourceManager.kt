package com.etg227.flyapp

import android.content.Context
import android.net.Uri
import android.util.Base64
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import org.yaml.snakeyaml.LoaderOptions
import org.yaml.snakeyaml.Yaml
import org.yaml.snakeyaml.constructor.SafeConstructor
import java.io.File
import java.net.URLDecoder
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit

data class FlySubscription(
    val id: String,
    val url: String
)

data class SubscriptionUserInfo(
    val upload: Long = 0,
    val download: Long = 0,
    val total: Long = 0,
    val expire: Long = 0
)

data class SubscriptionRefreshResult(
    val subscription: FlySubscription,
    val success: Boolean,
    val usedCache: Boolean,
    val message: String,
    val userInfo: SubscriptionUserInfo?,
    val nodeNames: List<String>
)

data class FlyNodePreview(
    val name: String,
    val source: String,
    val isJapan: Boolean
)


object NodeSourceManager {

    private const val PREF_NAME =
        "flyapp_node_sources"

    private const val KEY_SUBSCRIPTIONS =
        "subscriptions"

    private const val USER_AGENT =
        "clash.meta; mihomo (FLYAPP)"


    private val httpClient =
        OkHttpClient.Builder()
            .connectTimeout(
                8,
                TimeUnit.SECONDS
            )
            .readTimeout(
                15,
                TimeUnit.SECONDS
            )
            .writeTimeout(
                15,
                TimeUnit.SECONDS
            )
            .followRedirects(true)
            .followSslRedirects(false)
            .callTimeout(15, TimeUnit.SECONDS)
            .proxy(java.net.Proxy.NO_PROXY)
            .build()


    /*
     * 与 Windows FLY 保持同一套日本节点识别思想。
     */
    private val japanKeywords =
        listOf(
            "japan",
            "jpn",
            "日本",
            "tokyo",
            "osaka",
            "東京",
            "东京",
            "大阪",
            "🇯🇵"
        )


    /*
     * 排除机场经常放在节点列表中的流量/到期信息。
     */
    private val metaHints =
        listOf(
            "traffic",
            "expire",
            "expiry",
            "reset",
            "remaining",
            "剩余",
            "流量",
            "到期",
            "套餐",
            "官网",
            "公告"
        )


    // =========================
    // 订阅保存
    // =========================

    fun getSubscriptions(
        context: Context
    ): List<FlySubscription> {

        val prefs =
            context.getSharedPreferences(
                PREF_NAME,
                Context.MODE_PRIVATE
            )

        val raw =
            prefs.getString(
                KEY_SUBSCRIPTIONS,
                "[]"
            ) ?: "[]"


        return try {

            val array =
                JSONArray(raw)

            val result =
                mutableListOf<FlySubscription>()

            for (
            index in 0 until array.length()
            ) {

                val obj =
                    array.optJSONObject(index)
                        ?: continue

                val id =
                    obj.optString("id")
                        .trim()

                val url =
                    obj.optString("url")
                        .trim()

                if (
                    id.matches(Regex("[a-zA-Z0-9_-]{1,48}")) && isValidHttpUrl(url)
                ) {

                    result.add(
                        FlySubscription(
                            id = id,
                            url = url
                        )
                    )
                }
            }

            result

        } catch (_: Exception) {

            emptyList()
        }
    }


    private fun saveSubscriptions(
        context: Context,
        subscriptions: List<FlySubscription>
    ) {

        val array =
            JSONArray()

        subscriptions.forEach { item ->

            val obj =
                JSONObject()

            obj.put(
                "id",
                item.id
            )

            obj.put(
                "url",
                item.url
            )

            array.put(obj)
        }


        context.getSharedPreferences(
            PREF_NAME,
            Context.MODE_PRIVATE
        )
            .edit()
            .putString(
                KEY_SUBSCRIPTIONS,
                array.toString()
            )
            .apply()
    }


    @Synchronized
    fun addSubscriptions(context: Context, text: String): Int {
        val urls = text.lines().map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        require(urls.isNotEmpty() && urls.all(::isValidHttpUrl)) { "请输入有效的订阅地址，每行一条" }
        val old = getSubscriptions(context)
        val added = urls.filterNot { url -> old.any { it.url == url } }.map { FlySubscription(sha256(it).take(16), it) }
        require(added.isNotEmpty()) { "订阅已存在" }
        saveSubscriptions(context, old + added)
        return added.size
    }

    @Synchronized
    fun removeSubscription(context: Context, sub: FlySubscription) {
        saveSubscriptions(context, getSubscriptions(context).filterNot { it.id == sub.id })
        cache(context, sub).delete()
        File(context.filesDir, "mihomo/providers/sub_${sub.id}.yaml").delete()
        context.getSharedPreferences(PREF_NAME, 0).edit().remove(sub.id).apply()
    }

    fun local(context: Context) = File(context.filesDir, "node_sources/nodes.yaml")

    fun cache(context: Context, sub: FlySubscription) = File(context.filesDir, "subscription_cache/sub_${sub.id}.yaml")

    fun readLimited(input: java.io.InputStream): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(16384)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            require(out.size() + n <= 16 * 1024 * 1024) { "文件超过 16 MB" }
            out.write(buffer, 0, n)
        }
        return out.toByteArray()
    }

    @Synchronized
    fun replace(file: File, bytes: ByteArray) {
        file.parentFile?.mkdirs()
        val temp = File(file.parentFile, ".${file.name}.tmp")
        try {
            temp.outputStream().use { it.write(bytes); it.fd.sync() }
            android.system.Os.rename(temp.absolutePath, file.absolutePath)
        } finally {
            temp.delete()
        }
    }

    fun removeLocal(context: Context): Boolean {
        File(context.filesDir, "mihomo/providers/local.yaml").delete()
        return local(context).delete()
    }

    fun saveLocalYaml(context: Context, bytes: ByteArray): List<String> {
        val names = tryParseYamlNodes(bytes.toString(Charsets.UTF_8))
        require(names.isNotEmpty()) { "未识别到 proxies 节点，原文件已保留" }
        replace(local(context), bytes)
        return names
    }

    fun cached(context: Context, sub: FlySubscription): SubscriptionRefreshResult {
        val file = cache(context, sub)
        val names = runCatching { file.inputStream().use { parseNodeNames(readLimited(it)) } }.getOrDefault(emptyList())
        val info = parseUserInfo(context.getSharedPreferences(PREF_NAME, 0).getString(sub.id, "").orEmpty())
        val ok = names.isNotEmpty()
        return SubscriptionRefreshResult(sub, ok, ok, if (ok) "本地缓存" else "暂无缓存", info, names)
    }

    fun refreshSubscription(context: Context, sub: FlySubscription): SubscriptionRefreshResult {
        try {
            val request = Request.Builder().url(sub.url).header("User-Agent", USER_AGENT).build()
            httpClient.newCall(request).execute().use { response ->
                check(response.isSuccessful) { "HTTP ${response.code}" }
                val bytes = readLimited(checkNotNull(response.body).byteStream())
                val names = parseNodeNames(bytes)
                check(names.isNotEmpty()) { "未识别到节点" }
                val header = response.header("subscription-userinfo").orEmpty()
                synchronized(this) {
                    check(sub in getSubscriptions(context)) { "订阅已移除" }
                    replace(cache(context, sub), bytes)
                    context.getSharedPreferences(PREF_NAME, 0).edit().putString(sub.id, header).apply()
                }
                return SubscriptionRefreshResult(sub, true, false, "已更新", parseUserInfo(header), names)
            }
        } catch (e: Exception) {
            val previous = cached(context, sub)
            val reason = when (e) {
                is java.net.SocketTimeoutException -> "连接超时"
                is java.net.UnknownHostException -> "域名解析失败"
                is IllegalStateException -> FlyLog.sanitize(e.message.orEmpty()).take(60)
                else -> "连接失败"
            }
            return previous.copy(message = reason + if (previous.success) "，使用缓存" else "，已跳过")
        }
    }

    fun loadLocalYamlNodes(
        context: Context
    ): List<String> {

        val file =
            File(
                context.filesDir,
                "node_sources/nodes.yaml"
            )

        if (
            !file.exists() ||
            file.length() <= 0
        ) {
            return emptyList()
        }


        return try {

            parseNodeNames(
                file.readBytes()
            )

        } catch (_: Exception) {

            emptyList()
        }
    }


    // =========================
    // 节点解析
    // =========================

    fun parseNodeNames(
        body: ByteArray
    ): List<String> {

        if (body.isEmpty()) {
            return emptyList()
        }


        val text =
            body.toString(
                Charsets.UTF_8
            )
                .removePrefix(
                    "\uFEFF"
                )
                .trim()


        if (text.isBlank()) {
            return emptyList()
        }


        /*
         * 先尝试标准 Clash / Mihomo YAML。
         */
        val yamlNodes =
            tryParseYamlNodes(text)

        if (yamlNodes.isNotEmpty()) {
            return yamlNodes
        }


        /*
         * 再尝试 URI 订阅：
         * ss://
         * vmess://
         * vless://
         * trojan://
         * ...
         */
        val directUriNodes =
            parseUriSubscription(text)

        if (directUriNodes.isNotEmpty()) {
            return directUriNodes
        }


        /*
         * 最后尝试 Base64 包裹的 URI 订阅。
         */
        val decoded =
            decodeBase64Subscription(text)

        if (
            decoded != null &&
            decoded != text
        ) {

            val decodedNodes =
                parseUriSubscription(
                    decoded
                )

            if (decodedNodes.isNotEmpty()) {
                return decodedNodes
            }
        }


        return emptyList()
    }


    private fun tryParseYamlNodes(
        text: String
    ): List<String> {

        return try {

            val yaml =
                Yaml(
                    SafeConstructor(LoaderOptions().apply { codePointLimit = 16 * 1024 * 1024 })
                )

            val root =
                yaml.load<Any>(text)


            if (root !is Map<*, *>) {
                return emptyList()
            }


            val proxies =
                root["proxies"]


            if (proxies !is List<*>) {
                return emptyList()
            }


            proxies.mapNotNull { item ->

                val map =
                    item as? Map<*, *>
                        ?: return@mapNotNull null

                map["name"]
                    ?.toString()
                    ?.trim()
                    ?.takeIf {
                        it.isNotBlank()
                    }
            }
                .distinct()

        } catch (_: Exception) {

            emptyList()
        }
    }


    private fun parseUriSubscription(
        text: String
    ): List<String> {

        val supported =
            listOf(
                "ss://",
                "ssr://",
                "vmess://",
                "vless://",
                "trojan://",
                "hysteria://",
                "hysteria2://",
                "tuic://",
                "wireguard://"
            )


        return text
            .lineSequence()
            .map {
                it.trim()
            }
            .filter {
                    line ->

                supported.any {
                        scheme ->

                    line.startsWith(
                        scheme,
                        ignoreCase = true
                    )
                }
            }
            .mapNotNull { line ->

                extractUriNodeName(line)
            }
            .distinct()
            .toList()
    }


    private fun extractUriNodeName(
        line: String
    ): String? {

        /*
         * 大多数现代 URI 订阅会把显示名称放在 #fragment。
         */
        val index =
            line.lastIndexOf('#')

        if (
            index >= 0 &&
            index < line.length - 1
        ) {

            return try {

                URLDecoder.decode(
                    line.substring(
                        index + 1
                    ),
                    StandardCharsets.UTF_8.name()
                )
                    .trim()
                    .takeIf {
                        it.isNotBlank()
                    }

            } catch (_: Exception) {

                line.substring(
                    index + 1
                )
                    .trim()
                    .takeIf {
                        it.isNotBlank()
                    }
            }
        }


        return null
    }


    private fun decodeBase64Subscription(
        text: String
    ): String? {

        return try {

            val compact =
                text.filterNot {
                    it.isWhitespace()
                }


            if (compact.length < 24) {
                return null
            }


            val decoded =
                Base64.decode(
                    compact,
                    Base64.DEFAULT
                )


            decoded.toString(
                Charsets.UTF_8
            )

        } catch (_: Exception) {

            null
        }
    }


    // =========================
    // 日本节点筛选
    // =========================

    fun isJapanNode(
        name: String
    ): Boolean {

        if (name.isBlank()) {
            return false
        }


        val lower =
            name.lowercase(
                Locale.ROOT
            )


        if (
            metaHints.any {
                lower.contains(
                    it.lowercase(
                        Locale.ROOT
                    )
                )
            }
        ) {
            return false
        }


        /*
         * 单独处理 JP，
         * 避免 "jp" 出现在其他普通单词里造成误判。
         */
        val jpRegex =
            Regex(
                "(^|[^a-z])jp([^a-z]|$)",
                RegexOption.IGNORE_CASE
            )


        if (
            jpRegex.containsMatchIn(
                lower
            )
        ) {
            return true
        }


        return japanKeywords.any {
                keyword ->

            lower.contains(
                keyword.lowercase(
                    Locale.ROOT
                )
            )
        }
    }


    fun onlyJapanNodes(
        names: List<String>
    ): List<String> {

        return names
            .filter {
                isJapanNode(it)
            }
            .distinct()
    }


    // =========================
    // subscription-userinfo
    // =========================

    fun parseUserInfo(
        header: String
    ): SubscriptionUserInfo? {

        if (header.isBlank()) {
            return null
        }


        val values =
            mutableMapOf<String, Long>()


        header.split(';')
            .forEach { part ->

                val index =
                    part.indexOf('=')

                if (
                    index <= 0 ||
                    index >= part.length - 1
                ) {
                    return@forEach
                }


                val key =
                    part.substring(
                        0,
                        index
                    )
                        .trim()
                        .lowercase(
                            Locale.ROOT
                        )


                val value =
                    part.substring(
                        index + 1
                    )
                        .trim()
                        .toDoubleOrNull()
                        ?.takeIf {
                            it.isFinite()
                        }
                        ?.toLong()


                if (value != null) {
                    values[key] = value.coerceAtLeast(0L)
                }
            }


        if (values.isEmpty()) {
            return null
        }


        return SubscriptionUserInfo(
            upload =
                values["upload"] ?: 0,

            download =
                values["download"] ?: 0,

            total =
                values["total"] ?: 0,

            expire =
                normalizeExpire(
                    values["expire"] ?: 0
                )
        )
    }


    fun describeUserInfo(
        info: SubscriptionUserInfo?
    ): String {

        if (info == null) {
            return "订阅未提供流量信息"
        }


        val used =
            maxOf(
                0,
                info.upload
            ) +
                    maxOf(
                        0,
                        info.download
                    )


        val parts =
            mutableListOf<String>()


        if (info.total > 0) {

            val remaining =
                maxOf(
                    0,
                    info.total - used
                )

            var quota =
                "剩余 ${formatBytes(remaining)} / 共 ${formatBytes(info.total)}"


            if (
                remaining.toDouble() /
                info.total.toDouble() < 0.1
            ) {

                quota +=
                    "（不足 10%）"
            }


            parts.add(quota)

        } else if (used > 0) {

            parts.add(
                "已用 ${formatBytes(used)}"
            )
        }


        if (info.expire > 0) {

            val date =
                try {

                    SimpleDateFormat(
                        "yyyy-MM-dd",
                        Locale.getDefault()
                    )
                        .format(
                            Date(
                                info.expire * 1000
                            )
                        )

                } catch (_: Exception) {

                    null
                }


            if (date != null) {

                parts.add(
                    "到期 $date"
                )
            }
        }


        return if (
            parts.isEmpty()
        ) {

            "订阅未提供流量信息"

        } else {

            parts.joinToString(
                " · "
            )
        }
    }


    // =========================
    // Helpers
    // =========================

    fun displaySubscriptionHost(
        url: String
    ): String {

        return try {

            Uri.parse(url)
                .host
                ?.takeIf {
                    it.isNotBlank()
                }
                ?: "订阅"

        } catch (_: Exception) {

            "订阅"
        }
    }


    private fun normalizeExpire(
        input: Long
    ): Long {

        var value =
            input


        if (value <= 0) {
            return 0
        }


        while (
            value >
            100_000_000_000L
        ) {

            value /= 1000
        }


        return value
    }


    private fun formatBytes(
        input: Long
    ): String {

        var value =
            maxOf(
                0L,
                input
            )
                .toDouble()


        val units =
            arrayOf(
                "B",
                "KB",
                "MB",
                "GB",
                "TB"
            )


        for (unit in units) {

            if (
                value < 1024 ||
                unit == "TB"
            ) {

                return when (unit) {

                    "B",
                    "KB" ->
                        String.format(
                            Locale.US,
                            "%.0f %s",
                            value,
                            unit
                        )

                    else ->
                        String.format(
                            Locale.US,
                            "%.2f %s",
                            value,
                            unit
                        )
                }
            }

            value /= 1024
        }


        return "0 B"
    }


    private fun isValidHttpUrl(value: String) =
        runCatching { Routing.url(value) }.isSuccess

    private fun sha256(
        value: String
    ): String {

        val bytes =
            MessageDigest
                .getInstance("SHA-256")
                .digest(
                    value.toByteArray(
                        Charsets.UTF_8
                    )
                )


        return bytes.joinToString("") {
            "%02x".format(it)
        }
    }
}
