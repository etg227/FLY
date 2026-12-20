package com.etg227.flyapp

import android.content.res.ColorStateList
import android.text.InputType
import android.widget.EditText
import android.widget.ProgressBar
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import com.etg227.flyapp.NodeSourceManager as Store

class SourcesPage(private val host: MainActivity) {
    private var loaded: List<FlySubscription>? = null
    private var results = emptyList<SubscriptionRefreshResult>()
    private var local = emptyList<String>()
    private var loading = false
    private var limit = 40
    private var refreshedAt = 0L

    private val picker = host.registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@registerForActivityResult
        host.background({
            val bytes = checkNotNull(host.contentResolver.openInputStream(uri)).use(Store::readLimited)
            Store.saveLocalYaml(host, bytes)
        }) {
            local = it
            host.toast("已导入 ${it.size} 个节点")
            redraw()
        }
    }

    private fun redraw() { if (host.page == Page.NODES) host.show() }

    private fun refresh(online: Boolean) {
        if (loading) return
        val subscriptions = Store.getSubscriptions(host)
        loading = true
        loaded = subscriptions
        host.background({
            val responses = if (online) SubscriptionResilienceManager.refresh(host, subscriptions)
                else subscriptions.map { Store.cached(host, it) }
            responses to Store.loadLocalYamlNodes(host)
        }) { (responses, nodes) ->
            results = responses
            local = nodes
            loading = false
            refreshedAt = android.os.SystemClock.elapsedRealtime()
            redraw()
        }
    }

    fun render() = with(host) {
        val subscriptions = Store.getSubscriptions(host)
        if (!loading && (loaded != subscriptions || android.os.SystemClock.elapsedRealtime() - refreshedAt > 90_000))
            refresh(subscriptions.isNotEmpty())
        val items = mutableListOf<Pair<String, String>>()
        subscriptions.forEachIndexed { i, sub ->
            results.find { it.subscription.id == sub.id }?.nodeNames?.filter(Store::isJapanNode)?.forEach { name ->
                items.add("[S${i + 1}] $name" to "订阅 ${i + 1}")
            }
        }
        local.filter(Store::isJapanNode).forEach { items.add(it to "本地 YAML") }
        content.card {
            item("日本节点  ${items.size}", if (loading) "正在读取节点…" else
                "${subscriptions.size} 条订阅  ·  本地 ${local.size} 个节点", R.drawable.ic_nodes,
                button(if (loading) "刷新中" else "刷新") {
                    refresh(true)
                    redraw()
                }.apply { isEnabled = !loading })
            put(row().apply {
                put(button("添加订阅", true) { add() }, 0, weight = 1f)
                put(button("导入 YAML") { picker.launch(arrayOf("*/*")) }, 0, weight = 1f, start = 10)
            }, top = 12)
        }
        if (subscriptions.isEmpty() && !Store.local(host).exists()) {
            content.caption("第一次使用")
            content.card {
                item("1   添加节点来源", "粘贴自己的 Clash / Mihomo 订阅地址，或选择包含 proxies 的 YAML 文件。FLY 不提供节点。")
                divider()
                item("2   选择分流目标", "常用服务默认开启，也可单独选择应用、游戏或网站。") { show(Page.ROUTES) }
                divider()
                item("3   回首页一键加速", "允许系统建立 VPN，FLY 会检测日本节点并自动选线。") { show(Page.HOME) }
            }
            return@with
        }
        content.caption("节点来源")
        subscriptions.forEachIndexed { index, sub ->
            val result = results.find { it.subscription.id == sub.id }
            val info = result?.userInfo
            content.card {
                item("订阅 ${index+1} · ${Store.displaySubscriptionHost(sub.url)}",
                    result?.message ?: "等待刷新", end = iconButton(R.drawable.ic_delete, "删除订阅") {
                        confirm("移除订阅？", "将删除本机的订阅记录和缓存。", "移除") {
                            Store.removeSubscription(host, sub)
                            redraw()
                        }
                    })
                if (info != null && info.total > 0) {
                    val remaining = (info.total - info.upload - info.download).coerceIn(0L, info.total)
                    val fraction = remaining.toDouble() / info.total
                    val color = if (fraction < 0.1) low else mint
                    put(ProgressBar(host, null, android.R.attr.progressBarStyleHorizontal).apply {
                        max = 1000
                        progress = (fraction * 1000).toInt()
                        progressTintList = ColorStateList.valueOf(color)
                        progressBackgroundTintList = ColorStateList.valueOf(line)
                    }, h = 10, top = 8)
                    note(Store.describeUserInfo(info), color)
                } else if (result != null) note(Store.describeUserInfo(info))
            }
        }
        if (Store.local(host).exists()) content.card {
            item("本地 YAML", "${local.size} 个节点", end = iconButton(R.drawable.ic_delete, "移除本地节点") {
                confirm("移除本地节点？", "原始文件不会被删除。", "移除") {
                    if (Store.removeLocal(host)) local = emptyList()
                    redraw()
                }
            })
        }
        content.caption("可选线路")
        val active = VpnRuntimeManager.isRunning()
        if (items.isEmpty()) content.note(if (loading) "正在读取…" else "未识别到日本节点，请检查节点名称或订阅状态。")
        else content.note(if (active) "点按线路先测速，通过后再切换。" else "连接后可点按线路切换。")
        if (items.isNotEmpty()) content.card {
            items.take(limit).forEachIndexed { i, (name, source) ->
                if (i > 0) divider()
                val current = active && VpnRuntimeManager.getStatus().nodeName == name
                item(name.substringAfter("] ", name), source, end = if (current) label("使用中", 13, mint) else null,
                    action = if (current || !active) null else ({ FlyVpnService.change(host, name) }))
            }
            if (items.size > limit) put(button("显示更多") { limit += 40; redraw() }, top = 12)
        }
    }

    private fun add() = with(host) {
        val input = EditText(host).apply {
            hint = "https://…"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI or
                InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            minLines = 2
            maxLines = 6
            if (android.os.Build.VERSION.SDK_INT >= 26) importantForAutofill = android.view.View.IMPORTANT_FOR_AUTOFILL_NO
        }
        val wrapper = column().apply { pad(22, 6); put(input) }
        val dlg = dialog().setTitle("添加订阅").setMessage("每行一个订阅地址，仅保存在本机。")
            .setView(wrapper).setNegativeButton("取消", null).setPositiveButton("添加并刷新", null).show()
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val text = input.text.toString()
            fun submit() {
                runCatching { Store.addSubscriptions(host, text) }
                    .onSuccess { dlg.dismiss(); redraw() }.onFailure { input.error = it.message }
            }
            if (text.lines().any { it.trim().startsWith("http://", true) }) {
                confirm("订阅地址使用明文 HTTP", "链接和节点信息可能被网络上的其他人读取或修改，建议改用 HTTPS。", "仍然添加", ::submit)
            } else submit()
        }
    }
}
