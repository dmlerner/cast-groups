# castgroupsd API (contract, v1)

The Android app and the backend are built against this file. Change it here first, in the same commit as the code.

- Base URL on the LAN: `http://192.168.1.40:8391`. On the tailnet (HTTPS, `tailscale serve`, tailnet only): `https://desktop.example.ts.net:8447`, same API and token. The app tries the LAN URL first, then the tailnet one.
- Every request carries `Authorization: Bearer <token>`; the token is the content of `~/.config/cast-groups/token`
  (the backend makes it on first start, chmod 600). Wrong or missing token: 401.
- JSON in, JSON out. Errors: `{"error": "<short reason>"}` with a 4xx/5xx status.
- A speaker's `id` is its cast id from mDNS (32 hex chars). A stereo pair is one speaker whose `id` is the pair's uuid.

## GET /api/state

```json
{
  "group": {"name": "soundbar group", "uuid": "….", "exists": true, "playing": false,
            "soundbar_solo": false, "soundbar_source": null},
  "speakers": [
    {"id": "c3eb844accb90f27ab7fb8c58d3a7c14", "name": "soundbar", "model": "WiiM Amp Ultra",
     "anchor": true, "online": true, "in_group": true, "delay_ms": 0, "hidden": false},
    {"id": "16530f4b3b7e26d361b7d615c40d1c40", "name": "kitchen display", "model": "Google Nest Hub",
     "anchor": false, "online": true, "in_group": false, "delay_ms": 0, "hidden": false}
  ],
  "updated": "2026-11-15T19:00:00Z"
}
```

- `anchor`: the soundbar. It is always in the group and cannot be toggled (400 if tried).
- `in_group` is read back from the device (`eureka_info` → `multizone.groups`), not remembered.
- `hidden`: not offered in the widget. Defaults: both Chromecasts with Google TV (`77`, `55 office`).
  The LG TV's built-in cast (no multizone) is never listed.
  Order of `speakers` is the display order: the anchor first, then by name (a stored `position` wins later).
- `delay_ms`: the speaker's group delay correction (device `audio_output_delay` µs / 1000).
- `online`: its `eureka_info` answered just now on its last known address (an mDNS goodbye alone does not make it offline). Offline speakers are listed with `in_group: false`.
- `group.exists`: some device reports the group's uuid. `group.playing`: a cast session on the group is
  PLAYING, BUFFERING or PAUSED (an app left up after a stop does not count).
- A stereo pair is one speaker (`id` = pair uuid, model `<model> (stereo pair)`). Toggling it joins/leaves both halves
  and keeps the pair; its `in_group` is true only when both halves are in. Its delay is set on both halves.
- `group.soundbar_source`: what the soundbar (WiiM) is playing, in words, or `null` when it is not playing or did
  not answer: `"YouTube Music"` (a WiiM preset or service: its `vendor`), `"TV sound"` (HDMI), `"Spotify Connect"`,
  `"AirPlay"`, `"Bluetooth"`, `'a cast to "soundbar"'` (Google Cast, WiiM mode 5, whether cast to the soundbar or to
  the group), ... From the WiiM's `getPlayerStatus` (`status` `play`, `mode`, `vendor`).
- `group.soundbar_solo`: the soundbar is playing something other than the group's cast (a preset, the TV, a cast
  straight to "soundbar"), so the speakers toggled on are not playing along. `false` while the group's own cast plays
  (WiiM mode 5 and `group.playing`). The widget then says "Soundbar is playing <source> by itself. Speakers only join
  music cast to "soundbar group"."

## POST /api/speakers/{id}/membership

Body `{"in_group": true}`. Joins or leaves the managed group, waits until the device confirms, answers with the
same body as `GET /api/state`. Offline speaker: 409. Unknown id: 404. Anchor: 400. The device refused
or the token was rejected twice: 502. The device did not confirm within 6 s: 504.
Turning a speaker on also joins the soundbar if it is not in the group yet (unless the TV is using it: WiiM on HDMI
and playing; then the backend joins it a few seconds after the TV stops).
While the group is playing, `false` mutes the speaker instead (leaving would stop the whole group) and it leaves
when playback stops; the state already reports it `in_group: false`. Turning it back on before then just unmutes it.
The muted list survives a restart (`~/.local/share/cast-groups/pending_leave.json`).

## POST /api/all

Body `{"in_group": true}`. Every non-hidden, online, non-anchor speaker joins (or leaves); the soundbar stays,
so "all off" is the soundbar alone in the group. Answers with the state (a speaker that failed shows its read-back).

## POST /api/speakers/{id}/delay

Body `{"delay_ms": 40}`. Sets the speaker's group delay correction. Allowed range: integer 0-200 ms (the Home app's
range; the device itself accepts anything). The backend writes it with `POST /setup/multizone/set_audio_output_delay
{"delay": ms*1000}` and reads back `multizone.audio_output_delay` (docs/cast-local-api.md, "Delay"; verified on every
device type 2026-11-15). Answers with the state plus `"applied": bool`:
`true` = written to the device and read back, `false` = stored by the backend but NOT applied (speaker offline, no
token, or read-back mismatch); the app then says so and offers the Google Home app as the manual way. `applied` may be absent (treat as `true`). The state's
`delay_ms` is the stored value either way. Only this response carries `applied` (GET /api/state does not).
Out-of-range or non-integer `delay_ms`: 400 (nothing is sent). Unknown id: 404. The value is also kept in
`settings.json`, and the state shows it for an offline speaker.

## POST /api/speakers/{id}/settings

Body with any of `{"hidden": true, "position": 3}`. Stored in the backend's `~/.config/cast-groups/settings.json`.
`position` is a non-negative integer (lower = earlier; the anchor stays first). Answers with the state; bad values 400,
unknown id 404. Hidden speakers are skipped by `POST /api/all`.

## POST /api/play/ytmusic

Starts a YouTube Music playlist on the managed group ("soundbar group": the soundbar plus whatever is toggled on), the
way the YouTube Music app casts (castgroups/ytmusic.py). Body optional: `{"list": "<playlist id>", "video": "<video id>"}`;
`list` defaults to My Supermix (`RDTMAK5uy_kset8DisdE7LSD4TNjEVvrKRTmG7a56sY`, contents per account), an empty `video`
starts at the list's first track. Replaces whatever the group is casting. Takes ~15 s (app launch + buffering).
200 `{"ok": true, "group": "soundbar group", "list": ..., "video": "<playing id>", "title": ..., "state": "BUFFERING"|"PLAYING"}`;
400 bad ids; 409 group not on the network; 502 `{"error": ...}` if YouTube Music did not start or nothing played within 20 s.
Used by HA's Play Supermix button (docs/home-assistant.md).

## POST /api/test-click

Body (all optional) `{"seconds": 20, "volume": 0.2}`. A sync helper for tuning delays by ear: casts a click track (one
sharp click per second, 0.25 s into each second; a WAV the backend generates) to the managed group. Every member is set
to `volume` first and gets its old volume back when the track stops. Answers
`{"playing": true, "group": "soundbar group", "seconds": 20, "volume": 0.2}`. It stops by itself a few seconds after
the track ends. A second start replaces the running one.
`seconds`: integer 1-120 (default 20). `volume`: above 0, at most 1 (default 0.2). Bad values: 400.
Refused with 409 (nothing changed) when the group is not on the network, when any member is already playing something
(`"gym display is already playing Spotify"`), or when the soundbar is in the group and the TV uses it or it plays on its
own (a WiiM preset). A member that cannot be asked: 502.
For agents' tests only: `"group": "cg-test..."` plays on that test group instead (any other name: 400).
The speakers fetch the WAV from `GET /click/<random>.wav` on the LAN address, without the bearer token; the path is
valid only while that track runs (404 otherwise).

## POST /api/test-click/stop

No body. Stops the click track (only if the group still plays it: a cast Alex started since is left alone) and puts
the volumes back. Answers `{"playing": false}`, also when nothing was playing.

## GET /api/health

`{"ok": true, "version": "…", "tokens_age_s": 1234}`. No auth. For the app's "can I reach the server" check.
