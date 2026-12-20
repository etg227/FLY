package com.etg227.flyapp

interface MihomoCoreBackend {

    fun isAvailable(): Boolean

    fun version(): String?

    fun load(
        homeDir: String,
        configPath: String
    )

    fun reset()
}