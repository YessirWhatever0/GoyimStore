package com.looker.droidify.utility.notifications

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.view.ContextThemeWrapper
import androidx.core.app.NotificationCompat
import com.looker.droidify.MainActivity
import com.looker.droidify.R
import com.looker.droidify.database.Database
import com.looker.droidify.model.ProductItem
import com.looker.droidify.model.Repository
import com.looker.droidify.utility.common.Constants
import com.looker.droidify.utility.common.SdkCheck
import com.looker.droidify.utility.common.extension.getColorFromAttr
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import android.R as AndroidR

private const val MAX_UPDATE_NOTIFICATION = 5

suspend fun updatesAvailableNotification(
    context: Context,
    productItems: List<ProductItem>,
) = withContext(Dispatchers.IO) {
    val repositories = Database.RepositoryAdapter.getAll().associateBy { it.id }
    buildUpdatesNotification(context, productItems, repositories)
}

internal fun buildUpdatesNotification(
    context: Context,
    productItems: List<ProductItem>,
    repositories: Map<Long, Repository>,
) = NotificationCompat
    .Builder(context, Constants.NOTIFICATION_CHANNEL_UPDATES)
    .setSmallIcon(R.drawable.ic_new_releases)
    .apply {
        if (productItems.any { repositories[it.repositoryId]?.isRuStoreApp(it.packageName) == true }) {
            setSubText(context.getString(R.string.rustore_notification_warning))
        }
    }
    .setContentTitle(context.getString(R.string.new_updates_available))
    .setContentText(
        context.resources.getQuantityString(
            R.plurals.new_updates_DESC_FORMAT,
            productItems.size,
            productItems.size,
        ),
    )
    .setColor(
        ContextThemeWrapper(context, R.style.Theme_Main_Light)
            .getColorFromAttr(AndroidR.attr.colorPrimary).defaultColor,
    )
    .setContentIntent(
        PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java).setAction(MainActivity.ACTION_UPDATES),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        ),
    )
    .setStyle(
        NotificationCompat.InboxStyle().also {
            for (productItem in productItems.take(MAX_UPDATE_NOTIFICATION)) {
                val label = "${productItem.name} ${productItem.version}"
                val repository = repositories[productItem.repositoryId]
                if (repository?.isRuStoreApp(productItem.packageName) == true) {
                    it.addLine("${context.getString(R.string.rustore_warning_title)} · $label")
                } else {
                    it.addLine(label)
                }
            }
            if (productItems.size > MAX_UPDATE_NOTIFICATION) {
                val summary =
                    context.getString(
                        R.string.plus_more_FORMAT,
                        productItems.size - MAX_UPDATE_NOTIFICATION,
                    )
                if (SdkCheck.isNougat) {
                    it.addLine(summary)
                } else {
                    it.setSummaryText(summary)
                }
            }
        },
    )
    .build()
