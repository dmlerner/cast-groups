package com.castgroups

import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Client for docs/api.md. Blocking: call from Dispatchers.IO. Throws [ApiError]. */
class Api(private val config: ServerConfig, private val connectTimeoutMs: Int = 4000, private val readTimeoutMs: Int = 10000) {
    /** GET /api/health (no auth). Returns the raw JSON body. */
    fun health(): String = request("GET", "/api/health", auth = false)

    fun state(): CastState = parseState(request("GET", "/api/state"))

    fun setMembership(id: String, inGroup: Boolean): CastState =
        parseState(request("POST", "/api/speakers/$id/membership", JSONObject().put("in_group", inGroup)))

    fun setAll(inGroup: Boolean): CastState =
        parseState(request("POST", "/api/all", JSONObject().put("in_group", inGroup)))

    fun setDelay(id: String, delayMs: Int): DelayResult =
        parseDelay(request("POST", "/api/speakers/$id/delay", JSONObject().put("delay_ms", delayMs)))

    fun setSettings(id: String, hidden: Boolean? = null, position: Int? = null): CastState {
        val b = JSONObject()
        hidden?.let { b.put("hidden", it) }
        position?.let { b.put("position", it) }
        return parseState(request("POST", "/api/speakers/$id/settings", b))
    }

    /** POST /api/test-click: a click track on the group, to tune delays by ear. */
    fun playClicks(seconds: Int, volume: Double) {
        request("POST", "/api/test-click", JSONObject().put("seconds", seconds).put("volume", volume))
    }

    fun stopClicks() {
        request("POST", "/api/test-click/stop", JSONObject())
    }

    private fun parseDelay(text: String): DelayResult = try {
        parseDelayResult(text)
    } catch (e: JSONException) {
        throw ApiError.BadResponse(e)
    }

    private fun parseState(text: String): CastState = try {
        CastState.fromJson(JSONObject(text))
    } catch (e: JSONException) {
        throw ApiError.BadResponse(e)
    }

    /** The base URL that answered the last request, or null before the first answer. */
    @Volatile var answeredBy: String? = null
        private set

    /**
     * Tries each of [ServerConfig.urls] (LAN first, then tailnet) until one answers; only "unreachable" moves on to
     * the next, an HTTP error is final. The URL that last answered (in this process) is tried first, so off home
     * Wi-Fi each call doesn't wait for the LAN timeout again. Every request is idempotent, so a retry is safe.
     */
    private fun request(method: String, path: String, body: JSONObject? = null, auth: Boolean = true): String {
        val urls = config.urls
        val order = lastGood.takeIf { it in urls }?.let { listOf(it) + (urls - it) } ?: urls
        var last: ApiError.Unreachable? = null
        for (base in order) {
            try {
                return requestOnce(base, method, path, body, auth).also { lastGood = base; answeredBy = base }
            } catch (e: ApiError.Unreachable) {
                last = e
            } catch (e: ApiError) {
                lastGood = base; answeredBy = base
                throw e
            }
        }
        throw last ?: ApiError.Unreachable(IOException("no server URL set"))
    }

    private fun requestOnce(base: String, method: String, path: String, body: JSONObject?, auth: Boolean): String {
        val conn = try {
            URL(base + path).openConnection() as HttpURLConnection
        } catch (e: IOException) {
            throw ApiError.Unreachable(e)
        }
        try {
            conn.requestMethod = method
            conn.connectTimeout = connectTimeoutMs
            conn.readTimeout = readTimeoutMs
            if (auth) conn.setRequestProperty("Authorization", "Bearer ${config.token}")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = conn.responseCode
            val text = (if (code < 400) conn.inputStream else conn.errorStream)?.bufferedReader()?.readText() ?: ""
            if (code == 401) throw ApiError.Unauthorized()
            if (code >= 400) {
                val reason = try { JSONObject(text).optString("error", "") } catch (e: JSONException) { "" }
                throw ApiError.Http(code, reason.ifEmpty { "error" })
            }
            return text
        } catch (e: IOException) {
            throw ApiError.Unreachable(e)
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        /** Base URL that last answered, shared by every [Api] in this process (the widget makes a new one per tap). */
        @Volatile internal var lastGood: String? = null
    }
}

/** True when a health body says `"ok": true`. */
fun healthOk(body: String): Boolean = Regex("\"ok\"\\s*:\\s*true").containsMatchIn(body)

/** Answer of POST .../delay: the state, and whether the device really got the value (docs/api.md; absent = true). */
data class DelayResult(val state: CastState, val applied: Boolean)

fun parseDelayResult(text: String): DelayResult {
    val o = JSONObject(text)
    return DelayResult(CastState.fromJson(o), o.optBoolean("applied", true))
}
