package com.etg227.flyapp

import io.github.oviron.libmihomo.Clash
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference


object CoreHealthProbe {


    data class Result(

        val healthy: Boolean,

        val reason: String? =
            null
    )


    /*
     * =========================================================
     * Core 本地健康检查
     * =========================================================
     *
     * 这里故意不访问：
     *
     * Google
     * 日本节点
     * DMM
     * GBF
     *
     * 因为网络断掉 ≠ Mihomo Core 崩溃。
     *
     * Core 健康检查只判断：
     *
     * 1. JNI library 仍然存在
     * 2. getTraffic() 仍然可调用
     * 3. invokeAction(getProxies) 能在规定时间内返回
     *
     * 这样 Wi-Fi / 5G 暂时断线不会被错误判断成
     * Core Crash。
     */
    fun check(
        timeoutMs: Long =
            2500L
    ): Result {

        /*
         * =============================
         * JNI
         * =============================
         */

        if (
            !Clash.isLoaded()
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Mihomo Native Core 已卸载"
            )
        }


        try {

            Clash.assertReady()

        } catch (
            e: Throwable
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Mihomo JNI 不可用：" +
                            safeMessage(
                                e
                            )
            )
        }


        /*
         * =============================
         * Traffic API
         * =============================
         */

        val trafficRaw =
            try {

                Clash.getTraffic()

            } catch (
                e: Throwable
            ) {

                return Result(

                    healthy =
                        false,

                    reason =
                        "Core Traffic API 异常：" +
                                safeMessage(
                                    e
                                )
                )
            }


        if (
            trafficRaw.isBlank()
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Core Traffic API 返回空数据"
            )
        }


        /*
         * 确认不是损坏的 JNI 字符串。
         */
        try {

            JSONObject(
                trafficRaw
            )

        } catch (
            _: Throwable
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Core Traffic API 返回无效数据"
            )
        }


        /*
         * =============================
         * Core Action API
         * =============================
         *
         * getProxies 是纯本地动作。
         *
         * 不需要外网。
         * 不需要节点真正能连接。
         *
         * 所以很适合用来判断：
         *
         * Mihomo runtime 是否仍然响应。
         */

        val latch =
            CountDownLatch(
                1
            )


        val callbackValue =
            AtomicReference<String?>(
                null
            )


        val callbackError =
            AtomicReference<Throwable?>(
                null
            )


        try {

            Clash.invokeAction(

                """
                {
                  "id": "fly-core-health",
                  "method": "getProxies",
                  "data": null
                }
                """.trimIndent()

            ) {
                    result ->

                try {

                    callbackValue.set(
                        result
                    )

                } catch (
                    e: Throwable
                ) {

                    callbackError.set(
                        e
                    )

                } finally {

                    latch.countDown()
                }
            }


        } catch (
            e: Throwable
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Core Action API 调用失败：" +
                            safeMessage(
                                e
                            )
            )
        }


        /*
         * Core 如果已经卡死，
         * callback 可能永远不会回来。
         */
        val completed =
            try {

                latch.await(
                    timeoutMs.coerceAtLeast(
                        500L
                    ),
                    TimeUnit.MILLISECONDS
                )

            } catch (
                _: InterruptedException
            ) {

                Thread
                    .currentThread()
                    .interrupt()


                false
            }


        if (
            !completed
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Mihomo Core 本地 API 超时"
            )
        }


        callbackError
            .get()
            ?.let {
                    error ->

                return Result(

                    healthy =
                        false,

                    reason =
                        "Core callback 异常：" +
                                safeMessage(
                                    error
                                )
                )
            }


        val raw =
            callbackValue
                .get()
                ?.trim()
                .orEmpty()


        if (
            raw.isBlank()
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Core Action API 返回空数据"
            )
        }


        /*
         * ActionResult:
         *
         * {
         *   id: ...
         *   method: ...
         *   data: ...
         *   code: 0
         * }
         */
        val root =
            try {

                JSONObject(
                    raw
                )

            } catch (
                _: Throwable
            ) {

                return Result(

                    healthy =
                        false,

                    reason =
                        "Core Action API 返回无效 JSON"
                )
            }


        val code =
            root.optInt(
                "code",
                Int.MIN_VALUE
            )


        if (
            code != 0
        ) {

            val data =
                root
                    .opt(
                        "data"
                    )
                    ?.toString()
                    ?.take(
                        200
                    )


            return Result(

                healthy =
                    false,

                reason =
                    if (
                        data.isNullOrBlank()
                    ) {

                        "Core Action API code=$code"

                    } else {

                        "Core Action API code=$code：$data"
                    }
            )
        }


        val data =
            root.opt(
                "data"
            )


        if (
            data == null ||
            data ==
            JSONObject.NULL
        ) {

            return Result(

                healthy =
                    false,

                reason =
                    "Core Proxy API 没有返回运行数据"
            )
        }


        return Result(

            healthy =
                true
        )
    }


    private fun safeMessage(
        throwable: Throwable
    ): String {

        return throwable
            .message
            ?.trim()
            ?.takeIf {
                it.isNotBlank()
            }
            ?.take(
                200
            )
            ?: throwable.javaClass
                .simpleName
    }
}