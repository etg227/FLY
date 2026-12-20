package com.etg227.flyapp

import android.content.Context

object SelectedAppsStore {

    private const val PREF_NAME = "flyapp_preferences"
    private const val KEY_SELECTED_APPS = "selected_acceleration_apps"

    fun getSelectedPackages(context: Context): Set<String> {
        val prefs =
            context.getSharedPreferences(
                PREF_NAME,
                Context.MODE_PRIVATE
            )

        return prefs.getStringSet(
            KEY_SELECTED_APPS,
            emptySet()
        )?.toSet() ?: emptySet()
    }

    fun saveSelectedPackages(
        context: Context,
        packages: Set<String>
    ) {
        context.getSharedPreferences(
            PREF_NAME,
            Context.MODE_PRIVATE
        )
            .edit()
            .putStringSet(
                KEY_SELECTED_APPS,
                packages
            )
            .apply()
    }

    fun isSelected(
        context: Context,
        packageName: String
    ): Boolean {
        return getSelectedPackages(context)
            .contains(packageName)
    }
}