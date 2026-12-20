package com.etg227.flyapp

import android.graphics.drawable.Drawable

data class InstalledApp(
    val name: String,
    val packageName: String,
    val icon: Drawable,
    val isGame: Boolean,
    var selected: Boolean
)