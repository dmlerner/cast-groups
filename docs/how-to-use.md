# Cast groups: how to use it

**Setup, once:** long-press the Pixel 8 home screen, then Widgets, then **Cast groups**, and drag the widget out.

**Day to day:**
- Cast music (YouTube Music, Spotify, etc.) to the speaker group **"soundbar group"** instead of to "soundbar".
  The soundbar is always in that group.
- In the widget, **All** turns every speaker on or off. Each row toggles one speaker. A speaker you turn on
  starts playing within 1-2 s. If you turn one off while music plays, it goes quiet at once and leaves the group
  when playback stops. Pulling it out mid-song would stop the music everywhere, which is a Google limitation.
- The widget scrolls if not every speaker fits.

**Latency offsets:** open the app, tap the gear, and use **Latency**. Each speaker has 0-200 ms; a higher number makes
that speaker play later. This is the same setting as the Google Home app's "group delay correction".
To tune by ear, tap **Play clicks** at the top of that section: "soundbar group" plays one click a second for a minute at
20% volume (every speaker in it; their old volumes come back when it ends or you tap **Stop**). Stand between the
soundbar and a speaker and move that speaker's slider until the two clicks sound like one. It refuses if anything in
the group is already playing (or the TV is using the soundbar). If a change doesn't seem to take while it plays, tap
Stop and Play clicks again.
In settings you can also hide speakers from the widget and reorder them.

**Limits:**
- Away from home it works when Tailscale is on on the phone (it falls back to `https://desktop.example.ts.net:8447`; both addresses are in settings). The backend runs on the desktop (`castgroupsd`, port 8391), so it needs the desktop to be on.
- TV sound (what the 77 plays over HDMI) doesn't go to the other speakers; only music you cast does.
- The phone's **Play Supermix** button (HA "Play Supermix on WiiM") starts My Supermix on **"soundbar group"**, so
  the speakers you have toggled on play along (since 2026-11-19, CAST-gqsgq7). It takes about 15 s to start. If the
  desktop backend is down it falls back to the WiiM's own preset 1: soundbar only, as before.
- The office bathroom stereo pair is one toggle ("office bathroom pair"): both speakers join together and stay a stereo pair.

**Home Assistant:** each speaker is also a switch there, `switch.cast_group_<speaker>`, plus `switch.cast_group_all`
(say "turn on cast group kitchen display"). Details: `docs/home-assistant.md`.
