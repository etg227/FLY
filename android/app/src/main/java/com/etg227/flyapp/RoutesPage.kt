package com.etg227.flyapp

import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.text.InputType
import android.widget.EditText
import android.widget.ScrollView
import androidx.appcompat.app.AlertDialog

fun MainActivity.routes() {
    val host = this
    val apps = SelectedAppsStore.getSelectedPackages(this)
    val browser = BrowserResolver.resolveBrowserPackage(this)
    val common = CommonServicesStore.isEnabled(this)
    val selected = WebTargetStore.ids(this)
    content.card {
        item("常用服务", "X、YouTube、Google、Telegram 和 Pixiv", end = switch(common)) {
            CommonServicesStore.setEnabled(host, !common)
            show()
        }
        divider()
        item("手机应用", if (apps.isEmpty()) "选择游戏和其他应用" else
            "已选 ${apps.size} 个 · " + apps.take(3).joinToString("、") { displayName(it) }, R.drawable.ic_apps) {
            startActivity(Intent(host, InstalledAppsActivity::class.java))
        }
        divider()
        item("网页浏览器", browser?.let { displayName(it) } ?: "未检测到浏览器", R.drawable.ic_globe) {
            val list = BrowserResolver.browsers(host)
            if (list.isEmpty()) toast("请先安装可用浏览器")
            else dialog().setTitle("用哪个浏览器分流？")
                .setItems((listOf("跟随系统") + list.map { displayName(it) }).toTypedArray()) { _, index ->
                    BrowserResolver.select(host, list.getOrNull(index - 1))
                    show()
                }.show()
        }
    }
    content.note("所选应用的非局域网流量走日本线路。浏览器默认只加速命中的网站。")
    content.caption("游戏与平台")
    val presets = WebTargetStore.presets()
    fun render(list: List<Profile>) {
        content.card {
            list.forEachIndexed { i, profile ->
                if (i > 0) divider()
                val on = profile.id in selected
                val hint = when (profile.id) {
                    "dmm" -> "仅 DMM / FANZA 域名"
                    "dmm_full" -> "整浏览器 · 包含其他标签页"
                    "gbf" -> "Granblue Fantasy · Mobage"
                    "kancolle" -> "艦これ · DMM"
                    "umamusume" -> "日服应用与 DMM"
                    "nikke" -> "胜利女神 · 国际版应用与官网"
                    "discord" -> "语音、应用与网页版"
                    else -> "客户端、网页版与音频"
                }
                val toggle = switch(on)
                item(profile.name, hint, end = toggle) {
                    val change = {
                        WebTargetStore.setSelected(host, profile.id, !on)
                        show()
                    }
                    if (profile.fullBrowser && !on) confirm("加速整浏览器？",
                        "所选浏览器中所有标签页的非局域网连接都将走日本节点。玩完页游后请关闭此项。", "开启", change)
                    else change()
                }
            }
        }
    }
    render(presets.take(6))
    content.caption("可选服务")
    render(presets.drop(6))
    content.caption("自定义")
    WebTargetStore.custom(this).forEach { p ->
        val on = p.id in selected
        content.card {
            val summary = listOfNotNull(p.description.ifBlank { null }, if (p.fullBrowser) "整浏览器" else null,
                if (p.ports.isNotEmpty()) "端口 ${p.ports.joinToString()}" else null).joinToString(" · ")
            item(p.name, summary.ifBlank { "自定义规则" }, end = switch(on)) {
                WebTargetStore.setSelected(host, p.id, !on)
                show()
            }
            put(row().apply {
                put(button("编辑") { profileEditor(p) }, 0, weight = 1f)
                put(button("删除") {
                    confirm("删除 ${p.name}？", "将同时移除对应的分流规则。", "删除") {
                        WebTargetStore.remove(host, p.id)
                        show()
                    }
                }.apply { setTextColor(low) }, 0, weight = 1f, start = 10)
            }, top = 8)
        }
    }
    content.put(button("＋  添加加速网站", true) { profileEditor() }, top = 14)
    content.note("也可以粘贴 IP 或 CIDR。高级编辑支持关键词、端口、Android 包名和测速地址。")
    val launchable = WebTargetStore.plan(this).profiles.filterNot { it.common }
        .filter { it.launchUrl != null || it.packages.any { pkg -> packageManager.getLaunchIntentForPackage(pkg) != null } }
    if (launchable.isNotEmpty()) {
        content.caption("快速打开")
        content.card {
            launchable.forEach { p ->
                item(p.name, symbol = R.drawable.ic_play) {
                    val app = p.packages.firstNotNullOfOrNull { packageManager.getLaunchIntentForPackage(it) }
                    val web = p.launchUrl?.let { Intent(Intent.ACTION_VIEW, Uri.parse(it)).setPackage(browser) }
                    runCatching { startActivity(requireNotNull(app ?: web)) }.onFailure { toast("没有可用的应用或浏览器") }
                }
            }
        }
    }
}

private fun MainActivity.profileEditor(initial: Profile? = null) {
    val id = initial?.id ?: WebTargetStore.newId()
    val fields = column().apply { pad(20, 4) }
    val address = EditText(this).apply { hint = "网址、域名、IP 或 CIDR"; setSingleLine() }
    val name = EditText(this).apply { hint = "名称（可选）"; setSingleLine() }
    val json = EditText(this).apply {
        typeface = Typeface.MONOSPACE
        textSize = 13f
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        minLines = 6
        maxLines = 15
        setHorizontallyScrolling(false)
    }
    var advanced = initial != null
    fun simple() = Routing.site(address.text.toString(), name.text.toString().trim(), id)
    fun advancedForm(target: Profile) {
        advanced = true
        fields.removeAllViews()
        fields.note("processes 填 Android 包名。端口规则会覆盖加入 VPN 的所有应用，测速地址仅用于排序。")
        json.setText(WebTargetStore.encode(target).apply { remove("id") }.toString(2))
        fields.put(json, top = 8)
    }
    if (initial != null) advancedForm(initial)
    else {
        fields.put(address)
        fields.put(name)
        fields.note("www. 开头覆盖整个站点，其他子域名只匹配该子域名及其下级。")
        fields.put(button("高级编辑 · JSON") {
            if (address.text.isBlank()) advancedForm(Profile(id, name.text.toString()))
            else runCatching { advancedForm(simple()) }.onFailure { address.error = it.message }
        }, top = 12)
    }
    val dlg = dialog().setTitle(if (initial == null) "添加加速网站" else "编辑分流规则")
        .setView(ScrollView(this).apply { addView(fields) })
        .setNegativeButton("取消", null).setPositiveButton("保存并启用", null).show()
    dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
        try {
            val profile = if (advanced) WebTargetStore.parse(json.text.toString(), id) else simple()
            val save = {
                WebTargetStore.save(this, profile)
                dlg.dismiss()
                show()
            }
            if (profile.fullBrowser || profile.ports.isNotEmpty()) {
                confirm("确认分流范围", "整浏览器会覆盖所有标签页。端口匹配会覆盖加入 VPN 的所有应用。请确认规则符合预期。", "保存", save)
            } else save()
        } catch (e: Exception) {
            (if (advanced) json else address).error = (e.message ?: "请检查输入").take(120)
        }
    }
}
