# How wallpaper_py fits into your system

What wallpaper_py adds to your computer, where it keeps things, and how to
remove all of it. Nothing here needs admin rights: everything is per user.

## At a glance

| What | Windows | Linux |
|---|---|---|
| Start at login | a value in the registry's per-user Run key | a `.desktop` file in `~/.config/autostart` |
| Settings and state (playlists, history, shuffle order) | `%LOCALAPPDATA%\wallpaper_py\state.sqlite3` | `~/.local/share/wallpaper_py/state.sqlite3` |
| Favourites, to-remove lists | `favourites.txt`, `to-remove.txt` next to the state (or where Settings says) | same |
| Logs | `%LOCALAPPDATA%\wallpaper_py\Logs\` | `~/.local/state/wallpaper_py/log/` |
| Rendered wallpapers (cache) | `%LOCALAPPDATA%\wallpaper_py\Cache\rendered\` | `~/.cache/wallpaper_py/rendered/` |
| How its processes talk | named pipes `\\.\pipe\wallpaper_py-…` | socket files `wallpaper_py-…` in the temp folder (usually `/tmp`) |

On Linux, wallpapers are set on KDE Plasma only (other desktops get an
error saying so).

## Start at login

Off until you tick **Start at login** in the tray menu. Ticking it writes
one entry; unticking removes it. Nothing else is installed: no service, no
scheduled task, no driver.

**What the entry runs**: the tray daemon, with the same Python it runs with
now, without a console window:

```
C:\path\to\wallpaper_py\.venv\Scripts\pythonw.exe -m wallpaper_py tray
```

Only the tray daemon starts at login; the window (Home,
Library, Settings) starts when you open it.

**Windows**: the entry is the value `wallpaper_py` under

```
HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run
```

the standard place for per-user programs that start at login. It shows in
Task Manager's *Startup apps* tab. If you disable it *there*, Windows keeps
the entry but skips it, and the tray menu still shows the box ticked (it
only sees that the entry exists); untick and tick it again in the tray to
be sure of the state.

**Linux**: the entry is the file `~/.config/autostart/wallpaper_py.desktop`
(or under `$XDG_CONFIG_HOME` if you set it), the freedesktop.org autostart
standard that KDE Plasma, GNOME and most desktops honour. KDE lists it in
*System Settings → Autostart*.

**If you move things**: the entry names the exact Python path at the time
you ticked the box. If you move or delete the folder wallpaper_py lives in
(or its `.venv`), the entry points nowhere and nothing starts at login.
Untick and tick *Start at login* again after moving it. Recreating the
environment in the same place (`uv sync`) is fine.

## The processes and how they talk

- **The daemon** (`wallpaper tray`, or `wallpaper run` in a terminal): the
  one process that changes wallpapers. It shows the tray icon and listens
  for commands. Only one runs per user; a second one exits (it
  holds `daemon.lock` in the state folder).
- **The windows** (`wallpaper ui …`): a separate process, started when you
  open a window and gone when you close the last one, so it uses no memory
  while closed. At most one has the window: the daemon knows which, and a
  second one shows its page there and exits.
- **The CLI** (`wallpaper next`, `status`, …): sends one command to the
  daemon and prints the answer. If the daemon isn't running, it says so and
  exits non-zero (`wallpaper tray` starts it; so does logging in, with
  *Start at login*). `wallpaper list` and `set` work without it.

They talk over a local socket: a named pipe on Windows, a socket file in
the temp folder on Linux. Only your user account can connect to it; it is not a
network port, and nothing listens on the network. The name ends in a code
derived from your data folder, so two users on one machine never meet.
The messages are documented in [protocol.md](protocol.md).

## What it changes on your desktop

- **The wallpaper of each monitor**, through Windows' own per-monitor
  wallpaper interface (on KDE: below). Every image is first rendered to the monitor's
  exact size with its mode (fill, fit, stretch) and saved in the cache
  folder; Windows is then pointed at that file. Each monitor uses two cache
  files in turn, so the cache never grows.
- **Windows' wallpaper position**: Windows applies one position to all
  monitors; wallpaper_py keeps it at *fill*, setting it only when it is
  something else (e.g. *tile* or *span*, which some other wallpaper tools
  use). With the images rendered to size, *fill* shows them exactly.
- **On KDE Plasma**, the same through Plasma's desktop scripting (D-Bus):
  for a monitor in a playlist, its desktop in every activity gets the
  *Image* wallpaper (replacing a slideshow or another plugin there),
  pointed at the rendered file, at *Scaled and Cropped*. Plasma keeps
  these in `~/.config/plasma-org.kde.plasma.desktop-appletsrc`, as if set
  in *Configure Desktop and Wallpaper*.
- Nothing else: it doesn't change the lock screen, themes or colours.

It *reads* (never changes): the list of monitors and their positions,
whether the session is locked (to pause rotation), and how long since your
last keyboard or mouse input (to pause while you're away; Windows only:
KDE on Wayland doesn't tell other programs). On KDE it runs
`kscreen-doctor -j` and `busctl` for this, and reads monitor names from
`/sys/class/drm/*/edid`.

## Removing everything

1. In the tray menu, untick **Start at login**, then **Quit**.
2. Delete the folders from the table above: on Windows
   `%LOCALAPPDATA%\wallpaper_py` holds all of them; on Linux
   `~/.local/share/wallpaper_py`, `~/.local/state/wallpaper_py` and
   `~/.cache/wallpaper_py`. Keep `favourites.txt` and `to-remove.txt` if
   you want them later.
3. If you ran it with `--backend virtual` (made-up monitors, for trying
   things), delete `wallpaper_py-virtual` too: in `%LOCALAPPDATA%` on
   Windows, in `~/.local/share` on Linux. It holds all of that one's files.
4. Delete the wallpaper_py folder itself (with its `.venv`).

Your wallpapers stay as they were last set (the last rendered images are
in the cache folder you deleted, so Windows may fall back to a plain
colour after the next sign-in, and Plasma shows none; pick a wallpaper in
the system's settings if so).
