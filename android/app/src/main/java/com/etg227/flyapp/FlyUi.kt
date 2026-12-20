package com.etg227.flyapp

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.*
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlin.math.roundToInt

val ink = Color.rgb(8, 9, 11)
val paper = Color.rgb(246, 248, 252)
val mint = Color.rgb(119, 242, 219)
val blue = Color.rgb(135, 173, 255)
val muted = Color.rgb(159, 167, 181)
val low = Color.rgb(255, 116, 130)
val panel = Color.rgb(21, 23, 28)
val line = Color.rgb(43, 47, 56)
const val FILL = ViewGroup.LayoutParams.MATCH_PARENT
const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT

fun Context.dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
fun Context.toast(s: String) = Toast.makeText(this, s, Toast.LENGTH_SHORT).show()
fun Context.dialog() = MaterialAlertDialogBuilder(this)
fun Context.confirm(title: String, detail: String, action: String, run: () -> Unit) {
    dialog().setTitle(title).setMessage(detail).setNegativeButton("取消", null)
        .setPositiveButton(action) { _, _ -> run() }.show()
}

fun AppCompatActivity.inset(root: View) {
    WindowCompat.setDecorFitsSystemWindows(window, false)
    ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
        val p = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            or WindowInsetsCompat.Type.ime())
        v.setPadding(p.left, p.top, p.right, p.bottom)
        insets
    }
    ViewCompat.requestApplyInsets(root)
}

fun Context.shape(fill: Int, radius: Int = 18, stroke: Int? = null) = GradientDrawable().apply {
    cornerRadius = dp(radius).toFloat()
    setColor(fill)
    stroke?.let { setStroke(dp(1), it) }
}
fun View.pad(x: Int, y: Int = x) = setPadding(context.dp(x), context.dp(y), context.dp(x), context.dp(y))
fun View.tap(action: () -> Unit) {
    foreground = RippleDrawable(ColorStateList.valueOf(0x2677F2DB), null, context.shape(paper))
    isFocusable = true
    setOnClickListener { action() }
}
fun LinearLayout.put(v: View, w: Int = FILL, h: Int = WRAP, weight: Float = 0f, top: Int = 0, start: Int = 0) {
    fun unit(n: Int) = if (n < 0) n else context.dp(n)
    addView(v, LinearLayout.LayoutParams(unit(w), unit(h), weight).apply {
        topMargin = unit(top)
        marginStart = unit(start)
    })
}
fun Context.column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
fun Context.row() = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
fun Context.label(s: String, size: Int = 14, tone: Int = paper, bold: Boolean = false) = TextView(this).apply {
    text = s
    setTextColor(tone)
    textSize = size.toFloat()
    includeFontPadding = false
    if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    setLineSpacing(dp(2).toFloat(), 1f)
}
fun TextView.single(): TextView = apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
fun Context.icon(res: Int, color: Int = mint) = ImageView(this).apply {
    setImageResource(res)
    setColorFilter(color)
    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
}
fun Context.iconButton(res: Int, description: String, action: () -> Unit) = icon(res, paper).apply {
    contentDescription = description
    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
    pad(13)
    background = shape(panel, 18, line)
    tap(action)
}
fun Context.button(s: String, primary: Boolean = false, action: () -> Unit) =
    label(s, 14, if (primary) ink else mint, true).apply {
        gravity = Gravity.CENTER
        background = shape(if (primary) mint else 0xFF1A2B2B.toInt(), 16)
        pad(15, 10)
        minHeight = dp(48)
        tap(action)
    }
fun LinearLayout.card(top: Int = 12, padding: Int = 16, block: LinearLayout.() -> Unit): LinearLayout {
    val card = context.column().apply {
        background = context.shape(panel, 22, line)
        pad(padding)
        block()
    }
    put(card, top = top)
    return card
}
fun LinearLayout.divider() = put(View(context).apply { setBackgroundColor(line) }, h = 1, top = 10)
fun LinearLayout.caption(text: String) = put(context.label(text, 13, muted, true), top = 22)
fun LinearLayout.note(text: String, tone: Int = muted) = put(context.label(text, 13, tone), top = 8)
fun LinearLayout.item(title: String, hint: String = "", symbol: Int = 0, end: View? = null,
                      action: (() -> Unit)? = null) {
    val item = context.row().apply {
        minimumHeight = context.dp(52)
        pad(0, 6)
        if (symbol != 0) put(context.icon(symbol), 23, 23)
        put(context.column().apply {
            put(context.label(title, 16, paper, true))
            if (hint.isNotEmpty()) put(context.label(hint, 12, muted), top = 5)
        }, 0, weight = 1f, start = if (symbol != 0) 13 else 0)
        if (end != null) put(end, WRAP, start = 8)
        else if (action != null) put(context.icon(R.drawable.ic_chevron, muted), 18, 18, start = 6)
        if (action != null) tap(action)
        if (end is CompoundButton) {
            contentDescription = listOf(title, hint, if (end.isChecked) "已开启" else "已关闭")
                .filter { it.isNotBlank() }.joinToString("，")
        }
    }
    put(item)
}
fun Context.switch(checked: Boolean) = com.google.android.material.materialswitch.MaterialSwitch(this).apply {
    isChecked = checked
    isClickable = false
    isFocusable = false
    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
}
fun Context.displayName(pkg: String): String = runCatching {
    packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg, 0)).toString()
}.getOrDefault(pkg)
