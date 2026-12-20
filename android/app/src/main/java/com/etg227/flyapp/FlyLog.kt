package com.etg227.flyapp

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.net.URI
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale


object FlyLog {


    enum class Level {
        DEBUG,
        INFO,
        WARN,
        ERROR
    }


    private const val LOG_DIRECTORY =
        "logs"


    private const val LOG_FILE =
        "fly.log"


    private const val BACKUP_FILE =
        "fly.log.1"


    /*
     * 单个日志最大约 2 MB。
     */
    private const val MAX_LOG_SIZE =
        2L * 1024L * 1024L


    /*
     * 首页恢复日志时，
     * 最多读取最后 32 KB。
     */
    private const val DEFAULT_TAIL_SIZE =
        32 * 1024


    private val lock =
        Any()


    @Volatile
    private var appContext: Context? =
        null


    /*
     * =========================================================
     * Sensitive data patterns
     * =========================================================
     */

    private val proxyUriRegex =
        Regex(
            "(?i)\\b(ss|ssr|vmess|vless|trojan|hysteria|hysteria2|tuic|wireguard)://[^\\s\"'<>]+"
        )


    private val httpUrlRegex =
        Regex(
            "(?i)https?://[^\\s\"'<>]+"
        )


    private val secretRegex =
        Regex(
            "(?i)\\b(token|secret|password|passwd|pwd|uuid|apikey|api_key|auth|authorization)=([^&\\s;]+)"
        )


    private val bearerRegex =
        Regex(
            "(?i)Bearer\\s+[A-Za-z0-9._~+/=-]+"
        )


    private val uuidRegex =
        Regex(
            "(?i)\\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\\b"
        )


    /*
     * =========================================================
     * Init
     * =========================================================
     */

    fun init(
        context: Context
    ) {

        appContext =
            context.applicationContext


        synchronized(
            lock
        ) {

            try {

                val directory =
                    logDirectory()


                if (
                    !directory.exists()
                ) {

                    directory.mkdirs()
                }


            } catch (
                _: Throwable
            ) {

                /*
                 * 日志初始化失败不能影响 FLYAPP。
                 */
            }
        }
    }


    /*
     * =========================================================
     * Public logging API
     * =========================================================
     */

    fun d(
        tag: String,
        message: String
    ) {

        write(
            level =
                Level.DEBUG,

            tag =
                tag,

            message =
                message
        )
    }


    fun i(
        tag: String,
        message: String
    ) {

        write(
            level =
                Level.INFO,

            tag =
                tag,

            message =
                message
        )
    }


    fun w(
        tag: String,
        message: String
    ) {

        write(
            level =
                Level.WARN,

            tag =
                tag,

            message =
                message
        )
    }


    fun e(
        tag: String,
        message: String
    ) {

        write(
            level =
                Level.ERROR,

            tag =
                tag,

            message =
                message
        )
    }


    fun e(
        tag: String,
        message: String,
        throwable: Throwable
    ) {

        val reason =
            throwable.message
                ?.trim()
                ?.takeIf {
                    it.isNotEmpty()
                }
                ?: throwable
                    .javaClass
                    .simpleName


        write(
            level =
                Level.ERROR,

            tag =
                tag,

            message =
                "$message：$reason"
        )
    }


    /*
     * =========================================================
     * Write
     * =========================================================
     */

    fun write(
        level: Level,
        tag: String,
        message: String
    ) {

        val context =
            appContext
                ?: return


        val safeTag =
            sanitizeTag(
                tag
            )


        val safeMessage =
            sanitize(
                message
            )


        val timestamp =
            SimpleDateFormat(
                "yyyy-MM-dd HH:mm:ss.SSS",
                Locale.getDefault()
            )
                .format(
                    Date()
                )


        val text =
            "[$timestamp] " +
                    "[${level.name}] " +
                    "[$safeTag] " +
                    safeMessage +
                    "\n"


        val bytes =
            text.toByteArray(
                Charsets.UTF_8
            )


        synchronized(
            lock
        ) {

            try {

                val directory =
                    File(
                        context.filesDir,
                        LOG_DIRECTORY
                    )


                if (
                    !directory.exists()
                ) {

                    directory.mkdirs()
                }


                val file =
                    File(
                        directory,
                        LOG_FILE
                    )


                /*
                 * 写之前检查是否需要轮转。
                 */
                rotateIfNeeded(
                    file =
                        file,

                    incomingBytes =
                        bytes.size.toLong()
                )


                /*
                 * 关键修复：
                 *
                 * File.outputStream(true)
                 * 是错误的。
                 *
                 * FileOutputStream(file, true)
                 * 才是真正的 append。
                 */
                FileOutputStream(
                    file,
                    true
                ).use {
                        output ->


                    output.write(
                        bytes
                    )


                    output.flush()
                }


            } catch (
                _: Throwable
            ) {

                /*
                 * 日志系统绝不能把主程序搞崩。
                 */
            }
        }
    }


    /*
     * =========================================================
     * Read tail
     * =========================================================
     */

    fun readTail(
        maxBytes: Int =
            DEFAULT_TAIL_SIZE
    ): String {

        val file =
            getLogFile()
                ?: return ""


        if (
            !file.exists() ||
            file.length() <=
            0L
        ) {

            return ""
        }


        synchronized(
            lock
        ) {

            return try {

                RandomAccessFile(
                    file,
                    "r"
                ).use {
                        raf ->


                    val length =
                        raf.length()


                    val amount =
                        minOf(
                            length,
                            maxBytes
                                .coerceAtLeast(
                                    1024
                                )
                                .toLong()
                        )


                    raf.seek(
                        length -
                                amount
                    )


                    val buffer =
                        ByteArray(
                            amount.toInt()
                        )


                    raf.readFully(
                        buffer
                    )


                    var result =
                        String(
                            buffer,
                            Charsets.UTF_8
                        )


                    /*
                     * 如果不是从文件开头读取，
                     * 第一行可能被截断。
                     *
                     * 删除第一条残缺记录。
                     */
                    if (
                        amount <
                        length
                    ) {

                        val newline =
                            result.indexOf(
                                '\n'
                            )


                        if (
                            newline >=
                            0 &&
                            newline + 1 <
                            result.length
                        ) {

                            result =
                                result.substring(
                                    newline + 1
                                )
                        }
                    }


                    result.trimEnd()
                }


            } catch (
                _: Throwable
            ) {

                ""
            }
        }
    }


    /*
     * =========================================================
     * Clear
     * =========================================================
     */

    fun clear() {

        synchronized(
            lock
        ) {

            try {

                val current =
                    getLogFile()


                if (
                    current != null &&
                    current.exists()
                ) {

                    current.delete()
                }


                val backup =
                    getBackupFile()


                if (
                    backup != null &&
                    backup.exists()
                ) {

                    backup.delete()
                }


            } catch (
                _: Throwable
            ) {

            }
        }
    }


    /*
     * =========================================================
     * File access
     * =========================================================
     */

    fun getLogFile():
            File? {

        val context =
            appContext
                ?: return null


        return File(

            File(
                context.filesDir,
                LOG_DIRECTORY
            ),

            LOG_FILE
        )
    }


    fun getBackupFile():
            File? {

        val context =
            appContext
                ?: return null


        return File(

            File(
                context.filesDir,
                LOG_DIRECTORY
            ),

            BACKUP_FILE
        )
    }


    private fun logDirectory():
            File {

        val context =
            appContext
                ?: throw IllegalStateException(
                    "FlyLog 尚未初始化"
                )


        return File(
            context.filesDir,
            LOG_DIRECTORY
        )
    }


    /*
     * =========================================================
     * Rotation
     * =========================================================
     */

    private fun rotateIfNeeded(
        file: File,
        incomingBytes: Long
    ) {

        if (
            !file.exists()
        ) {

            return
        }


        if (
            file.length() +
            incomingBytes <=
            MAX_LOG_SIZE
        ) {

            return
        }


        val parent =
            file.parentFile
                ?: return


        val backup =
            File(
                parent,
                BACKUP_FILE
            )


        /*
         * 删除上一次备份。
         */
        try {

            if (
                backup.exists()
            ) {

                backup.delete()
            }


        } catch (
            _: Throwable
        ) {

        }


        /*
         * 优先直接 rename。
         */
        val renamed =
            try {

                file.renameTo(
                    backup
                )

            } catch (
                _: Throwable
            ) {

                false
            }


        if (
            renamed
        ) {

            return
        }


        /*
         * rename 失败：
         *
         * copy old log
         * ↓
         * truncate current log
         */
        try {

            file.copyTo(
                target =
                    backup,

                overwrite =
                    true
            )


            file.writeText(
                ""
            )


        } catch (
            _: Throwable
        ) {

            /*
             * 轮转失败也不影响主程序。
             */
        }
    }


    /*
     * =========================================================
     * Privacy sanitization
     * =========================================================
     */

    fun sanitize(
        raw: String
    ): String {

        var result =
            raw


        /*
         * vless://xxxx
         *
         * →
         *
         * vless://[redacted]
         */
        result =
            proxyUriRegex.replace(
                result
            ) {
                    match: MatchResult ->


                val scheme =
                    match.groupValues[1]


                "$scheme://***"
            }


        /*
         * https://airport.xxx/token/abc
         *
         * →
         *
         * https://airport.xxx/[redacted]
         */
        result =
            httpUrlRegex.replace(
                result
            ) {
                    match: MatchResult ->


                redactHttpUrl(
                    match.value
                )
            }


        /*
         * token=xxx
         * password=xxx
         * secret=xxx
         */
        result =
            secretRegex.replace(
                result
            ) {
                    match: MatchResult ->


                val key =
                    match.groupValues[1]


                "$key=***"
            }


        /*
         * Authorization: Bearer xxxx
         */
        result =
            bearerRegex.replace(
                result,
                "Bearer ***"
            )


        /*
         * UUID。
         */
        result =
            uuidRegex.replace(
                result,
                "<uuid>"
            )


        /*
         * 单条日志最大 4000 字符。
         */
        if (
            result.length >
            4000
        ) {

            result =
                result.take(
                    4000
                ) +
                        "…<truncated>"
        }


        return result
    }


    /*
    * =========================================================
    * HTTP URL redaction
    * =========================================================
    */

    private fun redactHttpUrl(
        input: String
    ): String {

        return try {

            val uri =
                URI(
                    input
                )


            val scheme =
                uri.scheme
                    ?.lowercase(
                        Locale.ROOT
                    )
                    ?: "https"


            val host =
                uri.host


            if (
                host.isNullOrBlank()
            ) {

                "$scheme://***/"

            } else {

                val port =
                    if (
                        uri.port >
                        0
                    ) {

                        ":${uri.port}"

                    } else {

                        ""
                    }


                "$scheme://$host$port/***"
            }


        } catch (
            _: Throwable
        ) {

            "https://***/"
        }
    }


    /*
    * =========================================================
    * Tag sanitization
    * =========================================================
    */

    private fun sanitizeTag(
        raw: String
    ): String {

        val result =
            raw
                .replace(
                    Regex(
                        "[^A-Za-z0-9_.-]"
                    ),
                    "_"
                )
                .take(
                    40
                )


        return if (
            result.isBlank()
        ) {

            "FLY"

        } else {

            result
        }
    }
}