package com.etg227.flyapp

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import io.github.oviron.libmihomo.Clash
import java.net.InetSocketAddress
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import com.etg227.flyapp.VpnRuntimeManager as Runtime
import com.etg227.flyapp.VpnRuntimeManager.NetworkState as NetworkState
import com.etg227.flyapp.VpnRuntimeManager.State as State

class FlyVpnService : VpnService() {
    private val worker = Executors.newSingleThreadScheduledExecutor()
    private val monitor = Executors.newSingleThreadScheduledExecutor()
    private val manager by lazy { getSystemService(ConnectivityManager::class.java) }
    private val uidPackages = ConcurrentHashMap<Int, String>()
    private val dialFailures = DialFailures()
    private val closing = AtomicBoolean()
    private val protectWarning = AtomicBoolean()
    private val changing = AtomicBoolean()
    private val active = AtomicBoolean()
    private val validated = java.util.Collections.synchronizedSet(mutableSetOf<Network>())
    private var recovery: ScheduledFuture<*>? = null
    private var verification: ScheduledFuture<*>? = null
    private var previousNetworks: Set<Network>? = null
    private var failures = 0
    private var coreFailures = 0
    @Volatile private var startup: java.util.concurrent.Future<*>? = null
    @Volatile private var checking: java.util.concurrent.Future<*>? = null
    private lateinit var plan: RoutePlan

    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= 26) {
            val channel = NotificationChannel(CHANNEL, "加速状态与快捷操作", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            START -> if (active.compareAndSet(false, true)) {
                startForeground(ID, notification("正在检查订阅"))
                Runtime.publish(Runtime.Status(State.STARTING, networkMessage = "正在检查订阅"))
                startup = worker.submit { connect() }
            }
            SWITCH -> if (active.get()) switch(intent.getStringExtra("node")) else stopSelf()
            else -> close(null)
        }
        return START_NOT_STICKY
    }

    private fun progress(text: String) {
        check(!closing.get())
        Runtime.publish(Runtime.Status(State.STARTING, networkMessage = text))
        notifyStatus(text)
    }

    private fun connect() {
        try {
            check(prepare(this) == null) { "请先允许 FLY 建立 VPN 连接" }
            val startedWith = signature(this)
            plan = WebTargetStore.plan(this)
            val allowed = plan.allowedPackages.filter { pkg ->
                pkg != packageName && runCatching { packageManager.getApplicationInfo(pkg, 0).enabled }.getOrDefault(false)
            }
            check(allowed.isNotEmpty()) { "请先选择应用或安装可用的浏览器" }
            val web = plan.profiles.filterNot { it.common }
            val browser = plan.browser?.takeIf { it in allowed }
            FlyLog.i("ROUTE", "浏览器=${browser ?: "未接管"} · " +
                "内置规则=${web.filter { it.builtin }.joinToString { it.id }.ifEmpty { "无" }} · " +
                "常用服务=${plan.profiles.any { it.common }} · 自定义=${web.count { !it.builtin }}")
            if (web.any { it.fullBrowser } && browser == null) error("所选浏览器不可用，请重新选择")
            val yaml = MihomoConfigBuilder.build(this, plan)
            progress("正在载入分流规则")
            MihomoManager.start(this, yaml)
            check(!closing.get())
            MihomoApi.startLogs { line ->
                FlyLog.w("MIHOMO", line)
                if ("TUN start failed" in line) close("系统无法建立 VPN 通道")
                if (dialFailures.feed(line, SystemClock.elapsedRealtime()) && Runtime.isRunning()) switch(urgent = true)
            }
            progress("正在检测日本节点")
            val selected = NodeHealthManager.choose(this, plan, cancelled = closing::get)
            progress("正在建立 VPN 通道")
            establishTunnel(allowed)
            check(CoreHealthProbe.check().healthy) { "内核无响应" }
            check(!closing.get())
            Usage.begin()
            activeSignature = startedWith
            Runtime.publish(Runtime.Status(State.RUNNING, allowed, selected.name, selected.delay))
            updateNotification()
            manager.registerNetworkCallback(NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN).build(), callback)
            scheduleRecovery()
            verification = worker.scheduleWithFixedDelay({ verify(false) }, 60, 60, TimeUnit.SECONDS)
            monitor.scheduleWithFixedDelay({
                runCatching { Usage.sample() }.onFailure {
                    if (!closing.get()) FlyLog.w("USAGE", "本次采样失败")
                }
            }, 0, 2, TimeUnit.SECONDS)
            monitor.scheduleWithFixedDelay({
                if (!closing.get()) {
                    val healthy = runCatching { CoreHealthProbe.check().healthy }.getOrDefault(false)
                    coreFailures = if (healthy) 0 else coreFailures + 1
                    if (coreFailures >= 2) close("内核连续无响应，已停止加速")
                }
            }, 5, 5, TimeUnit.SECONDS)
        } catch (e: Throwable) {
            if (!closing.get()) close(FlyLog.sanitize(e.message ?: "启动失败").take(220))
        }
    }

    private fun establishTunnel(allowed: List<String>) {
        val stack = TunnelSettings.stack(this)
        val builder = Builder().setSession(getString(R.string.app_name)).setMtu(1400).setBlocking(false)
            .addAddress("172.19.0.1", 30).addRoute("0.0.0.0", 0).addDnsServer("172.19.0.2")
            .addAddress("fdfe:dcba:9876::1", 126).addRoute("::", 0).addDnsServer("fdfe:dcba:9876::2")
            .setConfigureIntent(openApp())
        if (Build.VERSION.SDK_INT >= 29) builder.setMetered(false)
        // Abort if a selected package disappears. An empty allowlist captures the entire phone.
        allowed.forEach { builder.addAllowedApplication(it) }
        val fd = checkNotNull(builder.establish()) { "VPN 授权已撤销" }.detachFd()
        // The Android bridge starts the TUN separately. An unspecified address
        // here is Mihomo's any:53 for both UDP and TCP inside the VPN allowlist.
        val dns = if (plan.profiles.any { it.domains.isNotEmpty() || it.keywords.isNotEmpty() })
            "0.0.0.0" else "172.19.0.2,fdfe:dcba:9876::2"
        try {
            Clash.startTUN(fd, ::protectSocket, ::resolve, "FLY", stack,
                "172.19.0.1/30,fdfe:dcba:9876::1/126", dns, 1400)
        } catch (t: Throwable) {
            runCatching { ParcelFileDescriptor.adoptFd(fd).close() }
            throw t
        }
        FlyLog.i("TUN", "已请求启动 · stack=$stack · MTU=1400 · 直连 DNS=内置 DoH · 接管应用数=${allowed.size}")
    }

    private fun protectSocket(fd: Int) {
        if (!runCatching { protect(fd) }.getOrDefault(false) && !closing.get() &&
            protectWarning.compareAndSet(false, true)) {
            FlyLog.w("TUN", "系统未能将出站连接排除在 VPN 外，请检查 VPN 授权")
        }
    }

    private fun resolve(protocol: Int, source: String, target: String, uid: Int): String {
        fun socket(s: String) = InetSocketAddress(s.substringBeforeLast(':').removeSurrounding("[", "]"),
            s.substringAfterLast(':').toInt())
        val id = if (Build.VERSION.SDK_INT >= 29) runCatching {
            manager.getConnectionOwnerUid(protocol, socket(source), socket(target))
        }.getOrDefault(uid) else uid
        val pkg = if (id < 0) "" else uidPackages[id] ?: runCatching {
            packageManager.getPackagesForUid(id)?.firstOrNull()
        }.getOrNull()?.also { uidPackages[id] = it }.orEmpty()
        WebCheck.recordOwner(protocol, pkg)
        return if (id < 0) "" else "$id\n$pkg"
    }

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onCapabilitiesChanged(n: Network, caps: NetworkCapabilities) {
            val changed = if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED))
                validated.add(n) else validated.remove(n)
            if (changed) scheduleRecovery()
        }
        override fun onLost(n: Network) {
            if (validated.remove(n)) scheduleRecovery()
        }
    }

    @Synchronized private fun scheduleRecovery(delay: Long = 1500) {
        if (closing.get()) return
        recovery?.cancel(false)
        recovery = worker.schedule({ verify(true) }, delay, TimeUnit.MILLISECONDS)
    }

    private fun state(network: NetworkState, message: String) {
        if (closing.get()) return
        Runtime.updateNetworkState(network, message)
        updateNotification()
    }

    private fun verify(recovering: Boolean) {
        if (closing.get() || !Runtime.isRunning()) return
        if (validated.isEmpty()) {
            previousNetworks = emptySet()
            failures = 0
            state(NetworkState.WAITING_NETWORK, "等待网络恢复，VPN 保持中")
            return
        }
        val networks = synchronized(validated) { validated.toSet() }
        val old = previousNetworks
        previousNetworks = networks
        if (recovering && Runtime.getStatus().networkState == NetworkState.ONLINE &&
            (old == null || networks == old)) return
        if (recovering) state(NetworkState.RECOVERING, "正在检查网络")
        val current = Runtime.getStatus().nodeName ?: return
        try {
            val probe = NodeHealthManager.measure(plan, current, MihomoApi::test)
            if (closing.get()) return
            failures = 0
            Runtime.updateNode(current, probe.delay)
            state(NetworkState.ONLINE, "")
        } catch (_: Exception) {
            failures++
            if (!recovering && failures < 3) return
            switch(recoveryMode = true)
        }
    }

    private fun switch(name: String? = null, urgent: Boolean = false, recoveryMode: Boolean = false) {
        if (closing.get() || !Runtime.isRunning() || !changing.compareAndSet(false, true)) return
        val unavailable = Runtime.getStatus().networkState == NetworkState.NODE_UNAVAILABLE
        checking = worker.submit {
            try {
                if (validated.isEmpty()) {
                    state(NetworkState.WAITING_NETWORK, "等待网络恢复，VPN 保持中")
                    return@submit
                }
                val current = Runtime.getStatus().nodeName
                state(NetworkState.RECOVERING, "正在选择其他日本节点")
                val next = NodeHealthManager.choose(this, plan, current, name, closing::get)
                if (closing.get()) return@submit
                failures = 0
                Runtime.updateNode(next.name, next.delay)
                state(NetworkState.ONLINE, "已切换节点")
            } catch (_: Exception) {
                if (closing.get()) return@submit
                when {
                    urgent -> close("连接连续失败且无备用节点，已停止加速")
                    recoveryMode || unavailable -> {
                        state(NetworkState.NODE_UNAVAILABLE, "没有可用节点，10 秒后重试")
                        scheduleRecovery(10_000)
                    }
                    else -> state(NetworkState.ONLINE, "未找到可用替代节点，已保留原线路")
                }
            } finally {
                changing.set(false)
            }
        }
    }

    private fun close(error: String?) {
        if (!closing.compareAndSet(false, true)) return
        WebCheck.clear()
        Runtime.publish(Runtime.getStatus().copy(state = State.STOPPING))
        startup?.cancel(true)
        checking?.cancel(true)
        verification?.cancel(true)
        recovery?.cancel(true)
        monitor.shutdownNow()
        worker.execute {
            runCatching { manager.unregisterNetworkCallback(callback) }
            runCatching { MihomoManager.stop() }
            Usage.end()
            activeSignature = null
            androidx.core.app.ServiceCompat.stopForeground(this, androidx.core.app.ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf()
            Runtime.publish(if (error == null) Runtime.Status() else Runtime.Status(State.ERROR, error = error))
            worker.shutdownNow()
        }
    }

    override fun onRevoke() { close("VPN 授权已被撤销") }
    override fun onDestroy() {
        close(null)
        super.onDestroy()
    }

    private fun openApp() = PendingIntent.getActivity(this, 100,
        Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun action(action: String, code: Int) = PendingIntent.getService(this, code,
        Intent(this, FlyVpnService::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE)

    private fun notification(text: String) = NotificationCompat.Builder(this, CHANNEL)
        .setSmallIcon(R.drawable.ic_fly).setContentTitle(if (Runtime.isRunning()) "FLY · 选择性分流" else "FLY")
        .setContentText(text).setContentIntent(openApp()).setOnlyAlertOnce(true).setOngoing(true)
        .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
        .setCategory(NotificationCompat.CATEGORY_SERVICE)
        .apply { if (Runtime.isRunning()) addAction(R.drawable.ic_swap, "换节点", action(SWITCH, 102)) }
        .addAction(R.drawable.ic_stop, "停止加速", action(STOP, 101)).build()

    private fun updateNotification() {
        val s = Runtime.getStatus()
        notifyStatus(if (s.networkState == NetworkState.ONLINE) "${s.nodeName}  ·  ${s.delayMs} ms"
            else s.networkMessage.orEmpty())
    }

    private fun notifyStatus(text: String) {
        if (!closing.get()) runCatching { getSystemService(NotificationManager::class.java).notify(ID, notification(text)) }
    }

    companion object {
        private const val START = "fly.start"
        private const val STOP = "fly.stop"
        private const val SWITCH = "fly.switch"
        private const val CHANNEL = "fly_vpn"
        private const val ID = 227
        @Volatile var activeSignature: Int? = null
            private set

        fun signature(c: Context) = listOf(WebTargetStore.plan(c), NodeSourceManager.getSubscriptions(c),
            NodeSourceManager.local(c).lastModified()).hashCode()

        fun start(c: Context) {
            ContextCompat.startForegroundService(c, Intent(c, FlyVpnService::class.java).setAction(START))
        }

        fun stop(c: Context) { c.startService(Intent(c, FlyVpnService::class.java).setAction(STOP)) }

        fun change(c: Context, name: String? = null) {
            c.startService(Intent(c, FlyVpnService::class.java).setAction(SWITCH).putExtra("node", name))
        }
    }
}
