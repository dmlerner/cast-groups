# Cast local API: what was learned (spikes, 2026-11-15)

Exact device calls are added by the spike tickets; this section is from CAST-7dwu5t (tokens).
No token value ever goes in this file, the repo, a log or a ticket.

## Local auth tokens

- **Fetch:** `glocaltokens` 0.7.6 (`GLocalAuthenticationTokens`) with username `you@example.com` and the Google master
  token read at run time from `~/.config/google-keep/.master_token`; `get_homegraph()` returns every Home device
  with `local_auth_token`. The master token worked as is (no renewal needed).
  - Quirk: glocaltokens 0.7.6 refuses to use `master_token` unless `password` is also non-None (it only checks, never
    uses it when a master token is set). `tokens.py` passes `password="unused"`.
  - Do not use `get_google_devices()`: it silently drops devices whose token does not look like a Google Home token
    and needs its own mDNS pass. `tokens.py` reads the home graph directly.
  - `android_id` is generated once and kept in `~/.local/share/cast-groups/android_id` so Google sees one stable client.
- **Code:** `backend/castgroups/tokens.py` (`load()`, `token_map()`, `get_token(name_or_cast_id)`),
  `backend/castgroups/discover.py` (mDNS), `backend/run tokens` (name, model, home-graph id, has-token, age; no values),
  `backend/run probe` (same plus an authenticated GET on each device that has a token).
- **Cache:** `~/.local/share/cast-groups/tokens.json` (0600, `fetched_at` + devices). `load()` refetches when older than
  12 h or on `--refresh`. Callers should also refetch on a 401.
- **Lifetime:** not observable in one session (unknown).
  Treat as rotating; the 12 h refresh plus refetch-on-401 covers it (plan.md risk 5).
- **Time cost:** the home graph has ~120 entries (lights, scenes, thermostat...),
  only about 15 are Cast devices with a token.

## Which devices have a token (home graph, 2026-11-15)

Yes: soundbar (**the WiiM does get one**, so plan.md risk 1 did not happen and no Ask Alex was filed), 77, 55 office,
bedroom speaker, Hallway Bathroom speaker, office display, Master bath display, kitchen display, Garage display2,
gym display, Entryway Display, `office bathroom pair`.
Stale entries that also have a token and are not on the LAN: `55 Chromecast`, `Lg tv`, `Living Room TV` (ignore).
**No individual entries** for `office bathroom speaker` / `office bathroom r`: the home graph has only the pair
(`office bathroom pair`), and that one token worked on both members (`.170` and `.24`).
The LG TV (`[LG] webOS TV...`) is not in the home graph with a token and does not do multizone anyway.

## Mapping home-graph names/ids to mDNS cast ids

- The home-graph `device_info.agent_info.unique_id` (uppercase 32 hex, e.g. soundbar `CA897B...`) is **not** the mDNS
  `id` TXT record (lowercase 32 hex, e.g. soundbar `c3eb84...`) used in `docs/devices.md`. They never match.
- **Match on the friendly name**: home-graph `device_name` == mDNS TXT `fn` == Google Home name, case-insensitively.
  This works for every device in devices.md. (`discover.mdns_ips()` returns `{mdns id: (fn, ip)}`.)
- Pair: mDNS advertises `office bathroom pair` (the group) at the leader's IP (`.170`); the token under that name is
  the one to use for both members.
- Key the backend's own state on the mDNS cast id (stable) and look tokens up by name.

## Authenticated GET proof (`GET https://<ip>:8443/setup/bluetooth/status`, header `cast-local-authorization-token`)

| Device | without header | with token | note |
|---|---|---|---|
| Nest Mini (bedroom speaker) | 401 | **200** | also `bluetooth/get_bonded`, `offer`, `configured_networks`, `scan_results`, `assistant/alarms`: 401 -> 200; a made-up token stays 401 |
| Google Home (Hallway Bathroom speaker) | - | **200** | |
| Google Home pair (`.170` leader) | - | **200** | `.24` (right speaker) answers 200 even without a header |
| Nest Hubs: office, Master bath, kitchen, Garage2, gym, Entryway | - | **200** | |
| WiiM Amp Ultra (soundbar) | 404 | 404 | path does not exist on the WiiM |
| Chromecast with Google TV (77, 55 office) | 404 | 404 | path does not exist |

**Correction to devices.md:** the "401 on `assistant/alarms` and `bluetooth/status`" row only holds for Google speakers
and displays. On the WiiM and the Chromecasts with Google TV both are **404**, with or without a token.

### Exception: tokens on the WiiM and the Chromecast with Google TV are unproven

On the soundbar and on `77` I found **no GET path that is gated by the token**: `eureka_info`, `supported_timezones`
answer 200 with no header; `multizone/join_group`, `multizone/leave_group`, `set_eureka_info` answer 405 with no
header, a made-up token, or the real token (the same); every gated path of the speakers is 404. So a token for these
devices is fetched, but whether they enforce it, and whether that token is accepted, can only be seen with a POST.
For the join/leave spike (CAST-grhpyj): on the soundbar try `join_group` with the token header first, and if it
answers the same without the header, the soundbar simply does not require one. Do not POST to the soundbar while the TV
is in use (CLAUDE.md rules).

# Join and leave a group (CAST-grhpyj, 2026-11-15 11:05-11:15 PST)

Scripts: `backend/spike/` (`mz.py` helpers, `join_leave.py`, `live.py`, `soundbar.py`), run as
`backend/run spike <name> [args]`. Devices used: gym display (.110), Garage display2 (.239), Entryway Display (.207),
soundbar (.214), 77 (.210). `office bathroom pair` was never touched (still uuid `287fc938-...`, leader `.170`).

## The calls (they worked on the first try; no fallback from plan.md Risk 2 was needed)

```
POST https://<ip>:8443/setup/multizone/join_group
  cast-local-authorization-token: <that device's token>      (by friendly name, castgroups.tokens)
  content-type: application/json
  {"uuid": "<uuid4>", "name": "<group name>", "leader": ""}
-> 200, empty body, ~0.15-0.2 s

POST https://<ip>:8443/setup/multizone/leave_group
  (same headers)
  {"uuid": "<uuid>"}
-> 200, empty body, ~0.15 s. Idempotent: leaving a group the device is not in is also 200.

Without the header, both answer 401 with an empty body, on every device kind, including the WiiM and 77.
```

- **Tokens on the WiiM and the Chromecast with Google TV are now proven:** `join_group`/`leave_group` on `soundbar`
  and on `77` are 401 without the header and 200 with the token (the CAST-7dwu5t open question).
- A group is created implicitly by the first `join_group` with a new uuid; there is no create call. The same uuid +
  name sent to each member makes them one group. `"multichannel_group"` need not be sent (Google devices then
  report `false`, the WiiM and 77 report it absent/`null`).
- Not tried, because unnecessary: body without `leader`, port 8008/http.

## Read-back

`GET https://<ip>:8443/setup/eureka_info?params=multizone` (no token) right after the POST already shows it:

```
gym (leader)   {"name": "cg-test-1", "uuid": "8ffba15e-...", "leader": "", "elected_leader": "self",
                "cast_port": 32182, "multichannel_group": false}
garage         {... "elected_leader": "[::ffff:c0a8:16e]:10001", "cast_port": null ...}   (c0a8016e = 192.168.1.110)
soundbar       {... "elected_leader": "192.168.1.110:10001", "cast_port": null, no multichannel_group}
```

- mDNS: `avahi-browse -rtp _googlecast._tcp` shows `Google-Cast-Group-<uuid without dashes>` with `fn=<group name>`,
  at the **leader's** IP and its `cast_port` (e.g. `.110:32182`), about 1 s after the join. pychromecast
  `get_listed_chromecasts(friendly_names=[name])` finds it as `cast_type=group` and can play to it.
- `elected_leader` is `"self"` on the leader, `<leader ip>:10001` on the others; `leader` stays `""`.
  Members that are not the leader have `cast_port: null`.
- **Leader failover:** when the leader (gym) left a 2-member group, the other member (garage) became `self` leader at
  once and mDNS moved the group to `.239` **on the same port** (32182).
- `cast_port` is chosen per group creation (32116, 32139, 32173, 32182, 32210, ... seen), so find the group by uuid/name
  in mDNS, never by a remembered port.
- With soundbar + gym, **the Nest Hub became leader** even though the soundbar joined first.
- After the last member leaves, the group is gone from `eureka_info` at once and from mDNS within ~3 s
  (avahi; zeroconf in `discover.mdns_ips()` no longer saw it either).
- `dynamic_groups` stayed `[]` on every device all along (that is the cloud's "expand playback" feature; unused here).
- pychromecast `MultizoneController(<group uuid>)` on the group connection reports members as device uuids =
  the mDNS `id` with dashes (`d001e4ff-fd93-e9b2-09c6-1ce3968991fd` = gym), with `member_added`/`member_removed` events.

## One-member groups: yes

A group with only gym display in it exists, advertises in mDNS (`fn=cg-test-1`, gym's IP) and pychromecast connects
to it as a group. Same for the soundbar alone (it is its own leader then, `cast_port` 32139). So the managed group can
be "the soundbar alone" when every toggle is off.

## Live changes during playback (`backend/spike/live.py`, gym + Garage, volume 0.1, ~15 s each run)

- **Join while playing works.** Entryway Display joined a playing 2-member group: `member_added` after 0.35 s, its own
  receiver showed `Default Media Receiver` after 1.2 s (runs 3 and 5) / 2.2 s (run 4); the group kept playing.
- **Leave while playing stops the whole group.** When Entryway (not the leader) left, within 1 s the leader dropped the
  HTTP stream, the group's media session ended (`player_state UNKNOWN`, `app None`) and **all** members went back to
  `Backdrop`. Seen in both runs that tried it (runs 3 and 4). `member_removed` arrived ~5 s later.
- **Mute instead works.** `set_volume_muted(True)` on the member's own Cast connection (pychromecast, port 8009) while
  the group plays: the group keeps playing on the others, the member stays in the group, muted (run 5).
  So the backend's "toggle off" must be: **if the group is playing, mute that speaker and leave once the group is idle,
  then unmute it**; if not playing, leave at once. "Toggle on" is a plain join (unmute first if it was muted).

## Soundbar (TV was off, WiiM paused on HDMI; `backend/spike/soundbar.py`)

- Joined a group with gym display (token required, see above), group advertised at gym's IP, played 10 s at volume 0.1:
  HA `media_player.soundbar` went `playing` (pywiim shows source `Bluetooth` while it plays a cast), the WiiM's Cast
  status `Default Media Receiver`. Left: 200 each; source put back to `HDMI` with HA `media_player.select_source`
  (the WiiM was `idle` on HDMI afterwards instead of `paused`). Volume put back to 0.64.
- Oddity: in the first run the WiiM's volume read **0.00** for the whole playback (Cast status and HA) although it was
  set to 0.10 just before; in the second run it stayed 0.10. The backend should not assume the WiiM's volume survives a
  group cast; worth watching in the end-to-end ticket.

## Every group uuid created (all deleted; every device shows `"groups": []` again)

| uuid | name | members | what |
|---|---|---|---|
| 8ffba15e-4334-44ee-97e5-d9fdbd36e91d | cg-test-1 | gym, Garage | first join/leave, one-member, failover |
| e00edd91-60cf-4726-be97-00b394e17586 | cg-test-e00e | none | live.py crashed before joining |
| d6475f8f-96bd-4a9b-a48a-2e03c9e1cbbf | cg-test-d647 | gym, Garage | live.py run 2 (script bug, cleaned up) |
| 5794ee6e-9c17-4cbc-b2fb-36b4b6d95f17 | cg-test-5794 | gym, Garage, Entryway | live run 3 (join + leave) |
| 29c0... (rest not logged) | cg-test-29c0 | gym, Garage, Entryway | live run 4 (join + leave) |
| 0b49... (rest not logged) | cg-test-0b49 | gym, Garage, Entryway | live run 5 (join + mute) |
| 624463c5-f50f-4517-8d57-f49a80d431bd | cg-test-6244 | soundbar | token check |
| fbadce7d-a118-4571-992e-ae365fa854b6 | cg-test-fbad | 77 | token check |
| 9913ab27-ea10-415e-89aa-dc514ebf78f2 | cg-test-9913 | soundbar, gym | soundbar playback 1 |
| e0cb2b29-7be2-4d13-a985-d8519b7714cf | cg-test-e0cb | soundbar, gym | soundbar playback 2 |
| 64a26e97-875d-43eb-84de-67f385b6ebc7 | cg-test-64a2 | gym | join_leave.py |

HA's cast integration auto-added `media_player.cg_test_1`, `_d647`, `_5794`, `_29c0`, `_0b49`, `_9913`, `_e0cb`,
`_64a2`; they were removed on 2026-11-15 (CAST-fdlzjp) with the websocket call
`config/device_registry/remove_config_entry` per device (cast allows it; the entities went with their devices).

# castgroupsd against the real speakers (CAST-fdlzjp, 2026-11-15 11:26-11:34 PST)

**The managed group: `soundbar group`, uuid `6ca48740-a879-4e5e-b795-96893a1decd3`** (made once, kept in
`~/.config/cast-groups/settings.json`). It is meant to stay: "all off" leaves it as the soundbar alone.
HA's cast integration picked it up as `media_player.soundbar_group`. No other group was created by this ticket.

- Membership through the API (`backend/run serve`): gym on -> gym + soundbar in the group in ~1 s (gym became leader);
  gym off -> gym `groups: []`; `POST /api/all` true -> all 9 non-hidden speakers + soundbar joined in ~2 s, nothing made
  a sound; false -> only the soundbar left in it (~1.3 s). The office bathroom pair and both Chromecasts were untouched.
- With the soundbar alone in the group first, the soundbar stayed leader when others joined (group at `.214:32146`),
  unlike the spike where gym was elected.
- **Mute-while-playing, live** (soundbar + gym + Garage at volume 0.1, ~9 s of audio): `in_group: false` for Garage
  while playing -> Garage muted, still a member, group kept playing on all three; the state reported it out and
  `playing: true`. After `stop`, Garage left and was unmuted on the next tick (4 s later).
- **After a stop the Default Media Receiver stays up for ~25 s with media `IDLE`** (and the group's MEDIA_STATUS can be
  an empty list, which pychromecast does not store). So "playing" = an app is up **and** its media is
  PLAYING/BUFFERING/PAUSED (`castctl.py`); judging by the app alone kept speakers muted until the app timed out.
- pychromecast `get_listed_chromecasts(friendly_names=L)` **removes found names from `L`**: pass a copy.

# Delay: `multizone.audio_output_delay` (CAST-flqtbd, 2026-11-15 11:20-11:40 PST)

Script: `backend/spike/delay.py` (`backend/run spike delay get|set|demo|probe ...`).

## Read (works)

`GET https://<ip>:8443/setup/eureka_info?params=multizone` (no token needed) returns
`{"multizone": {"audio_output_delay": 0.0, "audio_output_delay_hdmi": 0.0, "audio_output_delay_oem": <float>, ...}}`.
Floats, **microseconds** by the look of the OEM values (soundbar `-143000.0`, bedroom Nest Mini `24700.0`, others `0.0`).
`audio_output_delay` was `0.0` on gym display, soundbar, bedroom speaker and Hallway Bathroom speaker (all original values).

## Write: `POST /setup/multizone/set_audio_output_delay` (works; CAST-2ik6zp, 2026-11-15)

```
POST https://<ip>:8443/setup/multizone/set_audio_output_delay
  cast-local-authorization-token: <token>   content-type: application/json
  {"delay": 40000}
-> 200, empty body; eureka_info multizone.audio_output_delay reads 40000.0 within 0.5 s
```

- **Source:** decompiled Google Home app (`com.google.android.apps.chromecast.app`, base.apk pulled read-only from the
  Pixel 8, jadx). The app's setup client maps `SET_AUDIO_OUTPUT_DELAY` to path `multizone/set_audio_output_delay` and
  builds the body as `{"uuid"?, "name"?, "delay": TimeUnit.MILLISECONDS.toMicros(ms)}`, with `delay` only put when >= 0
  and uuid/name null for this call. So the slider value is **integer ms, sent as integer microseconds**. (The same
  request also exists as the cast-channel message `SET_AUDIO_OUTPUT_DELAY` on `urn:x-cast:com.google.cast.setup`; not needed.)
  No cloud call is involved: the setting is per device, local.
- **Auth:** 401 without the token, 200 with it (same token as join/leave).
- **Verified on every device type here:** gym display + Garage display2 (Nest Hub), soundbar (WiiM Amp Ultra),
  bedroom speaker (Nest Mini), Hallway Bathroom speaker (Google Home): set 40000 -> read 40000.0 -> restored 0 -> 0.0.
- **Range (gym display):** the device stores whatever int it gets: 1, 1500, 200000, 200001, 250000, 1000000, -1000,
  -50000 all read back exactly; a float 12345.6 is truncated to 12345; a string `"30000"` is 400. So the device does not
  validate. The Home app only ever sends 0..200 ms (Google support: speakers 0-40 ms, soundbars 0-80 ms; app max 200 ms).
  **Backend should accept integer ms 0..200 and send `ms*1000`.** Negative values are possible on the wire but the
  Home app never sends them; leave them out.
- Not tested: whether the value survives a reboot (reboot is off limits). The Home app writes it the same way, so it
  is presumably persisted on the device.
- All values restored: every device tested is back at `audio_output_delay` 0.0 (the original value of each).

## Old write attempt: set_eureka_info (does NOT work)

```
POST https://<ip>:8443/setup/set_eureka_info
  cast-local-authorization-token: <token>   content-type: application/json
  {"multizone": {"audio_output_delay": 50000}}
-> 200, empty body; read-back stays 0.0
```

- 200 with the token; 401 without; 400 on non-JSON. But an unknown key (`{"zzz_nonexistent":1}`) is also 200, so the 200
  only means "parsed", not "applied". The endpoint silently ignores `multizone.audio_output_delay`.
- Tried on gym display (Nest Hub), soundbar (WiiM), bedroom speaker (Nest Mini), Hallway Bathroom speaker (Google Home):
  identical no-op. Values tried on gym: 1, 50, 1000, 50000 (int and float), 200000, 200001, 250000, 1000000, -1000.
- Variants also ignored: top-level `{"audio_output_delay": ...}`; `audio_output_delay_hdmi`; writing while the device is
  in a (cg-test) group; the same fields added to the `join_group` body (`audio_output_delay`, `multizone.audio_output_delay`, `delay`);
  waiting 1 s before reading. No other `eureka_info?params=` (audio, settings, opt_in, user_eq, night_mode_params, ...) holds a delay.
- The Google home graph entry (glocaltokens protobuf) for gym and soundbar has no delay field either.
- (Superseded) This spike guessed the setting was cloud-side. It is not: see the section above, the Home app uses a
  separate local endpoint.
- All devices restored/unchanged: every `audio_output_delay` is back at `0.0` (their original value). No cg-test group remains.

Group uuids created: 3fe2fb91-24d5-4ca4-8fc7-abd08d2d6f9b (cg-test-3fe2), b0718907-25cb-4672-ac86-1aa7507dd21e,
faca52e6-8aa6-4c90-82fb-bde336b2682e, 33c24d47-b862-46d9-9168-ddee3c925e51 (all gym only, all deleted).

# End to end from the emulator's widget (CAST-ou3ygy, 2026-11-15 11:48-11:55 PST)

No new groups created (only `soundbar group`, uuid `6ca48740-a879-4e5e-b795-96893a1decd3`). Widget toggles on an
emulator (real backend): gym on/off, All on (all 8 shown speakers in_group, read back from the backend), All off: all
confirmed; gym's `eureka_info` showed the group with the soundbar as elected leader; mDNS advertised `soundbar group`.
Playback: gym + Garage display2 + soundbar joined, volumes set to 0.1 first (originals gym 0.3, Garage 0.7, soundbar 0.64,
all restored), a 15 s tone cast to the group: group PLAYING, all three members on Default Media Receiver. Soundbar source put
back to HDMI afterwards. Widget at 4x3 shows 7 of 9 rows (bedroom..kitchen); Master bath and office display need the app screen.

## WiiM source while casting (CAST-tp3alg, 2026-11-18)

`backend/run spike mode` cast 8 quiet seconds (volume 0.1, restored after) first straight to `soundbar`, then to
`soundbar group` (soundbar + bedroom speaker + Entryway Display), polling the WiiM's
`https://192.168.1.214/httpapi.asp?command=getPlayerStatus` each second. Both times it reported `mode` **5**,
`vendor` `""`, `status` `play` (then `stop` after the cast stopped; mode stays 5 until another source takes over).
So Google Cast = mode 5, and a cast to the soundbar cannot be told from the group's cast by the WiiM alone: the
backend calls the soundbar "solo" only when it plays and it is not (mode 5 and the group has a cast session).
Other modes (LinkPlay API, not measured here): 10-19 network services / presets with `vendor` naming the service
(e.g. a YouTube Music preset), 31 Spotify Connect, 32 TIDAL Connect, 1 AirPlay, 41 Bluetooth, 43 optical, 49 HDMI.
The WiiM source was put back to HDMI through HA afterwards.

# Stereo pair in a normal group (CAST-1015vt, 2026-11-18 16:37-16:47 PST)

Script: `backend/spike/pair.py` (`backend/run spike pair [--play]`): joins gym display + both halves of
`office bathroom pair` to a fresh cg-test group, compares the pair's entry on both halves after every call (aborts and
leaves if it changes), optionally plays ~12 s at volume 0.1, leaves, checks again. Snapshots taken first:
`~/.local/share/cast-groups/pair/before-192.168.1.170.json` and `before-192.168.1.24.json` (full multizone blocks).

**Result: it works and the pair is untouched.** The pair entry (uuid `287fc938-...`, name, `multichannel_group: true`,
`channel_selection` left/right, `stereo_balance`, `cast_port` 32000, leader `.170`) was identical after every join,
during playback, after every leave and at the end; mDNS kept advertising `office bathroom pair` at `.170:32000`.
Both halves simply list a second, normal group next to the pair (`multichannel_group: false`, no `channel_selection`).

- **Only the pair's leader takes join/leave.** `join_group` on the right half (`.24`) alone answers 200 and does nothing
  (not in the group after 8 s). `join_group` on the left half (`.170`, the pair's `elected_leader: "self"`) puts **both**
  halves in the group at once (the right half lists it within 0.1 s). Same for `leave_group`: on the right half it is a
  200 no-op, on the leader it removes both. So the backend posts to the pair's leader only and waits for the other half.
- **Token:** the pair's token (home-graph entry `office bathroom pair`), as for everything else on these two speakers.
- **Home graph:** the pair is a single entry, type `action.devices.types.SPEAKER`, model `Google Home`, whose
  `agent_info.unique_id` is the **left** speaker's `cloud_device_id` (`4CD87F9B...`). The right speaker is not in the
  home graph at all, and the group objects (pair uuid, cg-test uuids) do not appear in it.
- **Leadership:** in the cg-test group (gym joined first), the pair's leader `.170` took over as group leader
  (group advertised at `.170:32061`). In "soundbar group" the soundbar stayed leader (`elected_leader 192.168.1.214:10001`).
- **Playback** (cg-test with gym + pair, volume 0.1, 12 s, 16:40): group PLAYING; each half's own receiver
  (`.170:8009`, `.24:8009`) showed `Default Media Receiver` at volume 0.10. Each half has its own volume in a group, so
  "off while playing" mutes both halves on their own connections. Volumes restored (0.30, 0.30, gym 0.40).
- **The pair still works as a pair afterwards:** a cast straight to `office bathroom pair` (volume 0.1, 8 s) played on
  both halves; volume restored to 0.30.
- **Delay:** `set_audio_output_delay` takes on each half separately (both read 20000.0 after 20 ms through the
  backend, then 0.0 again; both were 0.0 before). The backend sets both halves.
- `multichannel_status` was 3 on both halves throughout (devices.md's earlier sample showed 2; not changed by us).
- Not tested live: mute-while-playing for the pair inside "soundbar group" (would need the soundbar to play; the same
  per-device mute as the other speakers, covered by tests with fakes).

Backend (`castgroups/groups.py`): the pair is one speaker (`id` = pair uuid, model `Google Home (stereo pair)`), no
longer hidden by default. Toggle on = `join_group` to the pair's leader, then confirm both halves; off = `leave_group`
to the leader (or mute both halves while the group plays); `in_group` only when both halves are in; delay on both.
Live through castgroupsd: on 0.9 s, off 0.8 s, pair intact both times. HA: `switch.cast_group_office_bathroom_pair`.

Group uuids created (both deleted; the halves show only the pair again): 7a7f2260-d583-4042-b0d3-8f036962f4eb
(cg-test-7a7f: gym, pair halves; no playback), 9ffb9279-8a0c-475b-95da-4d789bf22963 (cg-test-9ffb: same, with playback).

# Click track on a cg-test group (CAST-69xxg8, 2026-11-18)

Group uuids created: b690e34f-4701-4872-a337-dbea93b498e3 (cg-test-b690: gym display, Garage display2; click track).
Through castgroupsd (`POST /api/test-click {"group": "cg-test-b690", "seconds": 15, "volume": 0.1}`, 17:03-17:05 PST):
started in 5.9 s (busy check + volume on both members + LOAD), the group fetched `/click/<nonce>.wav` (Range request,
answered 206) and played (media time 6.6 s after 6 s). It stopped by itself 19 s after the start; a second run was
stopped with `POST /api/test-click/stop` after 6 s. Both times the volumes came back (gym 0.40, Garage 0.70). The
group was deleted afterwards (both show `"groups": []`). Not checked: whether a delay change takes effect while the
group plays (only an ear can tell; if it does not, Stop + Play clicks after each change).

## YouTube Music on the group (CAST-gqsgq7, 2026-11-19)

Why: the WiiM's own YouTube Music (preset 1, getPlayerStatus mode 10) is not a Cast session, so toggled speakers stay
silent. Instead the backend starts My Supermix on "soundbar group" over Cast (`castgroups/ytmusic.py`, `POST /api/play/ytmusic`).

- `GET_APP_AVAILABILITY`: the YouTube Music receiver `2DB7CC49` is available on "soundbar group", the bedroom speaker and
  gym display; the YouTube app `233637DE` is **not** available on audio groups/speakers (only on displays).
- `2DB7CC49` exposes `urn:x-cast:com.google.youtube.mdx`; pychromecast's YouTubeController (with `supporting_app_id`
  changed) gets its screen id. Then YouTube's lounge API (as casttube does): `get_lounge_token_batch`, `bc/bind`,
  `bc/bind` with `req0__sc=setPlaylist`, `req0_listId`, `req0_videoId`, `req0_currentIndex`, `req0_currentTime`,
  `req0_audioOnly` (single underscore except `__sc`).
- **The bind must carry `theme=m`.** Without it every call answers 200 and the receiver stays IDLE (casttube as-is fails).
- The receiver loads the list as the account the speakers belong to: started on the gym display (muted), track 1 and,
  after a seek to its end, track 2 matched Alex's web Supermix (`gMmGYmMqC0Q`, `1wlp8PNSGT8`). Empty `videoId` starts at
  track 1. Lounge `next` did nothing; seeking through the Cast media namespace works.
- Supermix playlist id: `RDTMAK5uy_kset8DisdE7LSD4TNjEVvrKRTmG7a56sY` (read from music.youtube.com in the automation
  Chrome). The WiiM preset 1 is labelled "Speed dial" in `getPresetInfo`.
- Google Assistant SDK was ruled out: HA's docs say media playback commands don't work through it.
- All tests at night were silent: gym display muted, app quit, unmute restored. An audible check on the real group
  (soundbar + a speaker) is a separate daytime step (see the to-do subtask on g353).

