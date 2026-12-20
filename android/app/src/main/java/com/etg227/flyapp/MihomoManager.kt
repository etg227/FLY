package com.etg227.flyapp

import android.content.Context
import java.io.File

// Only the service's serial worker starts or stops the native singleton.
object MihomoManager {
    private var backend: NativeMihomoBackend? = null
    @Volatile private var ready = false
    fun isReady() = ready

    fun start(context: Context, yaml: String) {
        val core = NativeMihomoBackend(context)
        backend = core
        check(core.isAvailable()) { core.getLastLoadError() ?: "无法加载内核" }
        val home = File(context.filesDir, "mihomo")
        val file = File(home, "config.yaml")
        NodeSourceManager.replace(file, yaml.toByteArray())
        FlyLog.i("CORE", "正在启动 Mihomo ${core.version()}")
        core.load(home.absolutePath, file.absolutePath)
        ready = true
    }

    fun stop() {
        if (ready) runCatching { MihomoApi.stopLogs() }
        ready = false
        backend?.reset()
        backend = null
    }
}
