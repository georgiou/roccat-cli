# Changelog

## 2.1.2

- Both devices: verify the opened hidraw device and USB interface before sending
  reports. Reject incomplete transfers and malformed replies.
- `apply` now rejects unknown TOML settings and incorrect types before writing.
  Duplicate bindings, empty profile selections and reversed ranges are errors.
- Nyth: validate backups before restoring them. Automatically named backups no
  longer overwrite earlier backups made in the same second.
- Nyth: failed macro verification identifies the button. Recovery commands
  preserve the device selected with `-d`.
- Arvo: keep separate state for each keyboard. If a write fails partway through,
  record the changes that succeeded and report which operation failed.
- Packaging: configure Packit to build GitHub releases in Fedora COPR and expand
  the credits for Stefan Achatz's work on `roccat-tools`.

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
