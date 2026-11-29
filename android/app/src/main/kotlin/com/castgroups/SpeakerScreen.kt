package com.castgroups

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SpeakerScreen(repo: Repository, onSettings: () -> Unit, onAddWidget: () -> Unit = {}) {
    val ui by repo.ui.collectAsState()
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    LaunchedEffect(ui.message) {
        ui.message?.let {
            snackbar.showSnackbar(it)
            repo.consumeMessage()
        }
    }
    MaterialTheme {
        // Scaffold + TopAppBar apply the status bar / navigation bar insets (the activity is edge-to-edge).
        Scaffold(
            topBar = {
                TopAppBar(
                    title = { Text("Cast groups") },
                    actions = {
                        if (ui.loading) CircularProgressIndicator(Modifier.padding(8.dp).testTag("loading"), strokeWidth = 2.dp)
                        IconButton(onClick = { scope.launch { repo.refresh() } }) {
                            Icon(Icons.Default.Refresh, contentDescription = "Refresh")
                        }
                        IconButton(onClick = onSettings) {
                            Icon(Icons.Default.Settings, contentDescription = "Settings")
                        }
                    },
                )
            },
            snackbarHost = { SnackbarHost(snackbar) },
        ) { padding ->
            Column(Modifier.padding(padding).fillMaxSize()) {
                if (ui.unreachable) {
                    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth()) {
                        Text(
                            "Can't reach the server. Showing the last known state.",
                            color = MaterialTheme.colorScheme.onErrorContainer,
                            modifier = Modifier.padding(16.dp),
                        )
                    }
                }
                val state = ui.state
                state?.group?.soloMessage?.let { msg ->
                    Surface(color = MaterialTheme.colorScheme.tertiaryContainer, modifier = Modifier.fillMaxWidth()) {
                        Text(
                            msg, color = MaterialTheme.colorScheme.onTertiaryContainer,
                            modifier = Modifier.padding(16.dp).testTag("soundbar-solo"),
                        )
                    }
                }
                if (state == null) {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text(if (ui.loading) "Loading..." else "No data yet. Tap refresh once the server is reachable.")
                    }
                } else {
                    Box(Modifier.weight(1f)) { SpeakerList(
                        state,
                        onAll = { on -> scope.launch { repo.setAll(on) } },
                        onToggle = { id, on -> scope.launch { repo.setMembership(id, on) } },
                    ) }
                    androidx.compose.material3.OutlinedButton(
                        onClick = onAddWidget,
                        modifier = Modifier.fillMaxWidth().padding(16.dp).testTag("add-widget"),
                    ) { Text("Add widget to home screen") }
                }
            }
        }
    }
}

@Composable
private fun SpeakerList(state: CastState, onAll: (Boolean) -> Unit, onToggle: (String, Boolean) -> Unit) {
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            SwitchRow("All", null, state.allOn, enabled = true, tag = "switch-all") { onAll(it) }
            HorizontalDivider()
        }
        items(state.shown, key = { it.id }) { s ->
            when {
                s.anchor -> SwitchRow(s.name, "${s.model} - always on", true, enabled = false, tag = "switch-${s.id}") {}
                !s.online -> SwitchRow(s.name, "${s.model} - offline", s.inGroup, enabled = false, tag = "switch-${s.id}") {}
                else -> SwitchRow(s.name, s.model, s.inGroup, enabled = true, tag = "switch-${s.id}") { onToggle(s.id, it) }
            }
        }
    }
}

@Composable
private fun SwitchRow(title: String, subtitle: String?, checked: Boolean, enabled: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp).alpha(if (enabled || title == "All") 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodySmall)
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled, modifier = Modifier.testTag(tag))
    }
}
