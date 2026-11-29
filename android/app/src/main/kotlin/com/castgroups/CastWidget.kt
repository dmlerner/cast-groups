package com.castgroups

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.Switch
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.material3.ColorProviders
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.util.concurrent.TimeUnit

private val WidgetColors = ColorProviders(light = lightColorScheme(), dark = darkColorScheme())

/** Cache + the "offline" flag the widget draws from; all widget work goes through here, serialised by [lock]. */
object WidgetStore {
    private val lock = Mutex()
    private fun prefs(c: Context) = c.getSharedPreferences("widget", Context.MODE_PRIVATE)
    fun offline(c: Context) = prefs(c).getBoolean("offline", false)
    private fun setOffline(c: Context, v: Boolean) = prefs(c).edit().putBoolean("offline", v).apply()
    private fun repo(c: Context) = Repository.forContext(c, ServerConfig.resolve(c, null))

    /** The app has a (fresher) state: the widget mirrors it. */
    suspend fun onAppState(c: Context, s: CastState, unreachable: Boolean) {
        lock.withLock {
            if (offline(c) == unreachable && repo(c).cached() == s) return
            setOffline(c, unreachable)
        }
        redraw(c)
    }

    suspend fun refresh(c: Context) {
        lock.withLock {
            val r = repo(c)
            try {
                r.writeCache(withContext(Dispatchers.IO) { Api(ServerConfig.resolve(c, null)).state() })
                setOffline(c, false)
            } catch (e: ApiError) {
                setOffline(c, true)
            }
        }
        redraw(c)
    }

    /** [id] null means the "All" switch. Shows the change at once, redraws from the server's answer, rolls back on failure. */
    suspend fun toggle(c: Context, id: String?, on: Boolean) {
        val r = repo(c)
        val before = lock.withLock {
            val b = r.cached() ?: return
            r.writeCache(if (id == null) b.withAll(on) else b.withMembership(id, on))
            b
        }
        redraw(c)
        lock.withLock {
            val api = Api(ServerConfig.resolve(c, null))
            try {
                val s = withContext(Dispatchers.IO) { if (id == null) api.setAll(on) else api.setMembership(id, on) }
                r.writeCache(s)
                setOffline(c, false)
            } catch (e: ApiError) {
                r.writeCache(before)
                setOffline(c, true)
            }
        }
        redraw(c)
    }

    /** A live Glance session does not rerun provideGlance on updateAll; bumping the widget's state forces a recomposition. */
    suspend fun redraw(c: Context) {
        val ids = androidx.glance.appwidget.GlanceAppWidgetManager(c).getGlanceIds(CastWidget::class.java)
        ids.forEach { gid ->
            updateAppWidgetState(c, gid) { it[androidx.datastore.preferences.core.longPreferencesKey("tick")] = System.nanoTime() }
        }
        CastWidget().updateAll(c)
    }

    fun schedule(c: Context) {
        val wm = WorkManager.getInstance(c)
        wm.enqueueUniquePeriodicWork(
            "cast-widget-refresh", ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<RefreshWorker>(15, TimeUnit.MINUTES).build(),
        )
    }

    fun refreshSoon(c: Context) {
        WorkManager.getInstance(c).enqueueUniqueWork("cast-widget-refresh-now", ExistingWorkPolicy.REPLACE, OneTimeWorkRequestBuilder<RefreshWorker>().build())
    }
}

class RefreshWorker(c: Context, p: WorkerParameters) : CoroutineWorker(c, p) {
    override suspend fun doWork(): Result {
        WidgetStore.refresh(applicationContext)
        return Result.success()
    }
}

class CastWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = CastWidget()

    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        WidgetStore.schedule(context)
    }

    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        WidgetStore.schedule(context)
        WidgetStore.refreshSoon(context) // on add, and whenever the system asks
    }

    companion object {
        fun requestPin(context: Context) {
            val m = AppWidgetManager.getInstance(context)
            if (m.isRequestPinAppWidgetSupported) m.requestPinAppWidget(ComponentName(context, CastWidgetReceiver::class.java), null, null)
        }
    }
}

private val IdKey = ActionParameters.Key<String>("id")
private val OnKey = ActionParameters.Key<Boolean>("on")

class ToggleAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[IdKey]?.takeIf { it.isNotEmpty() }
        WidgetStore.toggle(context, id, parameters[OnKey] ?: return)
    }
}

class RefreshAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) = WidgetStore.refresh(context)
}

class NoopAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {}
}

class CastWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Single

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            androidx.glance.currentState<androidx.datastore.preferences.core.Preferences>() // recompose on every redraw()
            val state = Repository.forContext(context, ServerConfig.resolve(context, null)).cached()
            GlanceTheme(colors = WidgetColors) { Content(state, WidgetStore.offline(context)) }
        }
    }

    @androidx.compose.runtime.Composable
    private fun Content(state: CastState?, offline: Boolean) {
        Column(GlanceModifier.fillMaxSize().background(GlanceTheme.colors.surface).cornerRadius(20.dp).padding(8.dp)) {
            Row(GlanceModifier.fillMaxWidth().height(34.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(GlanceModifier.defaultWeight().clickable(actionStartActivity<MainActivity>())) {
                    Text(
                        state?.group?.name ?: "Cast groups", maxLines = 1,
                        style = TextStyle(color = GlanceTheme.colors.onSurface, fontWeight = FontWeight.Bold, fontSize = 15.sp),
                    )
                    if (offline) Text("offline", style = TextStyle(color = GlanceTheme.colors.error, fontSize = 11.sp))
                }
                if (state != null) {
                    Text("All", style = TextStyle(color = GlanceTheme.colors.onSurface, fontSize = 14.sp))
                    Switch(
                        checked = state.allOn, text = "",
                        onCheckedChange = actionRunCallback<ToggleAction>(actionParametersOf(IdKey to "", OnKey to !state.allOn)),
                    )
                }
                Image(
                    ImageProvider(android.R.drawable.ic_popup_sync), "Refresh",
                    colorFilter = ColorFilter.tint(GlanceTheme.colors.onSurface),
                    modifier = GlanceModifier.size(32.dp).padding(4.dp).clickable(actionRunCallback<RefreshAction>()),
                )
            }
            state?.group?.soloMessage?.let { msg ->
                Text(
                    msg, maxLines = 3, modifier = GlanceModifier.fillMaxWidth().padding(horizontal = 2.dp, vertical = 2.dp),
                    style = TextStyle(color = GlanceTheme.colors.tertiary, fontSize = 12.sp),
                )
            }
            if (state == null) {
                Box(GlanceModifier.fillMaxSize().clickable(actionRunCallback<RefreshAction>()), contentAlignment = Alignment.Center) {
                    Text("No data yet. Tap refresh.", style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp))
                }
            } else {
                LazyColumn(GlanceModifier.fillMaxSize()) {
                    items(state.shown, itemId = { it.id.hashCode().toLong() }) { s -> SpeakerRow(s) }
                }
            }
        }
    }

    @androidx.compose.runtime.Composable
    private fun SpeakerRow(s: Speaker) {
        val enabled = s.online && !s.anchor
        val action = if (enabled) actionRunCallback<ToggleAction>(actionParametersOf(IdKey to s.id, OnKey to !s.inGroup))
        else actionRunCallback<NoopAction>()
        val color = if (s.online) GlanceTheme.colors.onSurface else GlanceTheme.colors.outline
        Row(GlanceModifier.fillMaxWidth().height(34.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (s.online) s.name else "${s.name} (offline)", maxLines = 1, modifier = GlanceModifier.defaultWeight(),
                style = TextStyle(color = color, fontSize = 14.sp),
            )
            Spacer(GlanceModifier.width(4.dp))
            Switch(checked = s.inGroup || s.anchor, text = "", onCheckedChange = action)
        }
    }
}
