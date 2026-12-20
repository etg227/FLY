package com.etg227.flyapp

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri

object BrowserResolver {
    private fun intent() = Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com/"))
        .addCategory(Intent.CATEGORY_BROWSABLE)

    fun browsers(context: Context): List<String> =
        context.packageManager.queryIntentActivities(intent(), PackageManager.MATCH_DEFAULT_ONLY)
            .map { it.activityInfo.packageName }
            .filterNot { it in setOf(context.packageName, "android", "com.android.intentresolver", "com.google.android.intentresolver") }
            .distinct()

    fun resolveBrowserPackage(context: Context): String? {
        val candidates = browsers(context)
        val preferred = context.getSharedPreferences("fly_browser", 0).getString("preferred_browser", null)
        val default = context.packageManager.resolveActivity(intent(), PackageManager.MATCH_DEFAULT_ONLY)
            ?.activityInfo?.packageName
        return listOfNotNull(preferred, default, "com.android.browser", "com.mi.globalbrowser", "com.android.chrome")
            .firstOrNull { it in candidates } ?: candidates.firstOrNull()
    }

    fun select(context: Context, pkg: String?) {
        context.getSharedPreferences("fly_browser", 0).edit().putString("preferred_browser", pkg).apply()
    }
}
