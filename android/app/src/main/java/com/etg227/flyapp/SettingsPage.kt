package com.etg227.flyapp

import android.app.StatusBarManager
import android.content.ComponentName
import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.widget.EditText
import androidx.appcompat.app.AlertDialog
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.FileProvider
import java.io.File

fun MainActivity.settings() {
    val host = this
    val sticky = NodePreferenceStore.isStickyEnabled(this)
    content.caption("选线策略")
    content.card {
        item("优先沿用上次节点", "测速通过且延迟不超过阈值时，保持出口稳定。", end = switch(sticky)) {
            NodePreferenceStore.setStickyEnabled(host, !sticky)
            show()
        }
        if (sticky) {
            divider()
            item("延迟阈值", "${NodePreferenceStore.getStickyMaxDelayMs(host)} ms", R.drawable.ic_speed) { editThreshold() }
        }
    }
    content.caption("网络兼容性")
    val systemStack = TunnelSettings.stack(host) == "system"
    content.card {
        item("使用系统协议栈", if (systemStack) "当前为 System，关闭后使用 gVisor" else "当前为 gVisor，网页异常时可切换对照",
            end = switch(systemStack)) {
            if (VpnRuntimeManager.getStatus().state in setOf(VpnRuntimeManager.State.STOPPED, VpnRuntimeManager.State.ERROR)) {
                TunnelSettings.useSystemStack(host, !systemStack)
                show()
            } else toast("请先停止加速，再切换协议栈")
        }
    }
    val miui = listOf(Build.MANUFACTURER, Build.BRAND).any {
        it.lowercase() in setOf("xiaomi", "redmi", "poco")
    }
    content.caption(if (miui) "系统设置 · 澎湃 OS / MIUI" else "系统与后台运行")
    val allowed = NotificationManagerCompat.from(this).areNotificationsEnabled()
    val unrestricted = getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
    content.card {
        item("状态通知", if (allowed) "已允许 · 可在通知栏换线和停止" else "未开启 · 点按前往通知设置") {
            systemPage(if (Build.VERSION.SDK_INT >= 26) Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName) else details())
        }
        divider()
        item("后台省电策略", if (unrestricted) "系统电池优化已豁免" else if (miui) "若锁屏后掉线，可为 FLY 选择「无限制」" else "若锁屏后断开，可在电池设置中允许后台运行") {
            systemPage(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
        if (miui) {
            divider()
            item("后台自启动", "在应用设置的权限管理中找到 FLY，按需开启。") {
                systemPage(Intent().setClassName("com.miui.securitycenter",
                    "com.miui.permcenter.autostart.AutoStartManagementActivity"))
            }
        }
        if (Build.VERSION.SDK_INT >= 24) {
            divider()
            item(if (miui) "控制中心快捷开关" else "快捷设置磁贴", "可在编辑快捷开关时添加「FLY 加速」") {
                if (Build.VERSION.SDK_INT >= 33) {
                    runCatching {
                        getSystemService(StatusBarManager::class.java).requestAddTileService(
                            ComponentName(host, FlyTileService::class.java), "FLY 加速",
                            Icon.createWithResource(host, R.drawable.ic_fly), mainExecutor
                        ) { result ->
                            toast(when (result) {
                                StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED -> "已添加快捷开关"
                                StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED -> "已添加"
                                else -> "可在快捷设置的编辑菜单中手动添加"
                            })
                        }
                    }.onFailure { toast("请在快捷设置的编辑菜单中添加") }
                } else toast("请下拉快捷设置，点编辑后添加 FLY 加速")
            }
        }
        divider()
        item("应用详情", "查看 FLY 的权限与后台设置") { systemPage(details()) }
    }
    content.note("各机型菜单可能不同。调低后台限制可能增加耗电。")
    content.caption("维护与诊断")
    content.card {
        item("诊断日志", "查看、清空或分享脱敏日志", R.drawable.ic_log) { show(Page.LOGS) }
        divider()
        val version = packageManager.getPackageInfo(packageName, 0).versionName
        item("检查 Android 更新", "FLY $version · libmihomo-android v0.3.3", R.drawable.ic_refresh) { updates.checkRelease() }
        divider()
        item("开源许可", "FLY · Mihomo · libmihomo-android") {
            dialog().setTitle("开源许可").setMessage(assets.open("FLY-LICENSE.txt").bufferedReader().use { it.readText() } +
                "\n\nMihomo / libmihomo-android · GPL-3.0")
                .setPositiveButton("关闭", null)
                .setNeutralButton("内核源码") { _, _ -> systemPage(Intent(Intent.ACTION_VIEW,
                    Uri.parse("https://github.com/oviron/libmihomo-android/tree/v0.3.3"))) }.show()
        }
    }
}

private fun MainActivity.details() = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))

private fun MainActivity.systemPage(intent: Intent) {
    runCatching { startActivity(intent) }.onFailure {
        toast("当前系统未提供此入口，请在应用详情中查看")
        runCatching { startActivity(details()) }
    }
}

private fun MainActivity.editThreshold() {
    val edit = EditText(this).apply {
        inputType = InputType.TYPE_CLASS_NUMBER
        setText(NodePreferenceStore.getStickyMaxDelayMs(this@editThreshold).toString())
        selectAll()
    }
    val box = column().apply { pad(24, 4); put(edit) }
    val dlg = dialog().setTitle("延迟阈值（毫秒）").setMessage("100 至 10000，默认 1000")
        .setView(box).setNegativeButton("取消", null).setPositiveButton("保存", null).show()
    dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
        val ms = edit.text.toString().toIntOrNull()
        if (ms == null || ms !in 100..10000) edit.error = "请输入 100 至 10000"
        else {
            NodePreferenceStore.setStickyMaxDelayMs(this, ms)
            dlg.dismiss()
            show()
        }
    }
}

fun MainActivity.logs() {
    content.put(row().apply {
        put(button("刷新") { show() }, 0, weight = 1f)
        put(button("分享") {
            confirm("分享诊断日志？", "会包含运行时间、节点名称和部分网络信息，订阅密钥已做脱敏。请仅分享给信任的人。", "继续") { shareLogs() }
        }, 0, weight = 1f, start = 10)
        put(button("清空") {
            confirm("清空日志？", "当前和上一次的日志文件都会被清空。", "清空") {
                FlyLog.clear()
                show()
            }
        }.apply { setTextColor(low) }, 0, weight = 1f, start = 10)
    }, top = 8)
    content.note("显示最近 64 KB，分享时包含轮转备份。")
    val output = label("读取中…", 12, muted).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
    content.card { put(output) }
    background({ FlyLog.readTail(64 * 1024) }) { output.text = it.ifBlank { "暂无日志" } }
}

private fun MainActivity.shareLogs() {
    background({
        val file = File(cacheDir, "diagnostics/FLY.log")
        file.parentFile?.mkdirs()
        file.bufferedWriter().use { writer ->
            listOfNotNull(FlyLog.getBackupFile(), FlyLog.getLogFile()).filter { it.exists() }.forEach { log ->
                log.forEachLine { writer.appendLine(FlyLog.sanitize(it)) }
            }
        }
        FileProvider.getUriForFile(this, "$packageName.fileprovider", file)
    }) { uri ->
        val intent = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        startActivity(Intent.createChooser(intent, "分享诊断日志"))
    }
}
