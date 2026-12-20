package com.etg227.flyapp

import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AndroidSmokeTest {
    @Test fun nativeLibrariesAndBundledRulesLoad() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assertEquals("com.etg227.flyapp", context.packageName)
        val backend = NativeMihomoBackend(context)
        val ready = backend.isAvailable()
        assertTrue(backend.getLastLoadError(), ready)
        val profiles = WebTargetStore.presets()
        assertEquals(8, profiles.size)
        profiles.forEach(Routing::validate)
        assertTrue(profiles.single { it.id == "spotify" }.packages.contains("com.spotify.music"))
    }

    @Test fun screensOpenWithoutVpnAuthorization() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val original = activity.page
                for (page in Page.entries) {
                    activity.show(page)
                    assertEquals(page, activity.page)
                    assertTrue(activity.content.childCount > 0)
                }
                activity.show(original)
            }
            scenario.recreate()
            scenario.onActivity { assertTrue(it.content.childCount > 0) }
        }
    }
}
