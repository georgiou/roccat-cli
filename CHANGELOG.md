# Changelog

## 2.1.1

- Man pages: `roccat(1)`, full references `roccat-nyth(1)` and `roccat-arvo(1)`, and
  `roccat-profiles(5)` for the TOML file format. No change to the program's behaviour.

## 2.1.0

- Nyth: every write is read back from the mouse and compared; `--no-verify` skips this.
- Nyth: a failed or rejected write names the backup to restore from.
- Nyth: replies are sanity-checked, so pointing `-d` at the wrong hidraw node is refused.
- Malformed command-line values, TOML files, backups and state files now give a one-line
  error instead of a Python traceback. `-p 1-` is rejected instead of meaning profile 1.
- Backups and the Arvo state file are written through a temporary file.
- A missing device node, an unwritable output file and a closed pipe are handled cleanly.
- `--cpi-active` and `--name ""` are no longer silently ignored.
- Packaging: man page, Makefile, licence text and a Fedora spec. The udev rule is now
  `70-roccat-cli.rules`.

## 2.0.0

- `roccat-nyth` and `roccat-arvo` merged into one script, `roccat`, with both names kept
  as symlinks. No change to what is sent to the devices.

## 1.0.0

- First versions of `roccat-nyth` and `roccat-arvo`.
