package com.castgroups

import org.json.JSONArray
import org.json.JSONObject

data class Speaker(
    val id: String,
    val name: String,
    val model: String,
    val anchor: Boolean,
    val online: Boolean,
    val inGroup: Boolean,
    val delayMs: Int,
    val hidden: Boolean,
) {
    fun toJson() = JSONObject()
        .put("id", id).put("name", name).put("model", model).put("anchor", anchor)
        .put("online", online).put("in_group", inGroup).put("delay_ms", delayMs).put("hidden", hidden)

    companion object {
        fun fromJson(o: JSONObject) = Speaker(
            id = o.getString("id"),
            name = o.getString("name"),
            model = o.optString("model", ""),
            anchor = o.optBoolean("anchor", false),
            online = o.optBoolean("online", true),
            inGroup = o.optBoolean("in_group", false),
            delayMs = o.optInt("delay_ms", 0),
            hidden = o.optBoolean("hidden", false),
        )
    }
}

data class GroupInfo(
    val name: String,
    val uuid: String,
    val exists: Boolean,
    val playing: Boolean,
    /** The soundbar plays something other than the group's cast (docs/api.md `soundbar_solo`). */
    val soundbarSolo: Boolean = false,
    /** What the soundbar is playing, in words ("YouTube Music", "TV sound"); null when idle. */
    val soundbarSource: String? = null,
) {
    /** The one line the widget and app show while the soundbar plays on its own (CAST-tp3alg), else null. */
    val soloMessage: String?
        get() = if (!soundbarSolo) null
        else "Soundbar is playing ${soundbarSource ?: "something"} by itself. Speakers only join music cast to \"$name\"."
}

/** Body of GET /api/state (docs/api.md); also what the disk cache holds. */
data class CastState(val group: GroupInfo, val speakers: List<Speaker>, val updated: String) {
    /** Speakers offered in the UI and widget, in display order. */
    val shown: List<Speaker> get() = speakers.filter { !it.hidden }

    /** "All" is on when every shown speaker that can be switched (online, not the anchor) is in the group. */
    val allOn: Boolean
        get() = shown.filter { it.online && !it.anchor }.let { s -> s.isNotEmpty() && s.all { it.inGroup } }

    fun withMembership(id: String, inGroup: Boolean) =
        copy(speakers = speakers.map { if (it.id == id) it.copy(inGroup = inGroup) else it })

    fun withDelay(id: String, delayMs: Int) =
        copy(speakers = speakers.map { if (it.id == id) it.copy(delayMs = delayMs) else it })

    fun withAll(inGroup: Boolean) = copy(
        speakers = speakers.map { if (it.online && !it.anchor && !it.hidden) it.copy(inGroup = inGroup) else it },
    )

    fun toJson() = JSONObject()
        .put("group", JSONObject().put("name", group.name).put("uuid", group.uuid)
            .put("exists", group.exists).put("playing", group.playing)
            .put("soundbar_solo", group.soundbarSolo).put("soundbar_source", group.soundbarSource ?: JSONObject.NULL))
        .put("speakers", JSONArray(speakers.map { it.toJson() }))
        .put("updated", updated)

    companion object {
        fun fromJson(o: JSONObject): CastState {
            val g = o.getJSONObject("group")
            val arr = o.getJSONArray("speakers")
            return CastState(
                GroupInfo(
                    g.optString("name"), g.optString("uuid"), g.optBoolean("exists"), g.optBoolean("playing"),
                    g.optBoolean("soundbar_solo", false),
                    if (g.isNull("soundbar_source")) null else g.optString("soundbar_source"),
                ),
                (0 until arr.length()).map { Speaker.fromJson(arr.getJSONObject(it)) },
                o.optString("updated", ""),
            )
        }
    }
}

/** Why a call failed. */
sealed class ApiError(message: String, cause: Throwable? = null) : Exception(message, cause) {
    /** No answer: server down, wrong address, no network, timeout. */
    class Unreachable(cause: Throwable) : ApiError("Can't reach the server", cause)
    class Unauthorized : ApiError("The server rejected the token")
    /** 4xx/5xx with the server's `{"error": ...}` text. */
    class Http(val code: Int, val reason: String) : ApiError("$reason (HTTP $code)")
    class BadResponse(cause: Throwable) : ApiError("Unreadable answer from the server", cause)
}
