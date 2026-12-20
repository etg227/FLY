package com.etg227.flyapp

import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.widget.EditText
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton

class InstalledAppsActivity : AppCompatActivity() {

    private lateinit var recyclerApps: RecyclerView
    private lateinit var adapter: InstalledAppsAdapter

    private lateinit var editSearch: EditText
    private lateinit var tvSelectedCount: TextView
    private lateinit var tvScanStatus: TextView
    private lateinit var tvEmpty: TextView

    private lateinit var tabRecommended: TextView
    private lateinit var tabAllApps: TextView

    private lateinit var btnSave: MaterialButton

    private val allApps =
        mutableListOf<InstalledApp>()

    private var showGamesOnly = false


    override fun onCreate(
        savedInstanceState: Bundle?
    ) {
        super.onCreate(savedInstanceState)

        setContentView(
            R.layout.activity_installed_apps
        )

        inset(findViewById(android.R.id.content))
        bindViews()
        btnSave.isEnabled = false
        updateTabs()

        setupRecycler()

        setupActions()

        scanInstalledApps()
    }


    private fun bindViews() {

        recyclerApps =
            findViewById(R.id.recyclerApps)

        editSearch =
            findViewById(R.id.editSearch)

        tvSelectedCount =
            findViewById(R.id.tvSelectedCount)

        tvScanStatus =
            findViewById(R.id.tvScanStatus)

        tvEmpty =
            findViewById(R.id.tvEmpty)

        tabRecommended =
            findViewById(R.id.tabRecommended)

        tabAllApps =
            findViewById(R.id.tabAllApps)

        btnSave =
            findViewById(R.id.btnSave)
    }


    private fun setupRecycler() {

        adapter =
            InstalledAppsAdapter {

                updateSelectedCount()
            }

        recyclerApps.layoutManager =
            LinearLayoutManager(this)

        recyclerApps.adapter =
            adapter
    }


    private fun setupActions() {

        findViewById<View>(
            R.id.btnBack
        ).setOnClickListener {

            finish()
        }


        tabRecommended.setOnClickListener {

            showGamesOnly = true

            updateTabs()

            applyFilter()
        }


        tabAllApps.setOnClickListener {

            showGamesOnly = false

            updateTabs()

            applyFilter()
        }


        editSearch.addTextChangedListener(
            object : TextWatcher {

                override fun beforeTextChanged(
                    s: CharSequence?,
                    start: Int,
                    count: Int,
                    after: Int
                ) {
                }

                override fun onTextChanged(
                    s: CharSequence?,
                    start: Int,
                    before: Int,
                    count: Int
                ) {

                    applyFilter()
                }

                override fun afterTextChanged(
                    s: Editable?
                ) {
                }
            }
        )


        btnSave.setOnClickListener {

            saveSelection()

            finish()
        }
    }


    private fun scanInstalledApps() {

        tvScanStatus.text =
            "正在扫描已安装应用..."


        Thread {

            val packageManager =
                packageManager

            val selectedPackages =
                SelectedAppsStore
                    .getSelectedPackages(this)


            val launcherIntent =
                Intent(
                    Intent.ACTION_MAIN
                ).apply {

                    addCategory(
                        Intent.CATEGORY_LAUNCHER
                    )
                }


            val resolvedApps =
                if (
                    Build.VERSION.SDK_INT >=
                    Build.VERSION_CODES.TIRAMISU
                ) {

                    packageManager.queryIntentActivities(
                        launcherIntent,
                        PackageManager.ResolveInfoFlags.of(
                            PackageManager.MATCH_ALL.toLong()
                        )
                    )

                } else {

                    @Suppress("DEPRECATION")
                    packageManager.queryIntentActivities(
                        launcherIntent,
                        PackageManager.MATCH_ALL
                    )
                }


            val result =
                resolvedApps
                    .mapNotNull { resolveInfo ->

                        try {

                            val appInfo =
                                resolveInfo.activityInfo
                                    .applicationInfo

                            val packageName =
                                appInfo.packageName


                            /*
                             * 不把 FLYAPP 自己列出来。
                             */
                            if (
                                packageName ==
                                this.packageName
                            ) {

                                return@mapNotNull null
                            }


                            val appName =
                                resolveInfo.loadLabel(
                                    packageManager
                                )
                                    .toString()
                                    .trim()


                            val icon =
                                resolveInfo.loadIcon(
                                    packageManager
                                )


                            @Suppress("DEPRECATION")
                            val isGame = if (Build.VERSION.SDK_INT >= 26)
                                appInfo.category == ApplicationInfo.CATEGORY_GAME
                            else (appInfo.flags and ApplicationInfo.FLAG_IS_GAME) != 0


                            InstalledApp(
                                name =
                                    if (
                                        appName.isBlank()
                                    ) {

                                        packageName

                                    } else {

                                        appName
                                    },

                                packageName =
                                    packageName,

                                icon =
                                    icon,

                                isGame =
                                    isGame,

                                selected =
                                    selectedPackages
                                        .contains(
                                            packageName
                                        )
                            )

                        } catch (
                            _: Exception
                        ) {

                            null
                        }
                    }
                    .distinctBy {
                        it.packageName
                    }
                    .sortedWith(
                        compareByDescending<InstalledApp> {
                            it.isGame
                        }.thenBy {
                            it.name.lowercase()
                        }
                    )


            runOnUiThread {

                if (isFinishing || isDestroyed) return@runOnUiThread
                btnSave.isEnabled = true
                allApps.clear()

                allApps.addAll(result)

                val gameCount =
                    allApps.count {
                        it.isGame
                    }


                tvScanStatus.text =
                    "发现 ${allApps.size} 个应用 · $gameCount 个游戏"


                updateSelectedCount()

                applyFilter()
            }

        }.start()
    }


    private fun applyFilter() {

        val search =
            editSearch.text
                ?.toString()
                ?.trim()
                ?.lowercase()
                ?: ""


        val filtered =
            allApps.filter { app ->

                val categoryMatches =
                    search.isNotBlank() || !showGamesOnly ||
                            app.isGame


                val searchMatches =
                    search.isBlank() ||
                            app.name
                                .lowercase()
                                .contains(search) || app.packageName.contains(search, ignoreCase = true)


                categoryMatches &&
                        searchMatches
            }


        adapter.submitList(filtered)


        val empty =
            filtered.isEmpty()


        tvEmpty.text = if (search.isNotBlank()) "没有匹配的应用" else "没有发现游戏，可切换到全部应用"
        tvEmpty.visibility =
            if (empty) {
                View.VISIBLE
            } else {
                View.GONE
            }


        recyclerApps.visibility =
            if (empty) {
                View.GONE
            } else {
                View.VISIBLE
            }
    }


    private fun updateTabs() {

        if (showGamesOnly) {

            tabRecommended.setTextColor(
                android.graphics.Color.parseColor(
                    "#77F2DB"
                )
            )

            tabAllApps.setTextColor(
                android.graphics.Color.parseColor(
                    "#A2A8B7"
                )
            )

            tabRecommended.setBackgroundResource(
                R.drawable.bg_app_chip
            )

            tabAllApps.background =
                null

        } else {

            tabRecommended.setTextColor(
                android.graphics.Color.parseColor(
                    "#A2A8B7"
                )
            )

            tabAllApps.setTextColor(
                android.graphics.Color.parseColor(
                    "#77F2DB"
                )
            )

            tabRecommended.background =
                null

            tabAllApps.setBackgroundResource(
                R.drawable.bg_app_chip
            )
        }
    }


    private fun updateSelectedCount() {

        val count =
            allApps.count {
                it.selected
            }

        tvSelectedCount.text =
            "已选择 $count 个"
    }


    private fun saveSelection() {

        val selected =
            allApps
                .filter {
                    it.selected
                }
                .map {
                    it.packageName
                }
                .toSet()


        SelectedAppsStore
            .saveSelectedPackages(
                this,
                selected
            )
    }
}
