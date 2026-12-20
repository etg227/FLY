package com.etg227.flyapp

import android.content.Context
import android.os.Handler
import android.os.Looper
import java.util.concurrent.CopyOnWriteArraySet


object VpnRuntimeManager {


    enum class State {

        STOPPED,
        STARTING,
        RUNNING,
        STOPPING,
        ERROR
    }


    enum class NetworkState {

        ONLINE,

        WAITING_NETWORK,

        RECOVERING,

        NODE_UNAVAILABLE
    }


    data class Status(

        val state: State =
            State.STOPPED,

        val packages: List<String> =
            emptyList(),

        val nodeName: String? =
            null,

        val delayMs: Int? =
            null,

        val error: String? =
            null,

        val networkState: NetworkState =
            NetworkState.ONLINE,

        val networkMessage: String? =
            null
    )


    interface Listener {

        fun onVpnStatusChanged(
            status: Status
        )
    }


    private val listeners =
        CopyOnWriteArraySet<Listener>()


    private val mainHandler =
        Handler(
            Looper.getMainLooper()
        )


    @Volatile
    private var currentStatus =
        Status()


    /*
     * =========================================================
     * Init
     * =========================================================
     */

    fun init(
        context: Context
    ) {

        FlyLog.init(
            context
        )
    }


    /*
     * =========================================================
     * Listener
     * =========================================================
     */

    fun addListener(
        listener: Listener
    ) {

        listeners.add(
            listener
        )
    }


    fun removeListener(
        listener: Listener
    ) {

        listeners.remove(
            listener
        )
    }


    /*
     * =========================================================
     * State
     * =========================================================
     */

    fun getStatus():
            Status {

        return currentStatus
    }


    fun isRunning():
            Boolean {

        return currentStatus.state ==
                State.RUNNING
    }


    fun isStarting():
            Boolean {

        return currentStatus.state ==
                State.STARTING
    }


    /*
     * =========================================================
     * Publish
     * =========================================================
     */

    fun publish(
        status: Status
    ) {

        val previous =
            currentStatus


        currentStatus =
            status


        logStatusChange(
            previous =
                previous,

            current =
                status
        )


        mainHandler.post {

            listeners.forEach {
                    listener ->


                runCatching {

                    listener.onVpnStatusChanged(
                        status
                    )
                }
            }
        }
    }


    /*
     * =========================================================
     * Node
     * =========================================================
     */

    fun updateNode(
        nodeName: String,
        delayMs: Int
    ) {

        val previous =
            currentStatus


        val updated =
            previous.copy(

                nodeName =
                    nodeName,

                delayMs =
                    delayMs
            )


        publish(
            updated
        )
    }


    /*
     * =========================================================
     * Network State
     * =========================================================
     */

    fun updateNetworkState(
        networkState: NetworkState,
        message: String? =
            null
    ) {

        val updated =
            currentStatus.copy(

                networkState =
                    networkState,

                networkMessage =
                    message
            )


        publish(
            updated
        )
    }


    /*
     * =========================================================
     * Persistent Diagnostics
     * =========================================================
     */

    private fun logStatusChange(
        previous: Status,
        current: Status
    ) {

        /*
         * VPN 主状态变化。
         */
        if (
            previous.state !=
            current.state
        ) {

            val message =
                "VPN ${previous.state} -> ${current.state}"


            when (
                current.state
            ) {

                State.ERROR ->

                    FlyLog.e(
                        "VPN",
                        message
                    )


                State.STOPPING ->

                    FlyLog.i(
                        "VPN",
                        message
                    )


                else ->

                    FlyLog.i(
                        "VPN",
                        message
                    )
            }
        }


        /*
         * 网络状态变化。
         */
        if (
            previous.networkState !=
            current.networkState
        ) {

            val suffix =
                current.networkMessage
                    ?.takeIf {
                        it.isNotBlank()
                    }
                    ?.let {
                        "：$it"
                    }
                    ?: ""


            when (
                current.networkState
            ) {

                NetworkState.ONLINE ->

                    FlyLog.i(
                        "NETWORK",
                        "网络状态 -> ONLINE$suffix"
                    )


                NetworkState.RECOVERING ->

                    FlyLog.i(
                        "NETWORK",
                        "网络状态 -> RECOVERING$suffix"
                    )


                NetworkState.WAITING_NETWORK ->

                    FlyLog.w(
                        "NETWORK",
                        "网络状态 -> WAITING_NETWORK$suffix"
                    )


                NetworkState.NODE_UNAVAILABLE ->

                    FlyLog.w(
                        "NETWORK",
                        "网络状态 -> NODE_UNAVAILABLE$suffix"
                    )
            }
        }


        /*
         * 真正发生节点切换才记录。
         *
         * 延迟每分钟变化不会刷爆日志。
         */
        if (
            !current.nodeName.isNullOrBlank() &&
            previous.nodeName !=
            current.nodeName
        ) {

            FlyLog.i(
                "NODE",
                "当前节点 -> ${current.nodeName}" +
                        (
                                current.delayMs
                                    ?.let {
                                        " (${it} ms)"
                                    }
                                    ?: ""
                                )
            )
        }


        /*
         * 新 Error。
         */
        if (
            !current.error.isNullOrBlank() &&
            previous.error !=
            current.error
        ) {

            FlyLog.e(
                "VPN",
                current.error
            )
        }
    }
}