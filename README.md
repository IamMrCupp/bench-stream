# bench-stream

The small stuff that keeps the repair bench's stream running — OBS helpers, the services that run them, and the udev rules that put the cameras back the way they were after a replug.

None of it is big enough for a repo of its own, and all of it used to live only on the bench. **Now it lives here, and the bench gets it from here.**

## What's in it

| Piece | What it does | Runs as |
|---|---|---|
| [`obsctl`](bin/obsctl) | Send one obs-websocket request to the OBS on this machine, or save a screenshot of a source. `obsctl GetStats`, `obsctl shot` | Command |
| [`obs-golive`](bin/obs-golive) | When the main stream starts, reload the alert browser sources (`Alerts …`), wait a few seconds and start every Aitum Multistream output; when it stops, stop them. Then checks the overhead camera's input renders a frame, and warns on the desktop if it doesn't. Never starts or stops the main stream itself | `obs-golive.service` |
| [`obs-micwatch`](bin/obs-micwatch) | When the DJI Mic receiver drops off USB and comes back, PipeWire gives it a new source and OBS stays attached to nothing. This notices and re-applies the input's device. If the receiver comes back with no audio interface at all, it logs that it needs a replug. While linked, it logs when the mic has sent nothing but digital silence for 15 s — the transmitter's wireless link is down | `obs-micwatch.service` |
| [`obs-sceneswitch`](bin/obs-sceneswitch) | Watches the overhead camera and switches to the scope scene when the scope arm swings over the work, back when it's parked. Also follows window focus: PulseView, OpenBoardView and Burnwright each get their scene, the HUD goes back to the cameras. The arm needs calibrating first — `obs-sceneswitch calibrate in` / `parked` | `obs-sceneswitch.service` |
| [`mevo-relay`](bin/mevo-relay) | Passes the Mevo's SRT feed on to OBS with the audio taken out. The Mevo always sends an audio track, even with every mic off in its app, and its drift pushes OBS's audio buffering to the 960 ms maximum. The video is copied, not re-encoded, to `udp://127.0.0.1:4202` | `mevo-relay.service` |
| [`mevo-watch`](bin/mevo-watch) | Puts a desktop notification up when the relay has had no video for a minute: the Mevo is down and needs a power cycle. One per outage, and it says when the feed is back. OBS's "Mevo SRT" input keeps saying it's playing through all of that, so nothing else tells you | `mevo-watch.service` |
| [`obs-launch`](bin/obs-launch) | Starts OBS under X11, so its browser docks work. If OBS isn't running, it first removes the crash markers a crash on close leaves behind, so the next start doesn't stop at "Crash or unclean shutdown detected". The OBS menu entry runs it | OBS menu entry |
| [`kde/kwin`](kde/kwin) | A KWin script that tells `obs-sceneswitch` which app just got focus. OBS runs under XWayland and can't see native Wayland windows; KWin can | KWin script |
| [`kde/applications`](kde/applications) | Meta+1 to Meta+7 pick a scene by hand: Overhead, Scope, Chip Programmer, Board View, Logic Analyzer, Terminal, Browser. Also the OBS menu entry, which runs `obs-launch` | KDE global shortcuts, app menu |
| [`pixy-tune`](bin/pixy-tune) | Manual exposure and white balance for the EMEET PIXY, which forgets both on replug | udev, on plug-in |
| [`pixy-track`](bin/pixy-track) | The PIXY's AI tracking on, off or status, over its vendor HID interface | udev, on plug-in |
| [`multichat.service`](systemd/user/multichat.service) | Runs the merged Twitch + YouTube chat overlay from [IamMrCupp/megarohas_multichat](https://github.com/IamMrCupp/megarohas_multichat), checked out at `~/.local/share/multichat`. The code lives in that fork, not here | User service |
| [`udev/`](udev) | Keep the PIXY awake and re-tune it on plug-in | udev |
| [`pipewire/client.conf.d`](pipewire/client.conf.d) | Keeps PipeWire's realtime module out of xdg-desktop-portal's own connections. Without it, only one or two of OBS's five window captures come back after an OBS restart | PipeWire client config |

Every OBS helper reads the websocket port and password from OBS's own config. Nothing here stores or prints the password.

The settings each one takes (input names, scene names, delays) are at the top of the script, and the units set the ones the bench needs.

## Install

On the bench (Ubuntu, OBS with obs-websocket on):

```sh
sudo apt install python3-websockets python3-pil python3-dbus python3-gi pulseaudio-utils v4l-utils libnotify-bin
git clone https://github.com/IamMrCupp/bench-stream ~/Code/bench-stream
cd ~/Code/bench-stream

./install.sh --diff          # what would change — run this first on a bench that already has them
./install.sh                 # scripts, user units, KDE bits and the PipeWire drop-in
sudo ./install.sh --system   # pixy-* and the udev rules
systemctl --user enable --now obs-golive obs-micwatch obs-sceneswitch mevo-relay mevo-watch
```

`install.sh` copies and reloads — it never starts or restarts a service, so a change goes live when you restart it, not when you pull. The multichat unit also needs the fork checked out at `~/.local/share/multichat` and Node.

### The Mevo through the relay

The Mevo takes one SRT connection at a time, so OBS has to stop calling it before the relay can. Point the "Mevo SRT" source at the relay; its name stays the same, so `obs-sceneswitch` keeps working:

```sh
obsctl SetInputSettings '{"inputName":"Mevo SRT","inputSettings":{"input":"udp://127.0.0.1:4202?timeout=15000000&overrun_nonfatal=1"}}'
```

Then restart OBS once. OBS never lowers its audio buffering while it runs, so the second it already built up only goes away on a restart. The Mevo's address is in `mevo-relay.service`. The 15 s timeout is longer than the gap while the relay restarts, so OBS keeps its connection through a relay restart. While the Mevo is off, the relay tries about every 5 s: a 2 s restart delay plus about 3 s for the connect to fail. When a stalled feed recovers, OBS sees a gap of about 10 s: the 5 s SRT timeout, the 2 s delay and about 3 s of start-up. The delay is flat on purpose. A stepped back-off never resets after a good run, so one long outage would leave every later reconnect slower than OBS's 15 s timeout.

The relay can't bring a hung Mevo back, and OBS's "Mevo SRT" input keeps saying it's playing while it's getting nothing. `mevo-watch` reads the relay's unit every 5 s. A relay run that lasts 15 s has video, since a failed connection or a stalled feed ends inside the 5 s SRT timeout. A minute without one puts up a critical notification saying the camera needs a power cycle. When the feed comes back it logs that and swaps the warning for a "camera is back" one. It needs `notify-send` (`libnotify-bin`).

The relay asks for 300 ms of SRT latency (`latency=300000`, in microseconds). That's how long SRT has to resend a lost packet before it gives up on it. At libsrt's 120 ms default the Mevo's link dropped late packets often enough to see: each one shows in the relay's journal as `RCV-DROPPED` then `Packet corrupt`, and in OBS as a smeared band until the next keyframe, since the video isn't re-encoded. The 300 ms is added delay on the overhead camera only. If those journal lines keep coming, raise it in `mevo-relay.service`:

```sh
journalctl --user -u mevo-relay --since -1h | grep -c RCV-DROPPED
```

### Starting OBS

`./install.sh` puts `obs-launch` in `~/.local/bin` and `com.obsproject.Studio.desktop` in `~/.local/share/applications`, where it replaces the OBS entry the package ships. Start OBS from the menu and you get the two things `obs-launch` does:

- **X11 mode.** It sets `QT_QPA_PLATFORM=xcb`. OBS's native Wayland mode has no browser docks, so Chat Reply, Stream Info and the Twitch docks are gone without it.
- **No crash prompt.** OBS writes a marker in `~/.config/obs-studio/.sentinel/run_*` while it runs and removes it on a clean exit. On the bench it crashes on close, so the marker stays, and the next start stops at "Crash or unclean shutdown detected". When no `obs` process is running, `obs-launch` deletes those markers first. While OBS runs they're its own, so it leaves them alone.

The tradeoff: OBS no longer offers to start in safe mode after a crash. When it crashes on every close, that offer only gets in the way.

**The crash on close isn't fixed.** It's somewhere in OBS's packaging or its browser engine, cause unknown. `obs-launch` only clears the prompt it leaves behind.

**Start OBS one way, every time.** The screen-share portal saves each window-capture pick under the app ID of whoever asked, and it reads that ID from the systemd unit OBS runs in. Restoring a pick also rewrites it to the app that restored it. Start OBS from the menu once and from a terminal the next time, and the second start re-saves the picks under a different ID — the next menu start finds none and every window capture is empty.

From a shell or over SSH, start it in a unit named the way the menu names it:

```sh
systemd-run --user --collect --unit="app-com.obsproject.Studio@$(cat /proc/sys/kernel/random/uuid | tr -d -).service" ~/.local/bin/obs-launch
```

And stop it with:

```sh
systemctl --user stop 'app-com.obsproject.Studio@*.service'
```

**Open the captured windows first.** A window capture only finds a window that's open when OBS starts. Start the apps OBS captures, then OBS.

### Window captures after an OBS restart

OBS starts all five window captures at once, and each one asks the portal for its PipeWire connection at the same moment. To open each connection the portal starts a PipeWire context. That context's realtime module asks for thread priority over D-Bus, and before xdg-desktop-portal 1.22.1 it asks the Realtime portal — the portal process itself, still busy with the call that started it. A few of those at once block each other until D-Bus gives up at 25 s. By then OBS has timed out on every capture but one or two (`Error retrieving pipewire fd: Timeout was reached` in its log), and they show nothing until someone re-picks the window by hand.

`50-portal-no-rt.conf` turns that module off for `xdg-desktop-portal` and nothing else. The portal hands each connection to OBS and closes its own end, so it never needs realtime scheduling. PipeWire reads the drop-in every time the portal opens a connection, so it works from the next OBS start with nothing restarted. The portal fixed this itself in 1.22.1 ([commit 89f2f5e3d2](https://github.com/flatpak/xdg-desktop-portal/commit/89f2f5e3d2)); the bench's Ubuntu package is 1.21.1. Once `dpkg -l xdg-desktop-portal` shows 1.22.1 or newer, the drop-in does nothing and can go.

To check it: restart OBS, then `grep -c "Timeout was reached"` OBS's newest log in `~/.config/obs-studio/logs`. It should be 0, with a `"streaming"` line for each capture.

### Scene switching off focus, and the scene shortcuts

The KWin script installs disabled. Turn it on once:

```sh
kwriteconfig6 --file kwinrc --group Plugins --key obs-sceneswitch-focusEnabled true
qdbus6 org.kde.KWin /KWin reconfigure
```

After an update to the script, turn it off and on again the same way (`false`, reconfigure, `true`, reconfigure) so KWin loads the new one.

| Window gets focus | Scene |
|---|---|
| PulseView | Logic Analyzer |
| OpenBoardView | Board View |
| Burnwright | Chip Programmer |
| The HUD | Scope Camera with the arm in, Overhead Camera otherwise |
| Anything else | No change |

It switches only when focus moves to a different app, so a scene picked by hand stays until you click into another one, OBS and system dialogs included. If OBS wasn't running when focus moved, click away and back. There's no idle timer. For the first few seconds after the service starts, and until the arm is calibrated, the HUD goes to Overhead Camera. The arm still switches only between Overhead and Scope, so it never pulls you off an app scene. Change the list with `SCENESWITCH_APPS` and `SCENESWITCH_HUD` in the unit (see the top of the script).

Terminal and Browser are shortcut-only on purpose: what's on those screens is never put on stream by clicking into a window.

The shortcuts register when `install.sh` rebuilds KDE's app list. Plasma ships Meta+1 to Meta+9 bound to the task manager's entries, and a shortcut whose key is taken registers with no key at all. Free 1 to 7 before the first `./install.sh`:

```sh
python3 - <<'PY'
import dbus
ka = dbus.Interface(dbus.SessionBus().get_object("org.kde.kglobalaccel", "/kglobalaccel"), "org.kde.KGlobalAccel")
for n in range(1, 8):
    ka.setForeignShortcutKeys(["plasmashell", f"activate task manager entry {n}", "plasmashell", ""], dbus.Array([], signature="(ai)"))
PY
```

If you installed first, delete `~/.local/share/applications/obs-scene-*.desktop`, run `kbuildsycoca6`, then free the keys and run `./install.sh` again.

A shortcut for a scene OBS doesn't have yet does nothing.

`obs-sceneswitch`'s calibration pictures stay in `~/.local/share/scene-switch` on the bench. They're frames of the bench camera, so they don't belong in a public repo.

## Tests

The OBS helpers are tested against a fake OBS — the tests never touch a real one.

```sh
pip install websockets pillow
python3 tests/test_obs_golive.py
python3 tests/test_obs_micwatch.py
python3 tests/test_obs_sceneswitch.py
python3 tests/test_mevo_watch.py
python3 tests/test_install.py      # Linux: runs install.sh against a throwaway HOME
python3 tests/test_obs_launch.py   # the crash-marker cleanup in obs-launch
python3 tests/test_mevo_relay.py   # needs ffmpeg; the SRT test runs where ffmpeg has SRT, as on the bench
```

CI runs all seven on every pull request.

## Credit

`pixy-track`'s HID report layout comes from what the PixyPilot and omarchy-emeet-pixy projects worked out about the PIXY, checked against this camera.

## Support

If it's earned a spot on your bench and you'd like to throw a coffee my way:

- [Ko-fi](https://ko-fi.com/IamMrCupp)
- [Buy Me a Coffee](https://buymeacoffee.com/IamMrCupp)

No pressure — it stays open source either way.

## License

[AGPL-3.0-or-later](LICENSE), same as the rest of the bench tools. Contributions: see [CONTRIBUTING](CONTRIBUTING.md).
