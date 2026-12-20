package com.etg227.flyapp

import android.view.LayoutInflater
import android.view.ViewGroup
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton
import android.widget.ImageView
import android.widget.TextView

class InstalledAppsAdapter(
    private val onSelectionChanged: () -> Unit
) : RecyclerView.Adapter<InstalledAppsAdapter.AppViewHolder>() {

    private val items =
        mutableListOf<InstalledApp>()

    fun submitList(apps: List<InstalledApp>) {
        items.clear()
        items.addAll(apps)
        notifyDataSetChanged()
    }

    fun getItems(): List<InstalledApp> {
        return items
    }

    override fun onCreateViewHolder(
        parent: ViewGroup,
        viewType: Int
    ): AppViewHolder {

        val view =
            LayoutInflater.from(parent.context)
                .inflate(
                    R.layout.item_installed_app,
                    parent,
                    false
                )

        return AppViewHolder(view)
    }

    override fun onBindViewHolder(
        holder: AppViewHolder,
        position: Int
    ) {
        holder.bind(items[position])
    }

    override fun getItemCount(): Int =
        items.size


    inner class AppViewHolder(
        itemView: android.view.View
    ) : RecyclerView.ViewHolder(itemView) {

        private val icon:
                ImageView =
            itemView.findViewById(
                R.id.imgAppIcon
            )

        private val name:
                TextView =
            itemView.findViewById(
                R.id.tvAppName
            )

        private val type:
                TextView =
            itemView.findViewById(
                R.id.tvAppType
            )

        private val button:
                MaterialButton =
            itemView.findViewById(
                R.id.btnSelectApp
            )


        fun bind(app: InstalledApp) {

            icon.setImageDrawable(app.icon)

            name.text =
                app.name

            type.text = app.packageName
            type.maxLines = 1
            type.ellipsize = android.text.TextUtils.TruncateAt.END
            updateButton(app)


            button.setOnClickListener {

                app.selected =
                    !app.selected

                updateButton(app)

                onSelectionChanged()
            }


            itemView.setOnClickListener {

                app.selected =
                    !app.selected

                updateButton(app)

                onSelectionChanged()
            }
        }


        private fun updateButton(
            app: InstalledApp
        ) {

            if (app.selected) {

                button.text =
                    "已选择"

                button.setTextColor(
                    android.graphics.Color.parseColor(
                        "#021018"
                    )
                )

                button.backgroundTintList =
                    android.content.res.ColorStateList.valueOf(
                        android.graphics.Color.parseColor(
                            "#77F2DB"
                        )
                    )

            } else {

                button.text =
                    "选择"

                button.setTextColor(
                    android.graphics.Color.parseColor(
                        "#77F2DB"
                    )
                )

                button.backgroundTintList =
                    android.content.res.ColorStateList.valueOf(
                        android.graphics.Color.parseColor(
                            "#15282A"
                        )
                    )
            }
        }
    }
}
