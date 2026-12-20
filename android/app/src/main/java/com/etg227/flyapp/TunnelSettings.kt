package com.etg227.flyapp

import android.content.Context

object TunnelSettings {
    private fun prefs(context: Context) = context.getSharedPreferences("tunnel", Context.MODE_PRIVATE)

    fun stack(context: Context): String =
        if (prefs(context).getBoolean("useSystemStack", false)) "system" else "gvisor"

    fun useSystemStack(context: Context, enabled: Boolean) {
        prefs(context).edit().putBoolean("useSystemStack", enabled).apply()
    }
}
