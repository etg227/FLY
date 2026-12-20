package com.etg227.flyapp

import android.app.PendingIntent
import android.content.Intent
import android.net.VpnService
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

class FlyTileService : TileService(), VpnRuntimeManager.Listener {
    override fun onStartListening() {
        super.onStartListening()
        VpnRuntimeManager.addListener(this)
        onVpnStatusChanged(VpnRuntimeManager.getStatus())
    }

    override fun onStopListening() {
        VpnRuntimeManager.removeListener(this)
        super.onStopListening()
    }

    override fun onVpnStatusChanged(status: VpnRuntimeManager.Status) {
        val tile = qsTile ?: return
        tile.state = when (status.state) {
            VpnRuntimeManager.State.RUNNING, VpnRuntimeManager.State.STARTING -> Tile.STATE_ACTIVE
            VpnRuntimeManager.State.STOPPING -> Tile.STATE_UNAVAILABLE
            else -> Tile.STATE_INACTIVE
        }
        if (Build.VERSION.SDK_INT >= 29) tile.subtitle = when (status.state) {
            VpnRuntimeManager.State.ERROR -> "连接失败"
            VpnRuntimeManager.State.RUNNING -> "已开启"
            VpnRuntimeManager.State.STARTING -> "连接中"
            else -> "已关闭"
        }
        tile.updateTile()
    }

    override fun onClick() {
        super.onClick()
        if (isLocked) unlockAndRun { toggle() } else toggle()
    }

    private fun toggle() {
        if (VpnRuntimeManager.isRunning() || VpnRuntimeManager.isStarting()) {
            FlyVpnService.stop(this)
            return
        }
        val sources = NodeSourceManager.getSubscriptions(this).isNotEmpty() || NodeSourceManager.local(this).exists()
        val plan = WebTargetStore.plan(this)
        if (sources && plan.allowedPackages.isNotEmpty() && VpnService.prepare(this) == null &&
            runCatching { FlyVpnService.start(this) }.isSuccess) return
        val open = Intent(this, MainActivity::class.java).setAction("fly.tile")
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(
            PendingIntent.getActivity(this, 5, open, PendingIntent.FLAG_IMMUTABLE))
        else @Suppress("DEPRECATION") startActivityAndCollapse(open)
    }
}
