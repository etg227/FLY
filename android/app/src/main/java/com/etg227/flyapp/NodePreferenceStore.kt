package com.etg227.flyapp

import android.content.Context


object NodePreferenceStore {


    private const val PREFS =
        "fly_node_preferences"


    private const val KEY_LAST_NODE =
        "last_node"


    private const val KEY_STICKY_ENABLED =
        "sticky_enabled"


    private const val KEY_STICKY_MAX_DELAY =
        "sticky_max_delay_ms"


    /*
     * =========================================================
     * Last node
     * =========================================================
     */

    fun getLastNode(
        context: Context
    ): String? {

        return context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .getString(
                KEY_LAST_NODE,
                null
            )
            ?.trim()
            ?.takeIf {
                it.isNotBlank()
            }
    }


    fun rememberNode(
        context: Context,
        nodeName: String
    ) {

        context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .edit()
            .putString(
                KEY_LAST_NODE,
                nodeName
            )
            .apply()
    }


    /*
     * =========================================================
     * Sticky enable
     * =========================================================
     *
     * 默认开启。
     */

    fun isStickyEnabled(
        context: Context
    ): Boolean {

        return context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .getBoolean(
                KEY_STICKY_ENABLED,
                true
            )
    }


    fun setStickyEnabled(
        context: Context,
        enabled: Boolean
    ) {

        context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .edit()
            .putBoolean(
                KEY_STICKY_ENABLED,
                enabled
            )
            .apply()
    }


    /*
     * =========================================================
     * Sticky max delay
     * =========================================================
     *
     * 默认 1000 ms。
     */

    fun getStickyMaxDelayMs(
        context: Context
    ): Int {

        return context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .getInt(
                KEY_STICKY_MAX_DELAY,
                1000
            )
            .coerceIn(
                100,
                10_000
            )
    }


    fun setStickyMaxDelayMs(
        context: Context,
        value: Int
    ) {

        context
            .getSharedPreferences(
                PREFS,
                Context.MODE_PRIVATE
            )
            .edit()
            .putInt(
                KEY_STICKY_MAX_DELAY,
                value.coerceIn(
                    100,
                    10_000
                )
            )
            .apply()
    }
}