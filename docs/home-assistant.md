# Cast groups in Home Assistant

Built 2026-11-18 (CAST-qbjkab). Home Assistant shows which speakers play along with the soundbar and can toggle
them, through castgroupsd (`docs/api.md`). The config lives in `/home/you/homeassistant/`, which is its own Sapling repo.

## Entities

| Entity | What it is |
|---|---|
| `sensor.cast_group` | Number of speakers in "soundbar group" besides the soundbar. Attributes `group`, `speakers`, `updated` are `GET /api/state` as is. Polled every 30 s. |
| `switch.cast_group_all` | On when every non-hidden, online speaker is in the group. On/off = `POST /api/all` (the soundbar stays either way). |
| `switch.cast_group_<name>` | One per non-hidden speaker: `bedroom_speaker`, `entryway_display`, `garage_display2`, `gym_display`, `hallway_bathroom_speaker` (named "Cast group gym speaker" since 2026-12-12: the speaker moved to the gym; entity id kept), `kitchen_display`, `master_bath_display`, `office_bathroom_pair` (both halves of the stereo pair, added 2026-11-18, CAST-1015vt), `office_display`. Unavailable while the speaker is offline. |
| `script.cast_group_set` | `id` (cast id or `all`), `in_group` (bool). The switches call this. Fails visibly (the script errors) if castgroupsd answers non-200. |
| `rest_command.cast_group_set` | The POST itself (membership or all). |

Where they are defined: `configuration.yaml` (`rest:` resource on `127.0.0.1:8391/api/state`, the `template:`
`- switch:` block, `rest_command.cast_group_set`), `scripts.yaml` (`cast_group_set`). The token is
`castgroups_bearer` in `secrets.yaml` (`Bearer <contents of ~/.config/cast-groups/token>`). If that token is
ever regenerated, update the secret and run `rest.reload` and `rest_command.reload`.

Turning a speaker off while the group plays mutes it and it leaves when playback stops. The switch shows off at once,
the same as the widget does.

## Decisions (made without asking, per the MVP rule)

- **Static switch list.** HA template switches can't be created from data, so each speaker's cast id is written
  into `configuration.yaml`. A new speaker, or one you unhide, needs a new entry: copy one block and change the
  name and id. Hidden by default and left out: `77`, `55 office`.
- **Names** are "Cast group <speaker>", so entity ids are `switch.cast_group_<speaker>` and voice can say "turn on
  cast group kitchen display". This keeps them apart from the speakers' own `media_player` entities.
- **Optimistic switches.** After a toggle, `homeassistant.update_entity` on a REST sensor waits up to 10 s
  because HA debounces it, so the switch would bounce back to its old state until then. The switches are
  `optimistic: true`: they show the new state at once, and the template takes over again on the next
  sensor read (at most 10 s later). If castgroupsd refused the change, the switch corrects itself at that read
  and the script reports the error.
- **Polling every 30 s** means a change made from the phone shows in HA within about 30 s. Measured: 19 s and 29 s.
- **Supermix automation** (`automation.play_supermix_on_wiim`, `homeassistant/automations/media.yaml`): since
  2026-11-19 (CAST-gqsgq7, Alex said yes) it turns the TV off, then calls `rest_command.cast_group_play_ytmusic`
  (`POST /api/play/ytmusic`, My Supermix on "soundbar group"); on any non-200 it writes a `cast_groups` warning to
  the HA log and plays WiiM preset 1 as before. Webhook id unchanged, so the phone button needs no change.

## Backend fix that came with it

`GET /api/state` is served from a cache that a background refresh rewrites every 2 s. A refresh that read the
devices *before* a toggle could finish *after* it and put the old state back for a couple of seconds. HA re-reads
right after a toggle, so it hit this race. Now each cached state keeps the time its read started, and an
older read never replaces a newer one (`Controller._store`, test `test_slow_refresh_does_not_overwrite_a_change`).

## Verified 2026-11-18

- `switch.turn_on switch.cast_group_gym_display`: gym display's `eureka_info?params=multizone` listed
  "soundbar group" when the call returned (about 5 s), and `turn_off` removed it. The HA state matched immediately, 3 rounds.
- Join and leave through the API (as the phone does): HA followed in 19 s and 29 s.
- `switch.cast_group_all` on: all 8 switches on. Afterwards the original set was put back: soundbar + bedroom speaker + Entryway Display.
- `check_config` valid; `rest`, `rest_command`, `template`, `script` reloaded (no restart).
