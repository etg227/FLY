package com.etg227.flyapp

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

object WebTargetStore {
    private val packages = mapOf(
        "discord" to listOf("com.discord"),
        "spotify" to listOf("com.spotify.music", "com.spotify.lite"),
        "nikke" to listOf("com.proximabeta.nikke"),
        "umamusume" to listOf("jp.co.cygames.umamusume"),
        "gbf" to listOf("jp.mbga.a12016007.lite"),
        "twitter" to listOf("com.twitter.android"),
        "youtube" to listOf("com.google.android.youtube"),
        "telegram" to listOf("org.telegram.messenger", "org.telegram.messenger.web", "org.thunderdog.challegram"),
        "pixiv" to listOf("jp.pxv.android"),
        "google" to listOf("googlequicksearchbox", "gm", "apps.maps", "apps.photos", "apps.docs", "apps.translate",
            "apps.meetings", "apps.youtube.music", "apps.youtube.kids", "gms", "gsf").map { "com.google.android.$it" }
    )
    private val labels = mapOf(
        "gbf" to "碧蓝幻想", "kancolle" to "舰队 Collection", "dmm" to "DMM / FANZA",
        "dmm_full" to "DMM / FANZA 页游", "umamusume" to "赛马娘 · 日服", "nikke" to "NIKKE"
    )
    private var builtins = emptyList<Profile>()

    fun init(context: Context) {
        val data = JSONArray(context.assets.open("profiles.json").bufferedReader().use { it.readText() })
        builtins = (0 until data.length()).map { decode(data.getJSONObject(it), true) }
    }

    fun presets() = builtins.filterNot { it.common }

    private fun prefs(c: Context) = c.getSharedPreferences("fly_web_targets", 0)
    fun ids(c: Context) = prefs(c).getStringSet("selected_ids", emptySet()).orEmpty().toSet()
    fun setSelected(c: Context, id: String, selected: Boolean) {
        val updated = if (selected) ids(c) + id else ids(c) - id
        prefs(c).edit().putStringSet("selected_ids", updated).apply()
    }

    fun plan(c: Context): RoutePlan {
        val ids = ids(c)
        val common = CommonServicesStore.isEnabled(c)
        val profiles = (builtins + custom(c)).filter { if (it.common) common else it.id in ids }
        return RoutePlan(SelectedAppsStore.getSelectedPackages(c).toSet(), profiles,
            if (profiles.isEmpty()) null else BrowserResolver.resolveBrowserPackage(c))
    }

    fun custom(c: Context): List<Profile> {
        val array = runCatching { JSONArray(prefs(c).getString("custom_targets", "[]")) }.getOrNull() ?: return emptyList()
        return (0 until array.length()).mapNotNull { i ->
            runCatching { decode(array.getJSONObject(i), false) }.getOrNull()
        }
    }

    fun save(c: Context, target: Profile) {
        Routing.validate(target)
        val list = custom(c).filterNot { it.id == target.id } + target
        write(c, list)
        setSelected(c, target.id, true)
    }

    fun remove(c: Context, id: String) {
        write(c, custom(c).filterNot { it.id == id })
        setSelected(c, id, false)
    }

    private fun write(c: Context, list: List<Profile>) {
        val array = JSONArray()
        list.forEach { array.put(encode(it)) }
        prefs(c).edit().putString("custom_targets", array.toString()).apply()
    }

    fun encode(p: Profile) = JSONObject()
        .put("id", p.id).put("name", p.name).put("description", p.description)
        .put("url", p.launchUrl.orEmpty()).put("domains", JSONArray(p.domains))
        .put("keywords", JSONArray(p.keywords)).put("ip_cidrs", JSONArray(p.ipCidrs))
        .put("processes", JSONArray(p.packages)).put("ports", JSONArray(p.ports))
        .put("latency_test_urls", JSONArray(p.testUrls)).put("full_browser", p.fullBrowser)

    fun parse(text: String, id: String): Profile =
        decode(JSONObject(text).put("id", id), false).also(Routing::validate)

    fun newId() = "custom-" + UUID.randomUUID()

    private fun decode(obj: JSONObject, builtin: Boolean): Profile {
        fun items(key: String): List<String> {
            if (!obj.has(key)) return emptyList()
            val array = obj.getJSONArray(key)
            return (0 until array.length()).map { array.getString(it).trim() }.distinct()
        }
        val id = obj.getString("id")
        return Profile(
            id, (if (builtin) labels[id] else null) ?: obj.getString("name").trim(),
            obj.optString("description"), obj.optString("url", obj.optString("launchUrl")).trim().ifBlank { null },
            items("domains").map(Routing::domain), items("keywords"),
            items(if (obj.has("ip_cidrs")) "ip_cidrs" else "ipCidrs").map(Routing::cidr),
            if (builtin) packages[id].orEmpty() else items("processes") + items("packages"),
            items("ports"),
            items("latency_test_urls").ifEmpty { listOf(obj.optString("latency_test_url")).filter(String::isNotBlank) },
            obj.optBoolean("full_browser", obj.optBoolean("fullBrowser")),
            builtin, builtin && obj.optBoolean("always_on")
        )
    }
}
