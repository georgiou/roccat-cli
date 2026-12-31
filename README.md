# roccat-cli

Command-line configuration on Linux for two Roccat devices:

| device | USB ID | what you can configure |
|---|---|---|
| Nyth mouse (ROC-11-900) | `1e7d:2e7c` black, `1e7d:2e7d` white | profiles, CPI, polling rate, sensitivity, lighting, all 40 button bindings (20 buttons plus the EasyShift layer), on-device macros |
| Arvo keyboard (ROC-12-500) | `1e7d:30d4` | profiles, game mode, keys disabled in game mode, macro keys M1–M5 |

It is one Python 3.11+ script, `roccat`, using only the standard library. It talks to the devices through `/dev/hidraw*` feature reports and needs no kernel module, no daemon, no GTK and no libgaminggear.

Run it as `roccat nyth …` and `roccat arvo …`, or through the `roccat-nyth` and `roccat-arvo` symlinks, which behave exactly the same. This README uses the symlink names.

**Testing status.** The tool is tested against simulated devices that implement the protocol as roccat-tools does. It has not been verified on every firmware version, so on real hardware start with `--dry-run` and keep a backup. See [Safety](#safety).

## Install

### Fedora (RPM)

Install from the [roccat-cli COPR repository](https://copr.fedorainfracloud.org/coprs/georgiou/roccat-cli/):

```sh
sudo dnf copr enable georgiou/roccat-cli
sudo dnf install roccat-cli
```

Or build the RPM locally:

```sh
sudo dnf install make rpm-build python3-devel systemd-rpm-macros
make rpm
sudo dnf install ./noarch/roccat-cli-*.noarch.rpm
```

`make rpm` builds the source tarball and runs `rpmbuild` on `roccat-cli.spec`. The build runs the test suite. `make srpm` produces a source RPM for mock or COPR.

The package installs `roccat`, the two symlinks, the man pages and the udev rule. The udev rule gives the user logged in at the seat access to the devices, so no `sudo` is needed. It is applied to plugged-in devices at install time; if a device is still not accessible, replug it.

### From source

```sh
sudo make install                 # /usr/local/bin, man pages, /etc/udev/rules.d
sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw
```

`PREFIX`, `DESTDIR`, `MANDIR` and `UDEVRULESDIR` can be overridden. `sudo make uninstall` removes everything again.

To run it without installing, call `./roccat` from the source directory. Without the udev rule that needs `sudo`.

### Man pages

| page | covers |
|---|---|
| `man roccat` | overview, global options, profile lists, exit status, files |
| `man roccat-nyth` | every Nyth command and option, buttons, actions, macro steps |
| `man roccat-arvo` | every Arvo command and option, actions, the state file |
| `man 5 roccat-profiles` | the TOML file format for `dump` and `apply` |

From a source checkout, read one with `man -l man/roccat-nyth.1`.

### Alongside roccat-tools

roccat-cli does not conflict with the roccat-tools package: no file names overlap. Don't run both against the same device at the same moment.

## Nyth

### First run

Take a full backup before changing anything:

```sh
roccat-nyth list        # should show interface 0 (config) and 1 (keyboard)
roccat-nyth info        # firmware and active profile
roccat-nyth backup      # full raw backup -> ~/.local/state/roccat-nyth/backups/
roccat-nyth show        # readable summary of all 5 profiles
```

### Everyday use

```sh
roccat-nyth profile 3                                   # switch profile
roccat-nyth set -p 1 --cpi 400,800,1600 --cpi-active 2  # CPI levels (unused levels get disabled)
roccat-nyth set -p all --polling 1000
roccat-nyth set -p 2 --color ff6600 --effect breathing --speed 1
roccat-nyth set -p 2 --logo ff0000 --bottom palette:3
roccat-nyth set -p 1 --sensitivity 2        # one value: both axes
roccat-nyth set -p 1 --sensitivity 2,-1     # two values: per-axis (advanced)

roccat-nyth bind -p 1 side1 key:ctrl+c side2 key:ctrl+v shift-side1 cpi-up
roccat-nyth bind -p 1 fin-left macro --step "tap h" --step "tap i 50" --macro-name hi
roccat-nyth copy 1 2-5                                  # clone profile 1 onto 2..5
```

`-p` takes one profile (`3`), a list (`1,3`), an ascending range (`2-5`) or `all`. An empty value or a reversed range is an error on either device. `bind` rejects duplicate buttons, including aliases for the same button.

### Config files

`dump` writes editable TOML, and `apply` loads it:

```sh
roccat-nyth dump -o nyth.toml       # all profiles; -p 2 for one
$EDITOR nyth.toml
roccat-nyth apply nyth.toml -n      # preview
roccat-nyth apply nyth.toml
```

`apply` merges: only keys present in the file change. A small file like `examples/mmo.toml` can therefore touch just a few buttons on one profile. A full dump re-applied unchanged is a no-op.

For both devices, `apply` checks all selected profiles before writing settings. Unknown keys and incorrect TOML types are errors. For example, use `enabled = false`, not `enabled = "false"`, and `speed = 1`, not `speed = true` or `speed = 1.0`. Use `-n` to check a file without applying changes.

Macros live under `[profiles.N.macros.BUTTON]`. The button must also be bound to `"macro"`. Steps are:

| step | meaning |
|---|---|
| `press KEY [ms]` | key down, then wait `ms` |
| `release KEY [ms]` | key up, then wait `ms` |
| `tap KEY [ms]` | press, 10 ms, release, then `ms` (default 10) |
| `wait MS` | add to the previous keystroke's delay |

Up to 480 keystrokes per macro, `loop` 1–255. Macros run on the mouse itself.

### Names

```sh
roccat-nyth buttons   # left right middle wheel-up wheel-down top fin-left fin-right side1..side12 (+ shift-*)
roccat-nyth actions   # click, menu, cpi-up, profile-cycle, easyshift, play-pause, ...
roccat-nyth keys      # a..z 0..9 f1..f24 enter esc space leftctrl ... (HID usage names)
```

Shortcuts are `key:[ctrl+][shift+][alt+][win+]KEY`. Anything the tool doesn't recognise is shown as `raw:TT:MM:KK` and passed through unchanged, so dumps never lose data.

### Things to know

- **Host-only actions.** A few actions are marked in `actions` as needing the Roccat host daemon: open-application, timers, Windows folders and functions, open-driver. The mouse only sends an event to the host for these, so they do nothing here. Bind a `key:` shortcut instead and map it in your desktop environment.
- **`top` is EasyShift by default.** Rebinding it removes your access to the `shift-*` layer, unless another button is bound to `easyshift`.
- **Driver state.** `driver-state off` (the default) makes the mouse emit multimedia keys itself. `on` hands them to a host driver, which doesn't exist here, so leave it off.
- **`side_panel`.** This is the "button set" metadata for the 3D-printed side layouts: a name (up to 24 UTF-8 bytes), plus bitmasks of single and double buttons fitted. Normally you only change the name.
- **Not implemented, deliberately:** firmware flashing, and tracking/distance control unit calibration. Use Swarm on Windows for those.

## Safety

Every Nyth command that writes (`apply`, `set`, `bind`, `copy`, `restore`) works the same way:

1. It reads the current profile from the mouse and prints a field-level diff.
2. With `-n` / `--dry-run` it stops there.
3. It saves a backup of the affected profiles to `~/.local/state/roccat-nyth/backups/`.
4. It writes only the reports that changed.
5. It reads the profile back and compares it with what it wrote.

If the mouse rejects a write or the read-back fails or differs, the command exits with status 1 and prints the `roccat nyth restore …` command for the backup it just made. A macro mismatch names the affected button. `--no-backup` and `--no-verify` skip steps 3 and 5.

Config files, backups and command-line values are validated before settings are written. Nyth checks include report headers, profile and macro targets, the settings checksum, CPI levels, and macro lengths and actions. On read-back, the two macro reports must also be in the right order.

Automatically named backups never replace an earlier backup, even in the same second. An explicit `backup -o FILE` still replaces `FILE`. If you chose a node with `-d`, the recovery command includes it; after reconnecting, check `roccat-nyth list` in case the node number changed.

For both devices, `roccat` checks the opened hidraw node in Linux sysfs before sending any feature reports. Its USB vendor, product and configuration interface (0) must match, even with `-d`. If the node can't be verified, use `roccat nyth list` or `roccat arvo list` to check which interfaces are visible. An incomplete feature read or write stops the operation and reports the expected and actual byte counts.

`-v` prints every HID report as hex on standard error. For the first run on real hardware:

```sh
roccat-nyth backup
roccat-nyth -v show -p 1
roccat-nyth set -p 5 --polling 500 -n
```

The Arvo cannot be read back, so its commands have steps 1, 2 and 4 only; see below.

Exit status: 0 on success (including a dry run and "No changes"), 1 on any error, 2 for invalid usage.

## Arvo

The Arvo keeps much less on the device than the Nyth:

| on the keyboard | details |
|---|---|
| active profile | 1–5, the profile it starts in |
| game mode | the mode key's state |
| game-mode key mask | which of left-win, right-win, menu, capslock and tab are off in game mode |
| macro buttons M1–M5, per profile | up to 10 keystrokes each, no delays |

The keyboard can't report its button tables back. `roccat-arvo` therefore records what it writes in `~/.local/state/roccat-arvo/profiles.json`, keeping the previous version as `.bak`. Buttons it has never written show as `unknown`.

**Multiple keyboards.** The first Arvo keeps `profiles.json`; additional ones use `profiles-ID.json` in the same directory. The ID uses the USB port and the serial number when available, not the `hidraw` number. An older, unassigned state file is associated with the first keyboard you update or activate. If you have more than one, select the right one with `roccat-arvo -d /dev/hidrawN …` before that first change. Without a connected keyboard, `show` and `dump` use the primary file.

Moving to another USB port or computer can select a different state file. Use `dump` before moving and `apply FILE --force` afterwards to transfer settings. Two serial-less keyboards swapped on the same port cannot be distinguished.

If a write fails partway through a profile, the error identifies the failed operation and lists the reports that succeeded. The state file keeps those successful changes. Failed and unattempted bindings retain their last recorded values. Reconnect the keyboard and repeat the command to finish the changes.

```sh
roccat-arvo info                                   # firmware, active profile, game mode, key mask
roccat-arvo bind 1 key:ctrl+shift+t                # M1 on the active profile
roccat-arvo bind -p 2 3 "seq:press leftctrl,tap c,tap v,release leftctrl"
roccat-arvo bind 5 disabled
roccat-arvo set -p 2 --name Gaming --game-mode on --disable lwin,rwin,menu
roccat-arvo profile 2                              # activate: writes profile, game mode, key mask
roccat-arvo show
roccat-arvo dump -o arvo.toml && roccat-arvo apply arvo.toml -n
roccat-arvo sync                                   # rewrite the keyboard from the state file
```

Game mode and the key mask are single settings on the keyboard. Like roccat-tools, `roccat-arvo` stores them per profile and sends them when a profile is activated. Changing them on an inactive profile only updates the state file. Changing just the mask on the active profile leaves game mode alone, and vice versa.

`apply --force` resends only the buttons and settings in the TOML file, even if unchanged. `sync` rewrites all recorded buttons for the selected profiles and, if selected, the active profile's mode and mask. It refuses to send defaults when the keyboard has no saved state.

`game-mode on|off` flips the setting immediately without saving it. After a replug, `roccat-arvo profile --reapply` re-sends the active profile's settings; a login hook is a good place for it.

In TOML, a button is `"disabled"`, `"key:MODS+KEY"` or a list of steps: `"press KEY"`, `"release KEY"` or `"tap KEY"`. A tap counts as 2 of the 10 keystrokes. Every press must be released, and delays aren't supported. Modifiers in shortcuts are pressed in roccat-tools' order: shift, ctrl, win, alt. `roccat-arvo keys` lists the keys the Arvo can send; it can't send F13–F24 or the non-US `#` key, for example. See `examples/arvo.toml`.

What isn't supported: timed macros, media keys, timers, app launching and profile cycling. On the Arvo, roccat-tools' host daemon performs these when it sees a button-press event; the keyboard itself never does. Bind a `key:` shortcut instead and handle it in your desktop environment.

The key mask follows roccat-tools' GUI, where a set bit means the key is off in game mode. The factory default disables only Tab.

## Other Roccat devices

Only the Nyth and the Arvo are supported. roccat-tools covers about twenty more mice and keyboards, but each has its own report layouts, action codes and macro format, so each needs its own port. Use roccat-tools for those.

## Development

```sh
make check      # run the tests; no hardware needed
make dist       # roccat-cli-VERSION.tar.gz
make srpm       # source RPM
make rpm        # binary RPM in ./noarch/
```

The tests run both devices' commands against simulated hardware, including rejected writes, writes that don't stick and malformed input. The version number lives in `roccat` (`VERSION`), `roccat-cli.spec` and the pages in `man/`. The tests fail if the three disagree, or if a command or option is missing from its man page.

## Acknowledgements

Thank you to **Stefan Achatz** for making roccat-cli possible through his work on `roccat-tools`.
The Python implementation draws on [`libroccatnyth`](https://github.com/SOwOphie/roccat-tools/tree/master/nyth/libroccatnyth) and [`libroccatarvo`](https://github.com/SOwOphie/roccat-tools/tree/master/arvo/libroccatarvo) for the HID report layouts, select/check handshake, wait times, checksum, key tables and write order. The tests also use the Nyth factory defaults from `nyth_profile_settings.c` and `nyth_profile_buttons.c`.

## Licence

- roccat-cli: Copyright © 2026 Kostas Georgiou.
- Material adapted from [roccat-tools](https://github.com/SOwOphie/roccat-tools) (mirror): Copyright © Stefan Achatz.

Both are distributed under the GNU General Public License, version 2 or later (`GPL-2.0-or-later`), without warranty. See [LICENSE](LICENSE) for the full terms.
