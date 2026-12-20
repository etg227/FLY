package com.etg227.flyapp

import android.content.Context

object CommonServicesStore {
    fun isEnabled(context: Context) = context.getSharedPreferences("fly_common_services", 0)
        .getBoolean("enabled", true)

    fun setEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences("fly_common_services", 0).edit().putBoolean("enabled", enabled).apply()
    }
}
