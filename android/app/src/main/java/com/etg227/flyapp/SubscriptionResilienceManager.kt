package com.etg227.flyapp

import android.content.Context
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

object SubscriptionResilienceManager {
    fun refresh(context: Context, subscriptions: List<FlySubscription> = NodeSourceManager.getSubscriptions(context)):
        List<SubscriptionRefreshResult> {
        if (subscriptions.isEmpty()) return emptyList()
        val pool = Executors.newFixedThreadPool(minOf(4, subscriptions.size))
        return try {
            val tasks = subscriptions.map { sub ->
                java.util.concurrent.Callable { NodeSourceManager.refreshSubscription(context, sub) }
            }
            pool.invokeAll(tasks, 32, TimeUnit.SECONDS).mapIndexed { i, future ->
                val result = runCatching { future.get() }.getOrElse { NodeSourceManager.cached(context, subscriptions[i]) }
                FlyLog.i("SUB", "订阅 ${i + 1} · ${result.message} · ${result.nodeNames.size} 个节点")
                result
            }
        } finally {
            pool.shutdownNow()
        }
    }
}
