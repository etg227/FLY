package com.etg227.flyapp

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.*
import android.view.View
import android.view.animation.LinearInterpolator
import kotlin.math.*

class Orbit(context: Context) : View(context) {
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val arc = RectF(-98f, -98f, 98f, 98f)
    private val disk = RadialGradient(0f, -50f, 155f, intArrayOf(0xFF213536.toInt(), 0xFF112021.toInt(),
        0xFF0C1116.toInt()), null, Shader.TileMode.CLAMP)
    private val glow = RadialGradient(0f, 0f, 132f, intArrayOf(0x0077F2DB, 0x2677F2DB, 0x0077F2DB),
        floatArrayOf(0f, 0.72f, 1f), Shader.TileMode.CLAMP)
    private val ring = SweepGradient(0f, 0f, intArrayOf(mint, blue, 0x2577F2DB, 0x5577F2DB, mint), null)
    private val angle = ValueAnimator.ofFloat(0f, 360f).apply {
        duration = 4200
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener { invalidate() }
    }
    var mode = 0
        set(value) {
            field = value
            if (isAttachedToWindow) animateRing()
            invalidate()
        }

    private fun animateRing() {
        angle.cancel()
        if (mode > 0 && (android.os.Build.VERSION.SDK_INT < 26 || ValueAnimator.areAnimatorsEnabled())) {
            angle.duration = if (mode == 2) 1400 else 6500
            angle.start()
        }
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); animateRing() }
    override fun onDetachedFromWindow() { angle.cancel(); super.onDetachedFromWindow() }

    override fun onDraw(c: Canvas) {
        val scale = min(width, height) / 260f
        c.save()
        c.translate(width / 2f, height / 2f)
        c.scale(scale, scale)
        p.style = Paint.Style.FILL
        p.shader = glow
        c.drawCircle(0f, 0f, 132f, p)
        p.shader = null
        for (i in 0 until 96) {
            p.color = when {
                i % 24 == 0 -> mint
                i % 4 == 0 -> 0xFF51726F.toInt()
                else -> 0xFF2C3B3D.toInt()
            }
            p.strokeWidth = if (i % 24 == 0) 2.4f else 1f
            c.drawLine(0f, -113f, 0f, if (i % 4 == 0) -120f else -116f, p)
            c.rotate(3.75f)
        }
        p.shader = disk
        c.drawCircle(0f, 0f, 90f, p)
        p.shader = null
        p.style = Paint.Style.STROKE
        p.color = 0xFF355350.toInt()
        p.strokeWidth = 1f
        c.drawCircle(0f, 0f, 90f, p)
        c.drawCircle(0f, 0f, 98f, p)
        c.rotate(if (angle.isRunning) angle.animatedValue as Float else -40f)
        p.shader = ring
        p.strokeWidth = if (mode == 1) 4.5f else 3f
        p.strokeCap = Paint.Cap.ROUND
        c.drawArc(arc, 0f, if (mode == 2) 118f else 356f, false, p)
        p.shader = null
        p.style = Paint.Style.FILL
        p.color = mint
        c.drawCircle(98f, 0f, 4f, p)
        p.color = 0x3377F2DB
        c.drawCircle(98f, 0f, 9f, p)
        c.restore()
    }
}

class TrafficChart(context: Context, private val weekly: Boolean = false) : View(context) {
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()
    var values = emptyList<Pair<Long, Long>>()
        set(value) { field = value; invalidate() }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat()
        val h = height.toFloat() - context.dp(3)
        p.color = line
        p.strokeWidth = 1f
        for (i in 0..3) c.drawLine(0f, h*i/3, w, h*i/3, p)
        val max = (values.maxOfOrNull { max(it.first, it.second) } ?: 0).coerceAtLeast(1).toFloat()
        for (series in 0..1) {
            val color = if (series == 0) mint else blue
            p.color = color
            val step = w / if (weekly) 7f else 29f
            path.reset()
            var lastY = h
            for (i in 0 until if (weekly) 7 else 30) {
                val b = values.getOrNull(if (weekly) i else values.size - 30 + i)
                val amount = (if (series == 0) b?.first else b?.second) ?: 0L
                val y = h - amount / max * (h - 4f)
                val x = i * step
                if (weekly) {
                    val left = x + step * (0.22f + series * 0.30f)
                    c.drawRoundRect(left, y, left + step * 0.24f, h, 6f, 6f, p)
                } else if (i == 0) path.moveTo(0f, y)
                else path.cubicTo(x - step/2, lastY, x - step/2, y, x, y)
                lastY = y
            }
            if (weekly || values.isEmpty()) continue
            p.style = Paint.Style.STROKE
            p.strokeWidth = context.dp(2).toFloat()
            c.drawPath(path, p)
            p.style = Paint.Style.FILL
            path.lineTo(w, h)
            path.lineTo(0f, h)
            path.close()
            p.shader = LinearGradient(0f, 0f, 0f, h, color and 0x55FFFFFF, Color.TRANSPARENT, Shader.TileMode.CLAMP)
            c.drawPath(path, p)
            p.shader = null
        }
    }
}
