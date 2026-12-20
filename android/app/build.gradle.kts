import java.security.MessageDigest

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

android {
    namespace = "com.etg227.flyapp"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.etg227.flyapp"

        minSdk = 23
        targetSdk = 36

        versionCode = 4
        versionName = "1.1.2"
        manifestPlaceholders["flyLabel"] = "@string/app_name"

        testInstrumentationRunner =
            "androidx.test.runner.AndroidJUnitRunner"
    }


    /*
     * Mihomo AAR 内包含：
     *
     * libclash.so
     * libmihomo-jni.so
     *
     * Clash.load(nativeLibraryDir)
     * 要求这些 .so 真正被 Android
     * 解压到 nativeLibraryDir。
     */
    packaging {

        jniLibs {

            /*
             * 强制 Native Library
             * 使用传统解压安装方式。
             *
             * 否则 .so 可能只存在 APK 里面，
             * Clash.load() 会找不到物理文件。
             */
            useLegacyPackaging = true
        }
    }


    buildTypes {
        debug {
            if (providers.gradleProperty("flyDiagnostic").orNull == "true") {
                applicationIdSuffix = ".diagnostic"
                versionNameSuffix = "-test"
                manifestPlaceholders["flyLabel"] = "FLY 测试"
            }
        }

        release {

            isMinifyEnabled =
                false

            proguardFiles(
                getDefaultProguardFile(
                    "proguard-android-optimize.txt"
                ),
                "proguard-rules.pro"
            )
        }
    }


    /*
     * libmihomo-android 使用 Java 17。
     *
     * FLYAPP 统一升级到 17。
     */
    compileOptions {

        sourceCompatibility =
            JavaVersion.VERSION_17

        targetCompatibility =
            JavaVersion.VERSION_17
    }


}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}


dependencies {

    implementation(
        libs.androidx.core.ktx
    )

    implementation(
        libs.androidx.appcompat
    )

    implementation(
        libs.material
    )

    implementation(
        libs.androidx.activity
    )

    implementation(
        libs.androidx.constraintlayout
    )


    /*
     * 已安装应用列表
     */
    implementation(
        "androidx.recyclerview:recyclerview:1.4.0"
    )


    /*
     * 订阅下载 / 后续 Mihomo API
     */
    implementation(
        "com.squareup.okhttp3:okhttp:4.12.0"
    )


    /*
     * Clash / Mihomo YAML
     */
    implementation(
        "org.yaml:snakeyaml:2.2"
    )


    /*
     * Android Native Mihomo Core
     */
    implementation(
        files(
            "libs/libmihomo-android-v0.3.3.aar"
        )
    )


    testImplementation(
        libs.junit
    )

    androidTestImplementation(
        libs.androidx.junit
    )

    androidTestImplementation(
        libs.androidx.espresso.core
    )
}

val verifyMihomo by tasks.registering {
    val aar = layout.projectDirectory.file("libs/libmihomo-android-v0.3.3.aar")
    inputs.file(aar)
    doLast {
        val digest = MessageDigest.getInstance("SHA-256")
        aar.asFile.inputStream().buffered().use { input ->
            val buffer = ByteArray(65536)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                digest.update(buffer, 0, n)
            }
        }
        check(digest.digest().joinToString("") { "%02x".format(it) } ==
            "3bccc9020926b0b7bf1fd09553b41e4678c80cedc5cbe61d90a78fe4b71aca76") {
            "Unexpected libmihomo-android v0.3.3 artifact"
        }
    }
}
tasks.named("preBuild") { dependsOn(verifyMihomo) }
