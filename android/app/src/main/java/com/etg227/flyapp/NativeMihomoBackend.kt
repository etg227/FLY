package com.etg227.flyapp

import android.content.Context
import android.os.Build
import io.github.oviron.libmihomo.Clash
import org.json.JSONObject
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

class NativeMihomoBackend(
    context: Context
) : MihomoCoreBackend {

    private val appContext =
        context.applicationContext

    @Volatile
    private var loadAttempted =
        false

    @Volatile
    private var lastLoadError:
            String? = null


    companion object {

        /*
         * 当前 AAR：
         *
         * libmihomo-android v0.3.3
         * bundled mihomo v1.19.30
         */
        private const val CORE_VERSION =
            "v1.19.30"
    }


    /*
     * =============================
     * Native Library Loading
     * =============================
     */

    @Synchronized
    private fun ensureNativeLoaded() {

        /*
         * 已经成功加载过就不用重复 load。
         */
        if (
            loadAttempted &&
            Clash.isLoaded()
        ) {
            return
        }


        loadAttempted =
            true


        /*
         * Android 会把 AAR 中的：
         *
         * libclash.so
         * libmihomo-jni.so
         *
         * 放进 nativeLibraryDir。
         */
        Clash.load(
            appContext
                .applicationInfo
                .nativeLibraryDir
        )


        /*
         * Clash.load() 内部不会直接把异常抛出来，
         * 所以必须调用 assertReady()
         * 获取真正的错误原因。
         */
        Clash.assertReady()


        /*
         * 确认 Kotlin facade
         * 和 native bridge ABI 一致。
         */
        val bridgeAbi =
            Clash.bridgeABI()


        if (
            bridgeAbi !=
            Clash.EXPECTED_BRIDGE_ABI
        ) {

            throw IllegalStateException(
                "Mihomo Bridge ABI 不匹配：" +
                        "$bridgeAbi / " +
                        "${Clash.EXPECTED_BRIDGE_ABI}"
            )
        }
    }


    /*
     * =============================
     * Diagnostics
     * =============================
     */

    override fun isAvailable(): Boolean {

        return try {

            ensureNativeLoaded()

            lastLoadError =
                null

            Clash.isLoaded()

        } catch (
            e: Throwable
        ) {

            lastLoadError =
                buildDetailedError(
                    e
                )

            false
        }
    }


    fun getLastLoadError():
            String? {

        return lastLoadError
    }


    private fun buildDetailedError(
        throwable: Throwable
    ): String {

        return buildString {

            append(
                throwable
                    .javaClass
                    .simpleName
            )


            val message =
                throwable
                    .message
                    ?.trim()


            if (
                !message.isNullOrBlank()
            ) {

                append(": ")
                append(message)
            }


            var cause =
                throwable.cause

            var depth =
                0


            while (
                cause != null &&
                depth < 3
            ) {

                val causeMessage =
                    cause.message
                        ?.trim()


                if (
                    !causeMessage.isNullOrBlank() &&
                    causeMessage != message
                ) {

                    append("\nCause: ")

                    append(
                        cause.javaClass
                            .simpleName
                    )

                    append(": ")

                    append(
                        causeMessage
                    )
                }


                cause =
                    cause.cause

                depth++
            }
        }
    }


    /*
     * =============================
     * Version
     * =============================
     */

    override fun version():
            String? {

        return try {

            ensureNativeLoaded()


            "$CORE_VERSION / Bridge ABI ${Clash.bridgeABI()}"

        } catch (
            e: Throwable
        ) {

            lastLoadError =
                buildDetailedError(
                    e
                )

            null
        }
    }


    /*
     * =============================
     * Core Setup
     * =============================
     */

    override fun load(
        homeDir: String,
        configPath: String
    ) {

        /*
         * 必须先确认 .so 已经真正加载。
         */
        ensureNativeLoaded()


        val home =
            File(
                homeDir
            )


        val config =
            File(
                configPath
            )


        if (
            !home.exists()
        ) {

            throw IllegalStateException(
                "Mihomo Home 不存在：$homeDir"
            )
        }


        if (
            !config.exists()
        ) {

            throw IllegalStateException(
                "config.yaml 不存在：$configPath"
            )
        }


        /*
         * libmihomo v0.3.3
         * 会固定从：
         *
         * <home-dir>/config.yaml
         *
         * 加载配置。
         */
        val expectedConfig =
            File(
                home,
                "config.yaml"
            )


        if (
            config.canonicalPath !=
            expectedConfig.canonicalPath
        ) {

            throw IllegalStateException(
                "Mihomo 配置必须位于：" +
                        expectedConfig.absolutePath
            )
        }


        /*
         * quickSetup 是异步回调，
         * MihomoManager 本身已经在后台线程，
         * 所以这里可以等待结果。
         */
        val latch =
            CountDownLatch(
                1
            )


        val callbackResult =
            AtomicReference<String?>(
                null
            )


        /*
         * libmihomo 的实际 InitParams：
         *
         * {
         *   "home-dir": "...",
         *   "version": Android SDK
         * }
         */
        val initParams =
            JSONObject()
                .put(
                    "home-dir",
                    home.absolutePath
                )
                .put(
                    "version",
                    Build.VERSION.SDK_INT
                )
                .toString()


        /*
         * SetupParams 当前只需要：
         *
         * selected-map
         */
        val setupParams =
            JSONObject()
                .put(
                    "selected-map",
                    JSONObject()
                )
                .toString()


        Clash.quickSetup(
            initParams,
            setupParams
        ) { result: String? ->

            callbackResult.set(
                result
            )

            latch.countDown()
        }


        /*
         * 防止 JNI / Core 卡死导致无限等待。
         */
        val completed =
            latch.await(
                20,
                TimeUnit.SECONDS
            )


        if (!completed) {

            throw IllegalStateException(
                "Mihomo Core 初始化超时"
            )
        }


        val error =
            callbackResult.get()


        /*
         * quickSetup：
         *
         * "" / null = 成功
         * 非空字符串 = 错误
         */
        if (
            !error.isNullOrBlank()
        ) {

            throw IllegalStateException(
                "Mihomo Core 配置加载失败：$error"
            )
        }


        /*
         * 如果之前 stop() suspend 过，
         * 现在恢复。
         */
        Clash.suspended(
            false
        )


        lastLoadError =
            null
    }


    /*
     * =============================
     * Stop / Cleanup
     * =============================
     */

    override fun reset() {

        if (
            !Clash.isLoaded()
        ) {

            return
        }


        /*
         * 当前还没有启动 TUN，
         * 但 stopTun() 本身可以安全调用。
         */
        runCatching {

            Clash.stopTun()
        }


        /*
         * setEventListener 有两个 overload，
         * 必须指定参数名，否则 null 会产生歧义。
         */
        runCatching {

            Clash.setEventListener(
                onResult = null
            )
        }


        /*
         * 暂停 Core 的空闲资源。
         */
        runCatching {

            Clash.suspended(
                true
            )
        }


        /*
         * 请求 Go runtime 回收资源。
         */
        runCatching {

            Clash.forceGC()
        }
    }
}