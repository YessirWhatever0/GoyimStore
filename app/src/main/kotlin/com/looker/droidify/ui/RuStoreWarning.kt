package com.looker.droidify.ui

import android.content.Context
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.looker.droidify.R

fun Context.confirmRuStoreInstall(continueInstall: () -> Unit) {
    MaterialAlertDialogBuilder(this)
        .setTitle(R.string.rustore_warning_title)
        .setMessage(R.string.rustore_warning_detail)
        .setNegativeButton(android.R.string.cancel, null)
        .setPositiveButton(R.string.rustore_continue) { _, _ -> continueInstall() }
        .show()
}
