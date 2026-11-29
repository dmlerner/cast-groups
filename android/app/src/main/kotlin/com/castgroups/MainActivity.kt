package com.castgroups

import android.content.Intent
import android.os.Bundle
import androidx.activity.compose.BackHandler
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private var repo by mutableStateOf<Repository?>(null)
    private var config by mutableStateOf(ServerConfig(ServerConfig.DEFAULT_SERVER, ""))
    private var inSettings by mutableStateOf(false)
    private var uiJob: kotlinx.coroutines.Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        configure(ServerConfig.resolve(this, intent))
        setContent {
            repo?.let { r ->
                if (inSettings) {
                    BackHandler { inSettings = false }
                    SettingsScreen(
                        repo = r, config = config,
                        onSave = { server, token, tailnet -> configure(ServerConfig.save(this, server, token, tailnet)) },
                        onBack = { inSettings = false },
                    )
                } else {
                    SpeakerScreen(
                        repo = r,
                        onAddWidget = { CastWidgetReceiver.requestPin(this) },
                        onSettings = { inSettings = true },
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        configure(ServerConfig.resolve(this, intent))
    }

    private fun configure(cfg: ServerConfig) {
        config = cfg
        val r = Repository.forContext(this, cfg)
        repo = r
        uiJob?.cancel()
        lifecycleScope.launch { r.refresh() }
        uiJob = lifecycleScope.launch {
            // Keep the home-screen widget in step with whatever the app changes.
            r.ui.collect { ui -> ui.state?.let { WidgetStore.onAppState(applicationContext, it, ui.unreachable) } }
        }
    }

    override fun onResume() {
        super.onResume()
        repo?.let { r -> lifecycleScope.launch { r.refresh() } }
    }
}
