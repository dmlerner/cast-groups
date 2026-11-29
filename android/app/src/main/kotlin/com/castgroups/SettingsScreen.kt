package com.castgroups

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

const val DELAY_MAX_MS = 200

/** Checks the server like the "test connection" line: health (no auth), then state (checks the token). */
fun testConnection(config: ServerConfig): String = try {
    val api = Api(config, 3000, 6000)
    if (!healthOk(api.health())) "Server answered, but it is not healthy"
    else {
        val n = api.state().speakers.size
        val via = if (api.answeredBy == config.urls.first()) "" else " (via ${api.answeredBy})"
        "Connected$via: $n speakers, token accepted"
    }
} catch (e: ApiError) {
    e.message ?: "Failed"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(repo: Repository, config: ServerConfig, onSave: (String, String, String) -> Unit, onBack: () -> Unit) {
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
        Scaffold(
            topBar = {
                TopAppBar(
                    title = { Text("Settings") },
                    navigationIcon = {
                        IconButton(onClick = onBack) { Icon(Icons.Default.ArrowBack, contentDescription = "Back") }
                    },
                )
            },
            snackbarHost = { SnackbarHost(snackbar) },
        ) { padding ->
            val speakers = ui.state?.speakers.orEmpty()
            LazyColumn(Modifier.padding(padding).fillMaxSize()) {
                item { ServerSection(config, onSave) }
                item { SectionTitle("Speakers") }
                if (speakers.isEmpty()) item { Text("No speakers yet.", Modifier.padding(16.dp)) }
                items(speakers.size, key = { speakers[it].id }) { i ->
                    val s = speakers[i]
                    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(
                            checked = !s.hidden,
                            onCheckedChange = { show -> scope.launch { repo.setSettings(s.id, hidden = !show) } },
                            modifier = Modifier.testTag("show-${s.id}"),
                        )
                        Column(Modifier.weight(1f)) {
                            Text(s.name, style = MaterialTheme.typography.titleMedium)
                            Text(if (s.hidden) "hidden in widget" else "shown in widget", style = MaterialTheme.typography.bodySmall)
                        }
                        IconButton(enabled = i > 0, onClick = { scope.launch { repo.setSettings(s.id, position = i - 1) } },
                            modifier = Modifier.testTag("up-${s.id}")) {
                            Icon(Icons.Default.KeyboardArrowUp, contentDescription = "Move ${s.name} up")
                        }
                        IconButton(enabled = i < speakers.size - 1, onClick = { scope.launch { repo.setSettings(s.id, position = i + 1) } },
                            modifier = Modifier.testTag("down-${s.id}")) {
                            Icon(Icons.Default.KeyboardArrowDown, contentDescription = "Move ${s.name} down")
                        }
                    }
                }
                item {
                    HorizontalDivider(Modifier.padding(top = 8.dp))
                    SectionTitle("Latency offsets")
                    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "Plays one click a second on \"${ui.state?.group?.name ?: "soundbar group"}\" " +
                                "(volume ${(CLICK_VOLUME * 100).toInt()}%). Stand between two speakers and move a slider " +
                                "until the clicks line up.",
                            style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f).padding(end = 8.dp),
                        )
                        if (ui.clicking) {
                            OutlinedButton(onClick = { scope.launch { repo.stopClicks() } }, modifier = Modifier.testTag("stop-clicks")) {
                                Text("Stop")
                            }
                        } else {
                            Button(onClick = { scope.launch { repo.playClicks() } }, modifier = Modifier.testTag("play-clicks")) {
                                Text("Play clicks")
                            }
                        }
                    }
                    Text(
                        "Delay added to each speaker so it lines up with the soundbar (0-$DELAY_MAX_MS ms). " +
                            "Drag, or type a number and press Done.",
                        style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                    )
                }
                items(speakers.filter { !it.anchor }, key = { "delay-" + it.id }) { s ->
                    DelayRow(s, s.id in ui.notApplied) { ms -> scope.launch { repo.setDelay(s.id, ms) } }
                }
                item {
                    OutlinedButton(
                        onClick = { scope.launch { repo.resetDelays() } },
                        modifier = Modifier.fillMaxWidth().padding(16.dp).testTag("reset-delays"),
                    ) { Text("Reset all to 0") }
                }
            }
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(start = 16.dp, top = 16.dp, bottom = 4.dp))
}

@Composable
private fun ServerSection(config: ServerConfig, onSave: (String, String, String) -> Unit) {
    var server by remember { mutableStateOf(config.server) }
    var token by remember { mutableStateOf(config.token) }
    var tailnet by remember { mutableStateOf(config.tailnet) }
    var result by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionTitle("Server")
        OutlinedTextField(server, { server = it }, label = { Text("Server URL (home Wi-Fi)") }, singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("server-url"))
        OutlinedTextField(tailnet, { tailnet = it }, label = { Text("Tailnet URL (when away; needs Tailscale on)") }, singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("server-tailnet"))
        OutlinedTextField(token, { token = it }, label = { Text("Token") }, singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("server-token"))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(onClick = { onSave(server, token, tailnet); result = "Saved" }, modifier = Modifier.testTag("server-save")) { Text("Save") }
            OutlinedButton(
                onClick = {
                    result = "Testing..."
                    val cfg = ServerConfig(server.trim().trimEnd('/'), token.trim(), tailnet.trim().trimEnd('/'))
                    scope.launch { result = withContext(Dispatchers.IO) { testConnection(cfg) } }
                },
                modifier = Modifier.testTag("server-test"),
            ) { Text("Test connection") }
        }
        if (result.isNotEmpty()) Text(result, modifier = Modifier.testTag("server-result"))
    }
}

@Composable
private fun DelayRow(s: Speaker, notApplied: Boolean, onSend: (Int) -> Unit) {
    // The slider/text follow the server's value (s.delayMs) except while the user is dragging or typing.
    var drag by remember(s.id) { mutableStateOf<Float?>(null) }
    var typed by remember(s.id) { mutableStateOf<String?>(null) }
    val shown = drag?.toInt() ?: s.delayMs
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
        Text(s.name, style = MaterialTheme.typography.titleMedium)
        Row(verticalAlignment = Alignment.CenterVertically) {
            Slider(
                value = shown.toFloat(),
                onValueChange = { drag = it; typed = null },
                onValueChangeFinished = { drag?.let { onSend(it.toInt()) }; drag = null },
                valueRange = 0f..DELAY_MAX_MS.toFloat(),
                modifier = Modifier.weight(1f).testTag("slider-${s.id}"),
            )
            OutlinedTextField(
                value = typed ?: shown.toString(),
                onValueChange = { t -> typed = t.filter(Char::isDigit).take(3) },
                singleLine = true,
                suffix = { Text("ms") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    typed?.toIntOrNull()?.let { onSend(it.coerceIn(0, DELAY_MAX_MS)) }
                    typed = null
                }),
                modifier = Modifier.width(110.dp).testTag("delay-${s.id}"),
            )
        }
        Text(
            "Server: ${s.delayMs} ms" + if (notApplied) " - saved, not applied to the speaker. Set it in the Google Home app." else "",
            style = MaterialTheme.typography.bodySmall,
            color = if (notApplied) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.testTag("server-delay-${s.id}"),
        )
    }
}
