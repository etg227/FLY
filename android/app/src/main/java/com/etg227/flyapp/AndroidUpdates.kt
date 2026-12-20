package com.etg227.flyapp

import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.result.contract.ActivityResultContracts
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

class AndroidUpdates(private val host: MainActivity) {
    private val client = OkHttpClient.Builder().followSslRedirects(false).callTimeout(2, TimeUnit.MINUTES).build()
    private val packageFile get() = File(host.cacheDir, "fly-update.apk")
    private val save = host.registerForActivityResult(ActivityResultContracts.CreateDocument("application/vnd.android.package-archive")) { uri ->
        if (uri != null) host.background({
            checkNotNull(host.contentResolver.openOutputStream(uri)).use { out ->
                packageFile.inputStream().use { it.copyTo(out) }
            }
            packageFile.delete()
        }) { host.toast("安装包已保存，请用系统文件管理器打开") }
    }

    private fun read(url: String, destination: File? = null): String {
        val req = Request.Builder().url(url).header("Accept", "application/vnd.github+json").build()
        return client.newCall(req).execute().use { response ->
            check(response.isSuccessful) { "无法获取发布信息 · HTTP ${response.code}" }
            val stream = checkNotNull(response.body).byteStream()
            if (destination == null) return@use String(NodeSourceManager.readLimited(stream), Charsets.UTF_8)
            val digest = MessageDigest.getInstance("SHA-256")
            var length = 0L
            destination.outputStream().use { out ->
                val buffer = ByteArray(65536)
                while (true) {
                    val n = stream.read(buffer)
                    if (n < 0) break
                    length += n
                    check(length < 256L * 1024 * 1024) { "安装包过大" }
                    digest.update(buffer, 0, n)
                    out.write(buffer, 0, n)
                }
            }
            digest.digest().joinToString("") { "%02x".format(it) }
        }
    }

    fun checkRelease() {
        host.toast("正在检查 GitHub Release")
        host.background({
            val release = JSONObject(read("https://api.github.com/repos/etg227/FLY/releases/latest"))
            val tag = release.getString("tag_name")
            require(tag.matches(Regex("v?[0-9]+[.][0-9]+[.][0-9]+"))) { "无法识别发布版本" }
            val files = release.getJSONArray("assets")
            val names = (0 until files.length()).map { files.getJSONObject(it).getString("name") }
            val apk = names.singleOrNull { it.matches(Regex("FLY-android(-v?[0-9.]+)?[.]apk", RegexOption.IGNORE_CASE)) }
            if (apk != null && "$apk.sha256" in names) tag to apk else null
        }) { asset ->
            if (asset == null) host.toast("此发布版本没有可验证的 Android 安装包")
            else host.confirm("发现 Android 安装包 ${asset.first}", "下载后会检查摘要、包名、签名和版本，再由你选择保存位置。", "下载") {
                download(asset.first, asset.second)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun download(tag: String, name: String) {
        host.background({
            val url = "https://github.com/etg227/FLY/releases/download/$tag/$name"
            val checksum = read("$url.sha256").trim().split(Regex("\\s+"))
            check(checksum.size == 2 && checksum[1].removePrefix("*") == name) { "摘要文件名不一致" }
            check(read(url, packageFile).equals(checksum[0], true)) { "安装包摘要不符" }
            val pm = host.packageManager
            val flags = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES
            val installed = pm.getPackageInfo(host.packageName, flags)
            val apk = checkNotNull(pm.getPackageArchiveInfo(packageFile.path, flags)) { "无效的安装包" }
            fun signatures(info: PackageInfo) = if (Build.VERSION.SDK_INT >= 28)
                info.signingInfo?.apkContentsSigners.orEmpty().toSet() else info.signatures.orEmpty().toSet()
            check(apk.packageName == host.packageName && apk.versionName == tag.removePrefix("v")) { "包名或版本不符" }
            check(signatures(apk).isNotEmpty() && signatures(apk) == signatures(installed)) { "签名与当前应用不一致" }
            check(apk.versionCode > installed.versionCode) { "无需更新" }
        }) { save.launch(name) }
    }
}
