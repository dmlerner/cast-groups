package com.castgroups

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.File

/** Runs against tools/mock_server.py (started by `android/run test`, which sets mock.url / mock.offline). */
class ApiTest {
    private val url = System.getProperty("mock.url").orEmpty()
    private val offlineId = System.getProperty("mock.offline").orEmpty()
    private val kitchen = "16530f4b3b7e26d361b7d615c40d1c40"
    private val anchor = "c3eb844accb90f27ab7fb8c58d3a7c14"
    private val tv = "bb2026c258c6983bec595bc83fb5481e"

    private fun api(token: String = "test", server: String = url) = Api(ServerConfig(server, token), 1000, 3000)

    @Before fun needMock() = assumeTrue("run through android/run test (needs the mock server)", url.isNotEmpty())

    @Test fun healthOkParses() {
        assertTrue(healthOk("""{"ok": true, "version": "1"}"""))
        assertFalse(healthOk("""{"ok": false}"""))
        assertTrue(healthOk(api(token = "").health()))
    }

    @Test fun stateParses() {
        val s = api().state()
        assertEquals("soundbar group", s.group.name)
        assertTrue(s.speakers.first { it.id == anchor }.anchor)
        assertTrue(s.speakers.first { it.id == tv }.hidden)
        assertFalse(tv in s.shown.map { it.id })
        assertTrue(s.shown.size < s.speakers.size)
    }

    @Test fun soundbarSoloParsesAndRoundTrips() {
        val idle = api().state()
        assertFalse(idle.group.soundbarSolo)
        assertNull(idle.group.soloMessage)
        val j = org.json.JSONObject(idle.toJson().toString())
        j.getJSONObject("group").put("soundbar_solo", true).put("soundbar_source", "YouTube Music")
        val solo = CastState.fromJson(j)
        assertEquals(
            "Soundbar is playing YouTube Music by itself. Speakers only join music cast to \"soundbar group\".",
            solo.group.soloMessage,
        )
        assertEquals(solo, CastState.fromJson(org.json.JSONObject(solo.toJson().toString())))
        assertEquals(idle, CastState.fromJson(org.json.JSONObject(idle.toJson().toString())))
    }

    @Test fun clickTrackPlaysAndStops() {
        val a = api()
        a.playClicks(20, 0.2)
        a.stopClicks()
        try {
            a.playClicks(0, 0.2)
            fail("seconds 0 must be refused")
        } catch (e: ApiError.Http) {
            assertEquals(400, e.code)
        }
    }

    @Test fun clickTrackStateInRepository() = runBlocking {
        val repo = Repository(api(), File.createTempFile("cast", ".json").apply { deleteOnExit() })
        repo.stopClicks()
        assertFalse(repo.ui.value.clicking)
        repo.playClicks(seconds = 1)  // returns after the track has run out
        assertFalse(repo.ui.value.clicking)
        assertNull(repo.ui.value.message)
    }

    @Test fun membershipRoundTrip() {
        val a = api()
        assertTrue(a.setMembership(kitchen, true).speakers.first { it.id == kitchen }.inGroup)
        assertTrue(a.state().speakers.first { it.id == kitchen }.inGroup)
        assertFalse(a.setMembership(kitchen, false).speakers.first { it.id == kitchen }.inGroup)
    }

    @Test fun allOnAndOff() {
        val a = api()
        val on = a.setAll(true)
        assertTrue(on.allOn)
        assertTrue(on.shown.filter { it.online }.all { it.inGroup })
        assertFalse(on.speakers.first { it.id == tv }.inGroup)
        val off = a.setAll(false)
        assertFalse(off.allOn)
        assertTrue(off.speakers.first { it.id == anchor }.inGroup)
    }

    @Test fun delayAndSettings() {
        val a = api()
        val r = a.setDelay(kitchen, 40)
        assertEquals(40, r.state.speakers.first { it.id == kitchen }.delayMs)
        assertTrue(r.applied)
        assertEquals(40, a.state().speakers.first { it.id == kitchen }.delayMs)
        assertEquals(0, a.setDelay(kitchen, 0).state.speakers.first { it.id == kitchen }.delayMs)
        expectHttp(400) { a.setDelay(kitchen, 9999) }
        assertTrue(a.setSettings(kitchen, hidden = true).speakers.first { it.id == kitchen }.hidden)
        assertFalse(a.setSettings(kitchen, hidden = false).speakers.first { it.id == kitchen }.hidden)
    }

    @Test fun errors() {
        expectHttp(400) { api().setMembership(anchor, false) }
        expectHttp(404) { api().setMembership("nope", true) }
        try { api(token = "wrong").state(); fail() } catch (e: ApiError.Unauthorized) { }
        try { api(server = "http://127.0.0.1:1").state(); fail() } catch (e: ApiError.Unreachable) { }
        if (offlineId.isNotEmpty()) expectHttp(409) { api().setMembership(offlineId, true) }
    }

    private fun expectHttp(code: Int, block: () -> Unit) {
        try { block(); fail("expected HTTP $code") } catch (e: ApiError.Http) { assertEquals(code, e.code) }
    }

    @Test fun repositoryTogglesCachesAndRollsBack() = runBlocking {
        val cache = File.createTempFile("cache", ".json").also { it.delete(); it.deleteOnExit() }
        val repo = Repository(api(), cache)
        assertNull(repo.ui.value.state)
        repo.refresh()
        assertNotNull(repo.ui.value.state)
        assertTrue(cache.exists())
        repo.setMembership(kitchen, true)
        assertTrue(repo.ui.value.state!!.speakers.first { it.id == kitchen }.inGroup)
        // A second holder (the widget, later) reads the cache with no network.
        assertTrue(Repository(api(server = "http://127.0.0.1:1"), cache).cached()!!.speakers.first { it.id == kitchen }.inGroup)
        repo.setMembership(kitchen, false)

        // Server gone: the cache still shows, unreachable is flagged, a toggle rolls back with a message.
        val dead = Repository(api(server = "http://127.0.0.1:1"), cache)
        assertNotNull(dead.ui.value.state)
        dead.refresh()
        assertTrue(dead.ui.value.unreachable)
        val before = dead.ui.value.state!!.speakers.first { it.id == kitchen }.inGroup
        dead.setMembership(kitchen, !before)
        assertEquals(before, dead.ui.value.state!!.speakers.first { it.id == kitchen }.inGroup)
        assertNotNull(dead.ui.value.message)
        Unit
    }

    @Test fun delayAppliedFlagParses() {
        val base = """{"group": {"name": "g"}, "speakers": [], "updated": "x""""
        assertFalse(parseDelayResult(base + ""","applied": false}""").applied)
        assertTrue(parseDelayResult(base + ""","applied": true}""").applied)
        assertTrue(parseDelayResult(base + "}").applied)
    }

    @Test fun settingsHideAndReorder() {
        val a = api()
        val first = a.state().speakers.map { it.id }
        val moved = a.setSettings(first[3], position = 1).speakers.map { it.id }
        assertEquals(first[3], moved[1])
        assertEquals(first.size, moved.size)
        a.setSettings(first[3], position = 3)
        assertEquals(first, a.state().speakers.map { it.id })
    }

    @Test fun repositoryDelayAndHide() = runBlocking {
        val cache = File.createTempFile("cache", ".json").also { it.delete(); it.deleteOnExit() }
        val repo = Repository(api(), cache)
        repo.refresh()
        repo.setDelay(kitchen, 55)
        assertEquals(55, repo.ui.value.state!!.speakers.first { it.id == kitchen }.delayMs)
        assertTrue(kitchen !in repo.ui.value.notApplied)
        repo.resetDelays()
        assertEquals(0, repo.ui.value.state!!.speakers.first { it.id == kitchen }.delayMs)
        repo.setSettings(kitchen, hidden = true)
        assertFalse(kitchen in repo.ui.value.state!!.shown.map { it.id })
        repo.setSettings(kitchen, hidden = false)
        // Server gone: the slider value rolls back.
        val dead = Repository(api(server = "http://127.0.0.1:1"), cache)
        dead.setDelay(kitchen, 90)
        assertEquals(0, dead.ui.value.state!!.speakers.first { it.id == kitchen }.delayMs)
        assertNotNull(dead.ui.value.message)
        Unit
    }
}
