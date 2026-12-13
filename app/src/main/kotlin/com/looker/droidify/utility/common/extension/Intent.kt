package com.looker.droidify.utility.common.extension

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.app.TaskStackBuilder

fun intent(action: String, block: Intent.() -> Unit = {}): Intent {
    return Intent(action).apply(block)
}

fun Intent.toPendingIntent(context: Context): PendingIntent? =
    TaskStackBuilder
        .create(context)
        .addNextIntentWithParentStack(this)
        .getPendingIntent(0, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

operator fun Uri?.get(key: String): String? = this?.getQueryParameter(key)
