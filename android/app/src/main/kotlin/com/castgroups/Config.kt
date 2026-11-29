package com.castgroups

import android.content.Context
import android.content.Intent

/**
 * Server URLs and bearer token: set by intent extras (`--es server ... --es tailnet ... --es token ...`) or in
 * settings, then remembered. [server] is the LAN URL and is tried first; [tailnet] (HTTPS through `tailscale serve`,
 * tailnet only) is tried when the LAN URL can't be reached, so the widget also works off home Wi-Fi.
 */
data class ServerConfig(val server: String, val token: String, val tailnet: String = "") {
    /** URLs to try, LAN first; blanks and duplicates dropped. */
    val urls: List<String> get() = listOf(server, tailnet).map { it.trim().trimEnd('/') }.filter { it.isNotEmpty() }.distinct()

    companion object {
        /** Remembers the URLs and token typed in settings. */
        fun save(context: Context, server: String, token: String, tailnet: String): ServerConfig {
            context.getSharedPreferences("config", Context.MODE_PRIVATE).edit()
                .putString("server", server.trim()).putString("token", token.trim()).putString("tailnet", tailnet.trim()).apply()
            return resolve(context, null)
        }

        const val DEFAULT_SERVER = "http://192.168.1.40:8391"
        const val DEFAULT_TAILNET = "https://desktop.example.ts.net:8447"

        fun resolve(context: Context, intent: Intent?): ServerConfig {
            val prefs = context.getSharedPreferences("config", Context.MODE_PRIVATE)
            for (key in listOf("server", "token", "tailnet")) {
                intent?.getStringExtra(key)?.let { prefs.edit().putString(key, it).apply() }
            }
            return ServerConfig(
                prefs.getString("server", DEFAULT_SERVER)!!.trimEnd('/'),
                prefs.getString("token", "")!!,
                prefs.getString("tailnet", DEFAULT_TAILNET)!!.trimEnd('/'),
            )
        }
    }
}
