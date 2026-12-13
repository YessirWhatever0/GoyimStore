package com.looker.droidify.utility.notifications

import android.app.Application
import android.app.Notification
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.looker.droidify.R
import com.looker.droidify.installer.model.InstallState
import com.looker.droidify.model.ProductItem
import com.looker.droidify.model.Repository
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class RuStoreNotificationTest {
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val warning get() = context.getString(R.string.rustore_notification_warning)
    private val store = Repository.defaultRepositories.first().copy(id = 1)
    private val other = Repository.defaultRepositories[1].copy(id = 2)
    private val repos = listOf(store, other).associateBy { it.id }

    private fun update(repo: Repository, pkg: String) = ProductItem(
        repositoryId = repo.id, packageName = pkg, name = pkg, version = "2",
        summary = "", icon = "", metadataIcon = "", installedVersion = "1",
        compatible = true, canUpdate = true, matchRank = 0,
    )

    @Test
    fun mixedUpdatesOnlyFlagTheRuStoreBuild() {
        val updates = listOf(
            update(store, "org.example.open"),
            update(other, "org.example.open"),
            update(store, Repository.STORE_PACKAGE),
        )
        val extras = buildUpdatesNotification(context, updates, repos).extras
        assertEquals(warning, extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString())
        val lines = requireNotNull(extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES))
        assertTrue(lines[0].startsWith(context.getString(R.string.rustore_warning_title)))
        assertEquals("org.example.open 2", lines[1].toString())
        assertEquals(Repository.STORE_PACKAGE + " 2", lines[2].toString())
        val firstParty = buildUpdatesNotification(context, updates.drop(1), repos)
        assertNull(firstParty.extras.getCharSequence(Notification.EXTRA_SUB_TEXT))
    }

    @Test
    fun foldedUpdatesStillWarnWhenTheRuStoreItemIsBeyondTheVisibleLines() {
        val updates = List(6) { update(other, "org.example.other$it") } +
            update(store, "org.example.last")
        val extras = buildUpdatesNotification(context, updates, repos).extras
        assertEquals(warning, extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString())
    }

    @Test
    fun pendingAndOngoingInstallationIdentifyTheSource() {
        for (state in listOf(InstallState.Pending, InstallState.Installing, InstallState.Installed, InstallState.Failed)) {
            val info = context.createInstallNotification("Example", state, ruStoreBuild = true)
            assertEquals(warning, info.extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString())
            if (state == InstallState.Pending) {
                val expanded = requireNotNull(info.extras.getCharSequence(Notification.EXTRA_BIG_TEXT))
                assertTrue(expanded.contains(context.getString(R.string.rustore_warning_body)))
            }
            val other = context.createInstallNotification("Example", state)
            assertNull(other.extras.getCharSequence(Notification.EXTRA_SUB_TEXT))
        }
    }
}
