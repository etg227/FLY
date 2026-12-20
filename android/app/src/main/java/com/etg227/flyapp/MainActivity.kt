package com.etg227.flyapp

import android.Manifest
import android.graphics.Color
import android.content.Intent
import android.net.VpnService
import android.os.*
import android.view.Gravity
import android.view.View
import android.widget.*
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import java.util.Locale
import java.util.concurrent.Executors
import com.etg227.flyapp.VpnRuntimeManager as Runtime
import com.etg227.flyapp.VpnRuntimeManager.State as State
import com.etg227.flyapp.VpnRuntimeManager.NetworkState as Net

enum class Page(val title: String, val symbol: Int) {
    HOME("连接", R.drawable.ic_home), ROUTES("分流", R.drawable.ic_routes),
    NODES("节点", R.drawable.ic_nodes), STATS("用量", R.drawable.ic_chart),
    SETTINGS("设置", R.drawable.ic_tune), LOGS("诊断日志", R.drawable.ic_log)
}

class MainActivity : AppCompatActivity(), Runtime.Listener {
    private lateinit var header: LinearLayout
    lateinit var content: LinearLayout
    private lateinit var scroll: ScrollView
    private lateinit var navigation: LinearLayout
    private val ui = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    val sources = SourcesPage(this)
    val updates = AndroidUpdates(this)
    private val prefs by lazy { getSharedPreferences("fly_ui", 0) }
    var page = Page.HOME
        private set
    private var previous = Page.HOME
    private var restart = false
    private var refresh: ((Stats) -> Unit)? = null
    private val vpn = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (VpnService.prepare(this) == null) connect() else toast("未获 VPN 授权，未开始加速")
    }
    private val notifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        if (!it) toast("通知已关闭，仍可在首页停止加速")
        requestVpn()
    }
    private val back = object : OnBackPressedCallback(true) {
        override fun handleOnBackPressed() {
            show(when (page) {
                Page.LOGS -> Page.SETTINGS
                Page.SETTINGS -> previous
                else -> Page.HOME
            })
        }
    }
    private val tick = object : Runnable {
        override fun run() {
            refresh?.invoke(Usage.stats())
            ui.postDelayed(this, 1000L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = column()
        header = row().apply { pad(21, 9) }
        val margin = maxOf(if (resources.configuration.screenWidthDp < 360) 14 else 20,
            (resources.configuration.screenWidthDp - 560) / 2)
        content = column().apply { setPadding(dp(margin), 0, dp(margin), dp(28)) }
        scroll = ScrollView(this).apply {
            isVerticalScrollBarEnabled = false
            addView(content, FrameLayout.LayoutParams(FILL, WRAP))
        }
        navigation = row().apply { setBackgroundColor(0xFF101115.toInt()); pad(8, 5) }
        root.put(header)
        root.put(scroll, h = 0, weight = 1f)
        root.put(navigation)
        setContentView(root)
        inset(root)
        onBackPressedDispatcher.addCallback(this, back)
        page = Page.entries.getOrNull(prefs.getInt("page", 0)) ?: Page.HOME
        if (Runtime.isRunning() || Runtime.isStarting() || intent.action == "fly.tile") page = Page.HOME
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        show(Page.HOME)

    }

    override fun onStart() {
        super.onStart()
        Runtime.addListener(this)
        show(page, true)
        ui.post(tick)
    }

    override fun onStop() {
        Runtime.removeListener(this)
        ui.removeCallbacks(tick)
        super.onStop()
    }

    override fun onDestroy() { io.shutdownNow(); super.onDestroy() }

    fun <T> background(work: () -> T, done: (T) -> Unit) {
        io.execute {
            val result = runCatching(work)
            runOnUiThread {
                if (!isDestroyed && !isFinishing) result.fold(done) {
                    toast(FlyLog.sanitize(it.message ?: "操作失败").take(100))
                }
            }
        }
    }

    override fun onVpnStatusChanged(status: Runtime.Status) {
        if (restart && status.state == State.STOPPED) {
            restart = false
            ui.postDelayed({ if (!isDestroyed && !isFinishing) begin() }, 350)
        }
        if (page != Page.LOGS && page != Page.SETTINGS) show(page, true)
    }

    fun show(next: Page = page, keepPosition: Boolean = next == page) {
        val y = if (keepPosition) scroll.scrollY else 0
        if (next == Page.SETTINGS && page.ordinal < 4) previous = page
        page = next
        back.isEnabled = page != Page.HOME
        if (page.ordinal < 4) prefs.edit().putInt("page", page.ordinal).apply()
        refresh = null
        header.removeAllViews()
        navigation.removeAllViews()
        content.removeAllViews()
        val detail = page.ordinal >= 4
        navigation.visibility = if (detail) View.GONE else View.VISIBLE
        if (detail) header.put(iconButton(R.drawable.ic_back_clean, "返回") { back.handleOnBackPressed() }, 48, 48)
        if (page == Page.HOME) {
            header.put(ImageView(this).apply { setImageResource(R.drawable.ic_fly) }, 33, 33)
            header.put(label("FLY", 25, paper, true).apply { letterSpacing = 0.09f }, 0, weight = 1f, start = 9)
            val state = Runtime.getStatus()
            val active = state.state == State.RUNNING && state.networkState == Net.ONLINE
            val title = when (state.state) {
                State.RUNNING -> if (active) "已连接" else "检查中"
                State.STARTING -> "连接中"
                State.STOPPING -> "停止中"
                State.ERROR -> "连接失败"
                else -> "未连接"
            }
            header.put(label("●  $title", 12, if (active) mint else if (state.state == State.ERROR) low else muted), WRAP)
        } else header.put(label(page.title, 25, paper, true), 0, weight = 1f, start = if (detail) 14 else 0)
        if (!detail) {
            header.put(iconButton(R.drawable.ic_tune, "设置") { show(Page.SETTINGS) }, 48, 48, start = 14)
            Page.entries.take(4).forEach { entry ->
                val selected = entry == page
                val color = if (selected) mint else muted
                navigation.put(column().apply {
                    gravity = Gravity.CENTER
                    pad(0, 6)
                    put(icon(entry.symbol, color), 23, 23)
                    put(label(entry.title, 12, color, selected), WRAP, top = 4)
                    isSelected = selected
                    tap { show(entry, false) }
                }, 0, weight = 1f)
            }
        }
        if (Runtime.isRunning() && FlyVpnService.activeSignature != null &&
            FlyVpnService.activeSignature != FlyVpnService.signature(this) && !detail) {
            val apply = hasTargets() && hasSource()
            content.put(button(if (apply) "配置已更改 · 重新连接生效" else "配置已清空 · 停止当前连接", true) {
                restart = apply
                show(Page.HOME)
                FlyVpnService.stop(this)
            }, top = 8)
        }
        when (page) {
            Page.HOME -> home()
            Page.ROUTES -> routes()
            Page.NODES -> sources.render()
            Page.STATS -> stats()
            Page.SETTINGS -> settings()
            Page.LOGS -> logs()
        }
        refresh?.invoke(Usage.stats())
        scroll.post { scroll.scrollTo(0, y) }
    }

    private fun hasTargets() = CommonServicesStore.isEnabled(this) || WebTargetStore.ids(this).isNotEmpty() ||
        SelectedAppsStore.getSelectedPackages(this).isNotEmpty()

    private fun hasSource() = NodeSourceManager.getSubscriptions(this).isNotEmpty() ||
        NodeSourceManager.local(this).isFile

    private fun begin() {
        if (Runtime.isRunning() || Runtime.isStarting()) return
        if (!hasSource()) { show(Page.NODES); return }
        if (!hasTargets()) { show(Page.ROUTES); return }
        if (Build.VERSION.SDK_INT >= 33 && !prefs.getBoolean("asked", false) &&
            !NotificationManagerCompat.from(this).areNotificationsEnabled()) {
            prefs.edit().putBoolean("asked", true).apply()
            notifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else requestVpn()
    }

    private fun requestVpn() {
        val intent = VpnService.prepare(this)
        if (intent == null) connect()
        else confirm("允许 FLY 使用 VPN", "仅对选中的应用和浏览器分流。未命中规则的请求直连。系统同一时间只能使用一个 VPN。", "继续") {
            vpn.launch(intent)
        }
    }

    private fun connect() {
        runCatching { FlyVpnService.start(this) }.onFailure { toast("无法启动，请检查系统的 VPN 与后台限制") }
    }

    private fun home() {
        val s = Runtime.getStatus()
        val running = s.state == State.RUNNING
        val busy = s.state == State.STARTING || s.state == State.STOPPING
        val enabled = hasSource()
        val title = when {
            running -> "停止加速"
            s.state == State.STARTING -> "取消连接"
            busy -> "停止中"
            !enabled -> "添加节点"
            !hasTargets() -> "选择目标"
            else -> "一键加速"
        }
        val orb = FrameLayout(this)
        orb.addView(Orbit(this).apply { mode = if (busy || running && s.networkState != Net.ONLINE) 2 else if (running) 1 else 0 },
            FrameLayout.LayoutParams(FILL, FILL))
        val center = column().apply { gravity = Gravity.CENTER }
        val clock = label("JAPAN  /  JP", 11, mint, true).apply { letterSpacing = 0.10f }
        center.put(icon(if (running || busy) R.drawable.ic_home else R.drawable.ic_fly, mint), 43, 43)
        center.put(label(title, 21, paper, true), WRAP, top = 7)
        center.put(clock, WRAP, top = 6)
        center.background = shape(Color.TRANSPARENT, 100)
        center.contentDescription = title
        val height = (resources.configuration.screenHeightDp * 0.32).toInt().coerceIn(224, 286)
            .coerceAtLeast((resources.configuration.fontScale * 168).toInt().coerceAtMost(300))
        val diameter = (height * 0.75).toInt()
        orb.addView(center, FrameLayout.LayoutParams(dp(diameter), dp(diameter), Gravity.CENTER))
        if (s.state != State.STOPPING) center.tap {
            center.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY)
            if (running || busy) FlyVpnService.stop(this) else begin()
        }
        content.put(orb, h = height)
        val hint = when {
            s.state == State.ERROR -> s.error.orEmpty()
            busy -> s.networkMessage ?: "正在关闭连接"
            running -> s.networkMessage?.takeIf { it.isNotBlank() } ?: "VPN 已建立 · 未命中规则的流量直连"
            !enabled -> "先添加订阅或导入本地 YAML"
            !hasTargets() -> "选择需要加速的应用或网站"
            else -> "仅加速所选目标 · 其他流量直连"
        }
        content.put(label(hint, 13, if (s.state == State.ERROR) low else muted).apply {
            gravity = Gravity.CENTER
            if (s.state == State.ERROR) tap { show(Page.LOGS) }
        })
        content.card(20) {
            val node = row()
            node.put(icon(R.drawable.ic_globe), 24, 24)
            node.put(column().apply {
                put(label(s.nodeName ?: "日本 · 自动选线", 16, paper, true).single())
                put(label(s.delayMs?.let { "延迟  $it ms" } ?: if (enabled) "连接时自动测速" else "尚未配置节点", 12, muted), top = 5)
                tap { show(Page.NODES) }
            }, 0, weight = 1f, start = 12)
            if (running) node.put(button("换节点") { FlyVpnService.change(this@MainActivity) }, WRAP, start = 8)
            else node.put(button("管理") { show(Page.NODES) }, WRAP, start = 8)
            put(node)
            divider()
            val plan = WebTargetStore.plan(this@MainActivity)
            val names = listOfNotNull(if (plan.profiles.any { it.common }) "常用服务" else null,
                if (plan.apps.isNotEmpty()) "${plan.apps.size} 个应用" else null) + plan.profiles.filterNot { it.common }.map { it.name }
            val summary = names.take(3).joinToString(" · ") + if (names.size > 3) " 等 ${names.size} 项" else ""
            put(row().apply {
                put(icon(R.drawable.ic_routes), 23, 23)
                put(label(summary.ifBlank { "选择分流目标" }, 14).single(), 0, weight = 1f, start = 13)
                put(icon(R.drawable.ic_chevron, muted), 18, 18)
                minimumHeight = dp(48)
                tap { show(Page.ROUTES) }
            }, top = 5)
            if (plan.apps.isEmpty() && plan.profiles.isNotEmpty() && plan.profiles.all { it.common }) {
                put(label("仅开启常用服务。游戏和平台需在「分流」中单独开启。", 13, muted).apply {
                    pad(0, 5)
                    tap { show(Page.ROUTES) }
                })
            }
            setPadding(dp(16), dp(14), dp(16), dp(7))
        }
        val applied = running && FlyVpnService.activeSignature == FlyVpnService.signature(this)
        val result = if (applied) webCheckPanel() else null
        traffic(false)
        if (applied) shortcuts()
        val update = refresh
        refresh = { stats ->
            update?.invoke(stats)
            result?.let {
                val summary = WebCheck.summary
                it.visibility = if (summary.isEmpty()) View.GONE else View.VISIBLE
                if (it.text.toString() != summary) it.text = summary
            }
            if (running && stats.since > 0) {
                val sec = (SystemClock.elapsedRealtime() - stats.since) / 1000
                clock.text = String.format(Locale.US, "%02d:%02d:%02d", sec / 3600, sec / 60 % 60, sec % 60)
            }
        }
    }

    private fun webCheckPanel(): TextView? {
        val plan = WebTargetStore.plan(this)
        val targets = plan.profiles.filter { it.launchUrl != null && it.domains.isNotEmpty() }
        if (plan.profiles.isEmpty()) return null
        val pkg = plan.browser
        if (pkg == null || pkg !in Runtime.getStatus().packages) {
            content.put(button("浏览器未接管 · 前往分流设置") { show(Page.ROUTES) }, top = 12)
            return null
        }
        val description = label("", 13, muted)
        val scope = if (pkg in plan.apps || plan.profiles.any { it.fullBrowser || (!it.common && pkg in it.packages) })
            "整浏览器 · 所有标签页" else "只加速匹配规则的网站"
        content.card(padding = 12) {
            item(displayName(pkg), scope, R.drawable.ic_globe,
                if (targets.isEmpty()) button("设置分流") { show(Page.ROUTES) } else button("网页检测") {
                    val names = targets.map { it.name } + "前往分流选择其他网站"
                    dialog().setTitle("用${displayName(pkg)}打开并检测")
                        .setItems(names.toTypedArray()) { _, index ->
                            val target = targets.getOrNull(index)
                            if (target == null) show(Page.ROUTES) else WebCheck.open(this@MainActivity, pkg, target)
                        }.show()
                })
            put(description, top = 8)
        }
        return description
    }

    private fun shortcuts() {
        val plan = WebTargetStore.plan(this)
        val apps = plan.apps + plan.profiles.filter { !it.common }.flatMap { it.packages }
        val links = plan.profiles.filterNot { it.common }.mapNotNull { p ->
            val url = p.launchUrl ?: return@mapNotNull null
            val browser = plan.browser ?: return@mapNotNull null
            p.name to Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url)).setPackage(browser)
        }
        val entries = apps.mapNotNull { pkg ->
            packageManager.getLaunchIntentForPackage(pkg)?.let { displayName(pkg) to it }
        } + links
        if (entries.isEmpty()) return
        content.caption("快速打开")
        val strip = row()
        entries.forEachIndexed { i, (name, intent) ->
            strip.put(button(name) {
                runCatching { startActivity(intent) }.onFailure { toast("无法打开，请检查应用是否已安装") }
            }, WRAP, start = if (i > 0) 8 else 0)
        }
        content.put(HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            addView(strip)
        }, top = 10)
    }

    private fun traffic(large: Boolean) {
        val chart = TrafficChart(this)
        val down = label("", 19, paper, true).single()
        val up = label("", 19, paper, true).single()
        content.card {
            put(row().apply {
                put(column().apply {
                    put(label("↓  下载", 13, mint, true))
                    put(down, top = 5)
                }, 0, weight = 1f)
                put(column().apply {
                    put(label("↑  上传", 13, blue, true))
                    put(up, top = 5)
                }, 0, weight = 1f)
                if (!large) put(icon(R.drawable.ic_chevron, muted), 18, 18)
            })
            put(chart, h = if (large) 104 else 48, top = 12)
            if (!large) tap { show(Page.STATS) }
        }
        refresh = {
            down.text = "${bytes(it.rate.down)}/s"
            up.text = "${bytes(it.rate.up)}/s"
            chart.values = it.history.map { sample -> sample.down to sample.up }
        }
    }

    private fun stats() {
        traffic(true)
        val labels = mutableListOf<TextView>()
        val bars = TrafficChart(this, true)
        val week = row()
        content.card {
            put(row().apply {
                put(label("用量统计", 15, paper, true), 0, weight = 1f)
                put(label("● 日本节点", 13, mint), 0, weight = 1.2f)
                put(label("● 直连", 13, blue), 0, weight = 1f)
            })
            listOf("本次", "今日", "本月").forEach { title ->
                divider()
                put(row().apply {
                    put(label(title, 14, muted), 0, weight = 1f)
                    listOf(1.2f, 1f).forEach { weight ->
                        val tv = label("", 14, paper, true)
                        labels.add(tv)
                        put(tv, 0, weight = weight)
                    }
                }, top = 12)
            }
        }
        content.card {
            put(label("近 7 天", 16, paper, true))
            put(bars, h = 130, top = 14)
            put(week, top = 7)
        }
        content.note("每 2 秒采样一次。仅统计经过 FLY 的连接，短连接可能漏计。实际扣量以订阅服务商为准。")
        val update = refresh
        var priorWeek: List<Pair<String, Bytes>>? = null
        refresh = updateStats@{ data ->
            update?.invoke(data)
            listOf(data.session, data.today, data.month).forEachIndexed { i, value ->
                labels[i*2].text = bytes(value.jp)
                labels[i*2+1].text = bytes(value.direct)
            }
            bars.values = data.week.map { (_, b) -> b.jp to b.direct }
            if (priorWeek == data.week) return@updateStats
            priorWeek = data.week
            week.removeAllViews()
            data.week.forEach { (date, amount) ->
                week.put(label(date.takeLast(5).replace('-', '/'), 11, muted).apply {
                    gravity = Gravity.CENTER
                    tap { toast("$date   日本 ${bytes(amount.jp)}   直连 ${bytes(amount.direct)}") }
                }, 0, weight = 1f)
            }
        }
    }
}
