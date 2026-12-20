package com.etg227.flyapp

import android.app.Application

class FlyApp : Application() {
    override fun onCreate() {
        super.onCreate()
        FlyLog.init(this)
        WebTargetStore.init(this)
        Usage.init(this)
    }
}
