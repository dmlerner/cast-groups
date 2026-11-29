package com.castgroups

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/** Click track from the settings screen: long enough to drag a slider and listen; Stop ends it sooner. */
const val CLICK_SECONDS = 60
const val CLICK_VOLUME = 0.2

/** What the screen (and later the widget) draws. */
data class UiState(
    val state: CastState? = null,
    /** Set while the last server call failed because it could not be reached. */
    val unreachable: Boolean = false,
    val loading: Boolean = false,
    /** One-shot message for a snackbar; clear with [Repository.consumeMessage]. */
    val message: String? = null,
    /** Speaker ids whose last delay change was stored by the server but not applied to the device. */
    val notApplied: Set<String> = emptySet(),
    /** A click track (POST /api/test-click) is playing on the group. */
    val clicking: Boolean = false,
)

/**
 * Holds the speaker state, talks to [Api], caches the last known state in [cacheFile] so a widget can draw
 * without the network. Android-free apart from [forContext], so it is unit-tested on the JVM.
 */
class Repository(private val api: Api, private val cacheFile: File) {
    private val _ui = MutableStateFlow(UiState(state = readCache()))
    val ui: StateFlow<UiState> = _ui.asStateFlow()

    /** Last state saved on disk, or null. Safe to call without the network. */
    fun cached(): CastState? = readCache()

    suspend fun refresh() {
        _ui.update { it.copy(loading = true) }
        try {
            accept(call { api.state() })
        } catch (e: ApiError) {
            fail(e, null)
        }
    }

    /** Shows the change at once; rolls back (and sets a message) if the server refuses. */
    suspend fun setMembership(id: String, inGroup: Boolean) {
        val before = _ui.value.state ?: return
        val name = before.speakers.firstOrNull { it.id == id }?.name ?: "speaker"
        val previous = before.speakers.firstOrNull { it.id == id }?.inGroup ?: return
        _ui.update { it.copy(state = it.state?.withMembership(id, inGroup)) }
        try {
            accept(call { api.setMembership(id, inGroup) })
        } catch (e: ApiError) {
            fail(e, "Couldn't ${if (inGroup) "add" else "remove"} $name: ${e.message}") { s -> s.withMembership(id, previous) }
        }
    }

    suspend fun setAll(inGroup: Boolean) {
        val before = _ui.value.state ?: return
        _ui.update { it.copy(state = it.state?.withAll(inGroup)) }
        try {
            accept(call { api.setAll(inGroup) })
        } catch (e: ApiError) {
            // Restore the membership of every speaker "all" touched.
            fail(e, "Couldn't turn all ${if (inGroup) "on" else "off"}: ${e.message}") { s ->
                s.copy(speakers = s.speakers.map { cur -> before.speakers.firstOrNull { it.id == cur.id }?.let { cur.copy(inGroup = it.inGroup) } ?: cur })
            }
        }
    }

    /** Sends a delay; the slider's value shows at once, then the server's value replaces it. */
    suspend fun setDelay(id: String, delayMs: Int) {
        val before = _ui.value.state?.speakers?.firstOrNull { it.id == id } ?: return
        _ui.update { it.copy(state = it.state?.withDelay(id, delayMs)) }
        try {
            val r = call { api.setDelay(id, delayMs) }
            accept(r.state) { it - id + (if (r.applied) emptySet() else setOf(id)) }
            if (!r.applied) _ui.update { it.copy(message = "${before.name}: saved on the server, but not applied to the speaker. Set it in the Google Home app.") }
        } catch (e: ApiError) {
            fail(e, "Couldn't set the delay of ${before.name}: ${e.message}") { s -> s.withDelay(id, before.delayMs) }
        }
    }

    /** Every speaker with a non-zero delay goes back to 0. */
    suspend fun resetDelays() {
        val ids = _ui.value.state?.speakers?.filter { it.delayMs != 0 }?.map { it.id } ?: return
        for (id in ids) setDelay(id, 0)
    }

    /** Hide/show in the widget, or move to [position] (index in the full speaker list). */
    suspend fun setSettings(id: String, hidden: Boolean? = null, position: Int? = null) {
        val name = _ui.value.state?.speakers?.firstOrNull { it.id == id }?.name ?: return
        try {
            accept(call { api.setSettings(id, hidden, position) })
        } catch (e: ApiError) {
            fail(e, "Couldn't change $name: ${e.message}")
        }
    }

    private var clickRun = 0

    /** Plays the click track, then shows "Play clicks" again when it has run out (or Stop was pressed). */
    suspend fun playClicks(seconds: Int = CLICK_SECONDS, volume: Double = CLICK_VOLUME) {
        val run = ++clickRun
        try {
            call { api.playClicks(seconds, volume) }
        } catch (e: ApiError) {
            fail(e, "Couldn't play clicks: ${e.message}")
            return
        }
        _ui.update { it.copy(clicking = true, unreachable = false) }
        delay(seconds * 1000L)
        if (run == clickRun) _ui.update { it.copy(clicking = false) }
    }

    suspend fun stopClicks() {
        clickRun++
        _ui.update { it.copy(clicking = false) }
        try {
            call { api.stopClicks() }
        } catch (e: ApiError) {
            fail(e, "Couldn't stop the clicks: ${e.message}")
        }
    }

    fun consumeMessage() = _ui.update { it.copy(message = null) }

    private suspend fun <T> call(block: () -> T): T = withContext(Dispatchers.IO) { block() }

    private fun accept(s: CastState, notApplied: (Set<String>) -> Set<String> = { it }) {
        _ui.update { UiState(state = s, notApplied = notApplied(it.notApplied), clicking = it.clicking) }
        writeCache(s)
    }

    private fun fail(e: ApiError, message: String?, rollback: ((CastState) -> CastState)? = null) {
        _ui.update {
            it.copy(
                state = if (rollback != null) it.state?.let(rollback) else it.state,
                unreachable = e is ApiError.Unreachable,
                loading = false,
                message = message ?: if (e is ApiError.Unreachable) null else e.message,
            )
        }
    }

    private fun readCache(): CastState? = try {
        if (cacheFile.exists()) CastState.fromJson(JSONObject(cacheFile.readText())) else null
    } catch (e: Exception) {
        null
    }

    fun writeCache(s: CastState) {
        try {
            val tmp = File(cacheFile.path + ".tmp")
            tmp.writeText(s.toJson().toString())
            tmp.renameTo(cacheFile)
        } catch (_: Exception) {
        }
    }

    companion object {
        /** Builds a repository for the current config (see [ServerConfig.resolve]). */
        fun forContext(context: Context, config: ServerConfig) =
            Repository(Api(config), File(context.filesDir, "state-cache.json"))
    }
}
