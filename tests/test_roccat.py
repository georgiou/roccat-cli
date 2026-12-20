# SPDX-License-Identifier: GPL-2.0-or-later
# roccat-cli tests, Copyright (C) 2026 Kostas Georgiou
# The Nyth factory defaults below are adapted from C arrays in
# roccat-tools, Copyright (C) Stefan Achatz.
# Modified 2026-12-20 by Kostas Georgiou: added tests for malformed HID
# replies and per-keyboard Arvo state. See LICENSE for the full licence.
#
# Upstream notice for the adapted material:
# roccat-tools is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 2 of the License, or
# (at your option) any later version.
#
# roccat-tools is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with roccat-tools. If not, see <http://www.gnu.org/licenses/>.
"""Tests for roccat against simulated devices (no hardware needed).

Run: python3 -m unittest discover -s tests
"""

import contextlib
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("roccat", str(HERE.parent / "roccat"))
rc = importlib.util.module_from_spec(importlib.util.spec_from_loader("roccat", _loader))
sys.modules["roccat"] = rc  # dataclasses need the module registered
_loader.exec_module(rc)

# Factory defaults from libroccatnyth (nyth_profile_settings.c, nyth_profile_buttons.c)
DEFAULT_SETTINGS = bytes.fromhex(
    "062100000606 1f 2003 4006 800c 0019 e02e 00 03 03 01 03 02 0100 64fa 0100 64fa 6405")
DEFAULT_BUTTONS = bytes.fromhex(
    "077b00 010000 020000 030000 0d0000 0e0000 410000 090000 0a0000"
    "05001e 05001f 050020 050021 050022 050023 050024 050025 050026 050027 05002d 05002e"
    "000000 000000 250000 260000 270000 000000 630000 620000"
    "05021e 05021f 050220 050221 050222 050223 050224 050225 050226 050227 05022d 05022e")
ARVO_TO_HID = {v: k for k, v in enumerate(rc.HID_TO_ARVO) if v}


class FakeNyth:
    """Implements the feature-report protocol the way libroccatnyth expects it."""

    def __init__(self):
        self.settings = [rc.checksum_settings(DEFAULT_SETTINGS[:2] + bytes([p]) + DEFAULT_SETTINGS[3:])
                         for p in range(5)]
        self.buttons = [DEFAULT_BUTTONS[:2] + bytes([p]) + DEFAULT_BUTTONS[3:] for p in range(5)]
        self.button_set = [bytes([0x0A, 0x1E, p]) + b"Button Preset".ljust(24, b"\0") + b"\xff\x0f\0"
                           for p in range(5)]
        self.macros, self.pending, self.writes = {}, b"", []
        self.active, self.status, self.selected = 0, 1, None

    def set_feature(self, data):
        data = bytes(data)
        self.writes.append(data)
        rid, self.status = data[0], 3  # busy once, then OK
        if rid == rc.R_CONTROL:
            assert len(data) == 3
            self.selected = (data[1], data[2])
        elif rid == rc.R_SETTINGS:
            assert len(data) == 33 and data[1] == 0x21
            if data != rc.checksum_settings(data):
                self.status = 2
            else:
                self.settings[data[2]] = data
        elif rid in (rc.R_BUTTONS, rc.R_BUTTON_SET):
            assert len(data) == data[1] == {rc.R_BUTTONS: 123, rc.R_BUTTON_SET: 30}[rid]
            (self.buttons if rid == rc.R_BUTTONS else self.button_set)[data[2]] = data
        elif rid == rc.R_MACRO:
            assert len(data) == 1026
            if data[1] == 1:
                self.pending = data[2:]
            else:
                assert not any(data[2 + rc.MACRO_PART2:]), "macro padding must be zero"
                full = self.pending + data[2:2 + rc.MACRO_PART2]
                self.macros[(full[0], full[1])] = full
        elif rid == rc.R_PROFILE:
            assert data[1] == 4 and data[3] == 5
            self.active = data[2]
        elif rid == rc.R_INFO:
            assert data[2] == 1
            self.__init__()
        else:
            assert rid == rc.R_DEVICE_STATE

    def get_feature(self, rid, size):
        if rid == rc.R_CONTROL:
            status, self.status = self.status, 1 if self.status == 3 else self.status
            return bytes([rid, status, 0])
        if rid == rc.R_PROFILE:
            return bytes([rid, 4, self.active, 5])
        if rid == rc.R_INFO:
            return bytes([rid, 6, 112, 0, 0, 0])
        value, request = self.selected
        profile = value & 0x0F
        if rid == rc.R_MACRO:
            m = self.macros.get((profile, request), bytes([profile, request]).ljust(rc.MACRO_SIZE, b"\0"))
            part = m[:rc.MACRO_PART1] if value & 0xF0 == 0x10 else m[rc.MACRO_PART1:]
            return bytes([rid, 1 if value & 0x10 else 2]) + part.ljust(size - 2, b"\0")
        assert request == {rc.R_SETTINGS: 0x80, rc.R_BUTTONS: 0x90, rc.R_BUTTON_SET: 0xA0}[rid]
        return {rc.R_SETTINGS: self.settings, rc.R_BUTTONS: self.buttons,
                rc.R_BUTTON_SET: self.button_set}[rid][profile]

    def data_writes(self):
        return [w for w in self.writes if w[0] != rc.R_CONTROL]


class FakeArvo:
    def __init__(self):
        self.active, self.mode, self.mask = 1, 1, 0x10
        self.buttons, self.writes = {}, []

    def get_feature(self, rid, size):
        return {rc.A_INFO: bytes([rid, 0, 0, 0, 105, 0, 0, 0]), rc.A_PROFILE: bytes([rid, self.active]),
                rc.A_MODE_KEY: bytes([rid, self.mode]), rc.A_KEY_MASK: bytes([rid, self.mask])}[rid]

    def set_feature(self, data):
        data = bytes(data)
        self.writes.append(data)
        rid, v = data[0], data[1]
        if rid == rc.A_BUTTON:
            assert len(data) == 24 and 1 <= data[1] <= 5 and 1 <= data[2] <= 5
            self.buttons[(data[1], data[2])] = data
        else:
            assert len(data) == 2
            if rid == rc.A_PROFILE:
                assert 1 <= v <= 5
                self.active = v
            elif rid == rc.A_MODE_KEY:
                assert v in (0, 1)
                self.mode = v
            else:
                assert rid == rc.A_KEY_MASK and v & 0xE0 == 0
                self.mask = v

    def strokes(self, profile, button):
        b = self.buttons[(profile, button)]
        return [(rc.key_name(ARVO_TO_HID[b[i]]), b[i + 1]) for i in range(3, 23, 2) if b[i]]


class Base(unittest.TestCase):
    DEVICE = FAKE = None

    def setUp(self):
        self.fake = self.FAKE()
        self.dev = self.DEVICE(self.fake, sleep=lambda s: None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        p = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(self.DEVICE, "open", return_value=self.dev)
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rc.main([self.DEVICE.CMD, *argv])
        return code, out.getvalue(), err.getvalue()

    def path(self, name, text=None):
        p = os.path.join(self.tmp, name)
        if text is not None:
            pathlib.Path(p).write_text(text)
        return p


# ---------------------------------------------------------------------------- Nyth

class NythProtocolTests(Base):
    DEVICE, FAKE = rc.Nyth, FakeNyth

    def test_ioctl_numbers_match_linux(self):
        self.assertEqual(rc._ioc(0x06, 33), 0xC0214806)  # HIDIOCSFEATURE(33)
        self.assertEqual(rc._ioc(0x07, 33), 0xC0214807)  # HIDIOCGFEATURE(33)

    def test_sizes_and_checksum(self):
        self.assertEqual((len(DEFAULT_SETTINGS), len(DEFAULT_BUTTONS), rc.MACRO_SIZE), (33, 123, 1997))
        s = rc.checksum_settings(DEFAULT_SETTINGS)
        self.assertEqual(int.from_bytes(s[31:], "little"), sum(s[:31]))

    def test_select_then_read(self):
        self.dev.read(3, 0x90, rc.R_BUTTONS, 123)
        self.assertEqual(self.fake.writes[-1], bytes([4, 2, 0x90]))

    def test_invalid_status_raises(self):
        bad = bytearray(rc.checksum_settings(DEFAULT_SETTINGS))
        bad[31] ^= 0xFF
        with self.assertRaisesRegex(rc.RoccatError, "invalid"):
            self.dev.write(bytes(bad))


class NythCodecTests(unittest.TestCase):
    def test_actions_round_trip(self):
        for a in ["click", "key:ctrl+shift+t", "key:f5", "macro", "profile-3", "sensitivity-5",
                  "sensitivity+5", "sensitivity0", "raw:ff:01:02", "easyshift", "windows-command-line"]:
            self.assertEqual(rc.nyth_action_str(*rc.nyth_parse_action(a)), a)
        self.assertEqual(rc.nyth_parse_action("key:shift+1"), (0x05, 0x02, 0x1E))
        self.assertEqual(rc.nyth_parse_action("key:super+l"), (0x05, 0x10, 0x0F))
        for a in ["key:", "key:hyper+a", "teleport", "key:ctrl+nokey", "raw:zz:00:00"]:
            with self.assertRaises(rc.RoccatError):
                rc.nyth_parse_action(a)

    def test_settings_validation(self):
        for cfg in [{"cpi": {"levels": [805]}}, {"cpi": {"levels": [800, 1600], "active": 4}},
                    {"polling_rate": 300}, {"lights": {"logo": "red"}}, {"sensitivity": {"x": 6}}]:
            with self.assertRaises(rc.RoccatError):
                rc.encode_settings(DEFAULT_SETTINGS, cfg)
        d = rc.NythProfile(rc.encode_settings(DEFAULT_SETTINGS, {"cpi": {"levels": [400, 800]}}),
                           DEFAULT_BUTTONS, bytes(30)).decode()
        self.assertEqual(d["cpi"]["enabled"], [True, True, False, False, False])
        self.assertEqual(d["cpi"]["levels"][:2], [400, 800])

    def test_macro_steps(self):
        d = rc.decode_macro(rc.encode_macro({"name": "combo", "loop": 2, "steps": [
            "tap a 30", "press leftctrl", "tap c", "wait 50", "release ctrl 5"]}))
        self.assertEqual((d["name"], d["loop"], d["set"]), ("combo", 2, "roccat-nyth"))
        self.assertEqual(d["steps"], ["press a 10", "release a 30", "press leftctrl",
                                      "press c 10", "release c 60", "release leftctrl 5"])
        for steps in (["wait 10", "tap a"], ["tap a x"], ["hold a"], []):
            with self.assertRaises(rc.RoccatError):
                rc.encode_macro({"steps": steps})


class NythCliTests(Base):
    DEVICE, FAKE = rc.Nyth, FakeNyth

    def test_dump_apply_round_trip_is_noop(self):
        self.assertEqual(self.run_cli("dump", "-o", self.path("d.toml"))[0], 0)
        before = len(self.fake.writes)
        code, out, _ = self.run_cli("apply", self.path("d.toml"))
        self.assertIn("No changes.", out)
        self.assertEqual([w for w in self.fake.writes[before:] if w[0] != rc.R_CONTROL], [])

    def test_dump_preserves_unknown_lighting_codes_but_cannot_set_new_ones(self):
        raw = bytearray(self.fake.settings[0])
        raw[20:22] = b"\xf0\xf1"
        self.fake.settings[0] = rc.checksum_settings(raw)
        path = self.path("effects.toml")
        self.assertEqual(self.run_cli("dump", "-p", "1", "-o", path)[0], 0)
        self.assertIn("No changes.", self.run_cli("apply", path)[1])
        bad = self.path("bad.toml", "[profiles.1.lights]\neffect = 242")
        self.assertEqual(self.run_cli("apply", bad)[0], 1)
        self.assertEqual(self.fake.data_writes(), [])

    def test_set_writes_only_settings(self):
        code, out, err = self.run_cli("set", "-p", "2", "--cpi", "400,800,1600", "--cpi-active", "2",
                                      "--polling", "500", "--color", "ff8800")
        self.assertEqual(code, 0, err)
        self.assertIn("cpi.levels", out)
        self.assertIn("wrote settings", out)
        d = rc.NythProfile.read(self.dev, 2).decode()
        self.assertEqual((d["cpi"]["levels"][:3], d["cpi"]["active"], d["polling_rate"]),
                         ([400, 800, 1600], 2, 500))
        self.assertEqual((d["lights"]["logo"]["custom"], d["lights"]["bottom"]["rgb"]), (True, "ff8800"))
        self.assertEqual(rc.NythProfile.read(self.dev, 1).decode()["polling_rate"], 1000)
        self.assertEqual({w[0] for w in self.fake.data_writes()}, {rc.R_SETTINGS})

    def test_dry_run_writes_nothing(self):
        code, out, _ = self.run_cli("set", "-p", "1", "--polling", "125", "-n")
        self.assertIn("Dry run", out)
        self.assertEqual(self.fake.data_writes(), [])

    def test_bind_and_macro(self):
        code, out, err = self.run_cli("bind", "-p", "1", "side1", "key:ctrl+c", "shift-side1", "cpi-up",
                                      "side2", "macro", "--step", "tap h", "--step", "tap i 20",
                                      "--macro-name", "hi")
        self.assertEqual(code, 0, err)
        b = rc.NythProfile.read(self.dev, 1).decode()["buttons"]
        self.assertEqual((b["side1"], b["shift-side1"], b["side2"]), ("key:ctrl+c", "cpi-up", "macro"))
        m = rc.decode_macro(self.fake.macros[(0, rc.BUTTON_NAMES.index("side2"))])
        self.assertEqual((m["name"], len(m["steps"])), ("hi", 4))

    def test_macro_without_steps_rejected(self):
        code, _, err = self.run_cli("bind", "-p", "1", "side3", "macro")
        self.assertEqual(code, 1)
        self.assertIn("no macro is defined", err)
        self.assertEqual(self.fake.data_writes(), [])

    def test_apply_toml_with_macro(self):
        cfg = self.path("mmo.toml", '''
[profiles.3]
polling_rate = 1000
cpi = { levels = [800, 1600] }
lights = { logo = "00ff00", effect = "heartbeat" }
side_panel = { name = "MMO" }
buttons = { side12 = "macro", shift-top = "profile-cycle" }
[profiles.3.macros.side12]
name = "rotation"
loop = 3
steps = ["tap 1 100", "tap 2 100", "tap 3 100"]
''')
        code, out, err = self.run_cli("apply", cfg)
        self.assertEqual(code, 0, err)
        self.assertIn("Backup:", out)
        self.assertEqual(rc.cstr(self.fake.button_set[2][3:27]), "MMO")
        m = rc.decode_macro(self.fake.macros[(2, rc.BUTTON_NAMES.index("side12"))])
        self.assertEqual((m["name"], m["loop"], len(m["steps"])), ("rotation", 3, 6))
        self.assertIn("No changes.", self.run_cli("apply", cfg)[1])
        self.run_cli("dump", "-p", "3", "-o", self.path("d3.toml"))
        self.assertIn("[profiles.3.macros.side12]", pathlib.Path(self.path("d3.toml")).read_text())
        self.assertIn("No changes.", self.run_cli("apply", self.path("d3.toml"))[1])

    def test_bad_file_rejected_before_writing(self):
        bad = self.path("bad.toml", '[profiles.1.buttons]\nside1 = "key:ctrl+nokey"\n')
        code, _, err = self.run_cli("apply", bad)
        self.assertEqual(code, 1)
        self.assertIn("profile 1: unknown key", err)
        self.assertEqual(self.fake.data_writes(), [])

    def test_backup_restore(self):
        self.run_cli("backup", "-o", self.path("b.json"))
        self.run_cli("set", "-p", "all", "--polling", "250")
        self.run_cli("bind", "-p", "4", "left", "disabled")
        code, out, err = self.run_cli("restore", self.path("b.json"))
        self.assertEqual(code, 0, err)
        for n in rc.PROFILES:
            self.assertEqual(rc.NythProfile.read(self.dev, n).decode()["polling_rate"], 1000)
        self.assertEqual(rc.NythProfile.read(self.dev, 4).decode()["buttons"]["left"], "click")
        self.assertEqual(json.loads(pathlib.Path(self.path("b.json")).read_text())["firmware"], 112)

    def test_full_width_panel_name_round_trips_without_overwriting_masks(self):
        name = "é" * 12  # 24 bytes, no NUL terminator
        masks = self.fake.button_set[0][27:]
        code, _, err = self.run_cli("set", "-p", "1", "--name", name)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.button_set[0][3:], name.encode() + masks)
        path = self.path("full.toml")
        self.assertEqual(self.run_cli("dump", "-p", "1", "-o", path)[0], 0)
        self.assertIn("No changes", self.run_cli("apply", path)[1])
        self.assertIn("max 24 bytes", self.run_cli("set", "-p", "1", "--name", name + "a")[2])
        self.assertEqual(len(self.fake.data_writes()), 1)
        with self.assertRaisesRegex(rc.RoccatError, "max 31 bytes"):
            rc.encode_macro({"name": "a" * 32, "steps": ["tap a"]})

    def test_copy_profile(self):
        self.run_cli("set", "-p", "1", "--cpi", "1200")
        code, out, err = self.run_cli("copy", "1", "2-5")
        self.assertEqual(code, 0, err)
        for p in range(1, 5):
            self.assertEqual(rc.NythProfile.read(self.dev, p + 1).decode()["cpi"]["levels"][0], 1200)
            self.assertEqual(self.fake.settings[p][2], p)

    def test_profile_info_show_reset(self):
        self.run_cli("profile", "4")
        self.assertEqual(self.fake.active, 3)
        out = self.run_cli("info")[1]
        self.assertIn("Firmware:       1.12", out)
        self.assertIn("Active profile: 4", out)
        out = self.run_cli("show", "-p", "1")[1]
        self.assertIn("side12", out)
        self.assertIn("[800]", out)
        self.run_cli("set", "-p", "1", "--polling", "125")
        self.assertIn("Reset", self.run_cli("reset", "--yes")[1])
        self.assertEqual(self.fake.settings[0][18], 3)


class NythSafetyTests(Base):
    DEVICE, FAKE = rc.Nyth, FakeNyth

    def drop_writes(self, report):
        """A mouse that acknowledges a report without storing it."""
        real = self.fake.set_feature
        self.fake.set_feature = lambda d: None if d[0] == report else real(d)

    def test_read_back_catches_a_write_that_did_not_stick(self):
        self.drop_writes(rc.R_BUTTONS)
        code, out, err = self.run_cli("bind", "-p", "1", "side1", "key:f5")
        self.assertEqual(code, 1)
        self.assertIn("did not store what was written (buttons)", err)
        self.assertRegex(err, r"restore with: roccat nyth restore \S+nyth-\d+-\d+\.json")

    def test_recovery_command_preserves_device_and_quotes_both_paths(self):
        self.drop_writes(rc.R_BUTTONS)
        device = "/dev/input/my mouse's config"
        os.environ["XDG_STATE_HOME"] = self.path("user's state")
        code, out, err = self.run_cli("-d", device, "bind", "-p", "1", "side1", "key:f5")
        self.assertEqual(code, 1)
        backup = out.split("Backup: ")[1].strip()
        self.assertEqual(shlex.split(err.split("restore with: ")[1]),
                         ["roccat", "nyth", "-d", device, "restore", backup])

    def test_same_second_backups_never_replace_a_previous_backup(self):
        clock = datetime.datetime(2026, 1, 1, 12, 34, 56)
        with mock.patch.object(rc.datetime, "datetime") as dt:
            dt.now.return_value = clock
            code, out, err = self.run_cli("backup")
            self.assertEqual(code, 0, err)
            full = pathlib.Path(out.split("written to ")[1].strip())
            original = full.read_bytes()
            for polling in ("500", "250"):
                self.assertEqual(self.run_cli("set", "-p", "1", "--polling", polling)[0], 0)
        self.assertEqual(full.read_bytes(), original)
        files = list(full.parent.iterdir())
        self.assertEqual(len(files), 3)
        saved = [json.loads(p.read_bytes())["profiles"] for p in files]
        self.assertEqual(sorted(len(profiles) for profiles in saved), [1, 1, 5])
        # Each automatic backup contains the state *before* the corresponding set.
        self.assertEqual(sorted(bytes.fromhex(p["1"]["settings"])[18] for p in saved), [2, 3, 3])

    def test_invalid_selectors_and_duplicate_bindings_do_not_write(self):
        cfg = self.path("settings.toml", "[profiles.1]\npolling_rate=250\n[profiles.2]\npolling_rate=500")
        path = self.path("before.json")
        self.run_cli("backup", "-o", path)
        self.run_cli("set", "-p", "1", "--polling", "250", "--no-backup")
        self.fake.writes.clear()
        for argv in [("apply", cfg, "-p", ""), ("restore", path, "-p", ""),
                     ("set", "-p", "1,5-3", "--polling", "125"),
                     ("set", "-p", "1", "--logo", "palette:3,6"),
                     ("set", "-p", "1", "--color", "ff00ff", "--logo", ""),
                     ("bind", "-p", "1", "left", "bogus", "left", "disabled"),
                     ("bind", "-p", "1", "thumb1", "click", "side1", "menu")]:
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(*argv)[0], 1)
        self.assertEqual(self.fake.data_writes(), [])
        self.assertFalse(os.path.exists(rc.state_dir("nyth")))

    def test_macro_mismatch_names_button_and_backup(self):
        self.drop_writes(rc.R_MACRO)
        code, out, err = self.run_cli("bind", "-p", "1", "shift-side1", "macro", "--step", "tap a")
        self.assertEqual(code, 1)
        self.assertIn("did not store what was written (macro shift-side1)", err)
        backup = out.split("Backup: ")[1].strip()
        self.assertTrue(pathlib.Path(backup).is_file())
        self.assertIn(f"restore with: roccat nyth restore {backup}", err)

    def test_incomplete_macro_after_failed_write_can_be_recovered(self):
        self.drop_writes(rc.R_MACRO)
        code, out, _ = self.run_cli("bind", "-p", "1", "side1", "macro", "--step", "tap a")
        self.assertEqual(code, 1)
        backup = out.split("Backup: ")[1].strip()
        # The current slot is empty; don't generate a second, unusable backup.
        self.assertIn("--no-backup", self.run_cli("restore", backup)[2])
        self.assertEqual(self.run_cli("restore", backup, "--no-backup")[0], 0)
        self.assertEqual(self.fake.buttons[0], DEFAULT_BUTTONS)

    def test_mixed_button_and_macro_mismatch_without_backup(self):
        self.drop_writes(rc.R_BUTTONS)
        code, _, err = self.run_cli("bind", "-p", "2", "left", "macro", "--step", "tap b", "--no-backup")
        self.assertEqual(code, 1)
        self.assertIn("did not store what was written (buttons, macro left)", err)
        self.assertNotIn("restore with", err)

    def test_read_error_during_verification_points_at_backup(self):
        read = self.fake.get_feature

        def fail_macro_read(rid, size):
            if rid == rc.R_MACRO:
                raise OSError("disconnected")
            return read(rid, size)

        self.fake.get_feature = fail_macro_read
        code, _, err = self.run_cli("bind", "-p", "1", "side1", "macro", "--step", "tap a")
        self.assertEqual(code, 1)
        self.assertIn("disconnected", err)
        self.assertIn("restore with: roccat nyth restore", err)

    def test_no_verify_skips_the_read_back(self):
        self.drop_writes(rc.R_BUTTONS)
        code, out, _ = self.run_cli("bind", "-p", "1", "side1", "key:f5", "--no-verify")
        self.assertEqual(code, 0)
        self.assertNotIn("verified", out)

    def test_successful_write_is_verified(self):
        self.assertIn("read back and verified", self.run_cli("set", "-p", "1", "--polling", "250")[1])

    def test_rejected_write_points_at_the_backup(self):
        real = self.fake.set_feature

        def reject_settings(d):
            real(d)
            if d[0] == rc.R_SETTINGS:
                self.fake.status = 2
        self.fake.set_feature = reject_settings
        code, _, err = self.run_cli("set", "-p", "1", "--polling", "250")
        self.assertEqual(code, 1)
        self.assertIn("invalid status", err)
        self.assertIn("may be partly written; restore with: roccat nyth restore", err)

    def test_invalid_nested_settings_abort_all_profiles(self):
        cases = [
            ("cpi.levles = [800]", "cpi.levles"),
            ("sensitivity.z = 2", "sensitivity.z"),
            ("lights.speeed = 3", "lights.speeed"),
            ('lights.logo = { colour = "ff8800" }', "lights.logo.colour"),
            ("lights.bottom.custm = true", "lights.bottom.custm"),
            ("polling_rate = 500.0", "polling_rate"),
            ("cpi.active = true", "cpi.active"),
            ('cpi.enabled = [true, "false", false, false, false]', "cpi.enabled"),
            ("cpi.enabled = [1, 0, 0, 0, 0]", "cpi.enabled"),
            ("cpi.levels = [800, 1600.0]", "cpi.levels"),
            ("sensitivity.advanced = 1", "sensitivity.advanced"),
            ("sensitivity.x = false", "sensitivity.x"),
            ("sensitivity.y = 2.0", "sensitivity.y"),
            ('lights.enabled = "false"', "lights.enabled"),
            ("lights.effect = 2", "lights.effect"),
            ("lights.color_effect = 255", "lights.color_effect"),
            ("lights.speed = true", "lights.speed"),
            ("lights.logo = false", "lights.logo"),
            ('lights.logo = ""', "lights.logo"),
            ("lights.bottom = []", "lights.bottom"),
            ("lights.logo.palette = true", "lights.logo.palette"),
            ("lights.logo.rgb = 123456", "lights.logo.rgb"),
            ('lights.bottom.custom = "false"', "lights.bottom.custom"),
            ("side_panel.name = 12", "side_panel.name"),
            ("side_panel.singles = true", "side_panel.singles"),
            ("side_panel.doubles = 1.0", "side_panel.doubles"),
            ('buttons = { side1 = "click", thumb1 = "menu" }', "side1"),
        ]
        for setting, field in cases:
            with self.subTest(setting=setting):
                path = self.path("bad.toml", f"[profiles.1]\npolling_rate = 250\n[profiles.2]\n{setting}\n")
                code, out, err = self.run_cli("apply", path)
                self.assertEqual(code, 1, err)
                self.assertIn("bad.toml: profile 2:", err)
                self.assertIn(field, err)
                self.assertNotIn("Backup:", out)
        self.assertEqual(self.fake.data_writes(), [])
        self.assertFalse(os.path.exists(rc.state_dir("nyth")))

    def test_macro_fields_require_their_declared_types(self):
        for field, value in [("loop", "true"), ("loop", "1.0"), ("set", "false"), ("name", "123"),
                             ("name", r'"a\u0000b"'), ("steps", '["tap a", 2]')]:
            with self.subTest(field=field, value=value):
                cfg = '[profiles.1]\nbuttons.side1 = "macro"\n[profiles.1.macros.side1]\n'
                if field != "steps":
                    cfg += 'steps = ["tap a"]\n'
                code, _, err = self.run_cli("apply", self.path("bad.toml", cfg + f"{field} = {value}"), "-n")
                self.assertEqual(code, 1)
                self.assertIn("profile 1: macro side1:", err)
                self.assertIn(field, err)
        self.assertEqual(self.fake.data_writes(), [])

    def test_restore_checks_all_macro_bindings_before_writing(self):
        self.run_cli("set", "-p", "1", "--polling", "250", "--no-backup")
        self.run_cli("bind", "-p", "2", "side1", "macro", "--step", "tap a", "--no-backup")
        backup = self.path("backup.json")
        self.run_cli("backup", "-o", backup)
        self.run_cli("reset", "--yes", "--no-backup")
        self.fake.writes.clear()

        data = json.loads(pathlib.Path(backup).read_text())
        profile = data["profiles"]["2"]
        macro = profile["macros"]["side1"]
        for macros, button in [({}, "side1"), ({"side1": macro, "side2": macro}, "side2")]:
            with self.subTest(button=button):
                profile["macros"] = macros
                bad = self.path("incomplete.json", json.dumps(data))
                code, out, err = self.run_cli("restore", bad)
                self.assertEqual(code, 1)
                self.assertIn("incomplete.json", err)
                self.assertIn("profile 2", err)
                self.assertIn(button, err)
                self.assertNotIn("Backup:", out)
                self.assertEqual(self.fake.writes, [])

        code, _, err = self.run_cli("restore", backup)
        self.assertEqual(code, 0, err)
        self.assertEqual(rc.POLLING[self.fake.settings[0][18]], 250)
        self.assertIn((1, rc.BUTTON_NAMES.index("side1")), self.fake.macros)

    def test_restore_rejects_corrupt_full_length_reports_before_open(self):
        # A valid change on profile 1 must not slip through before a bad profile 2.
        first = rc.NythProfile.read(self.dev, 1).to_json()
        first["settings"] = rc.checksum_settings(rc.encode_settings(DEFAULT_SETTINGS, {"polling_rate": 250})).hex()
        second = rc.NythProfile.read(self.dev, 2).to_json()
        self.fake.writes.clear()
        for field, offset, val, message in [
                ("buttons", 0, 0, "header"), ("buttons", 1, 12, "header"),
                ("button_set", 2, 3, "expected profile 2"), ("settings", 2, 0, "expected profile 2"),
                ("settings", 31, 0, "checksum"), ("settings", 3, 2, "sensitivity"),
                ("settings", 4, 12, "sensitivity"), ("settings", 5, 0, "sensitivity"),
                ("settings", 6, 0, "CPI"), ("settings", 6, 2, "CPI"),
                ("settings", 7, 1, "CPI"), ("settings", 17, 5, "CPI"),
                ("settings", 18, 4, "polling"), ("settings", 22, 4, "speed")]:
            with self.subTest(field=field, offset=offset, val=val):
                raw = bytearray.fromhex(second[field])
                raw[offset] = val
                if field == "settings" and offset < 31:
                    raw = rc.checksum_settings(raw)
                profiles = {"1": first, "2": {**second, field: raw.hex()}}
                path = self.path("bad.json", json.dumps({"tool": "roccat-nyth", "profiles": profiles}))
                code, _, err = self.run_cli("restore", path, "--no-backup", "--no-verify")
                self.assertEqual(code, 1, err)
                self.assertIn("profile 2", err)
                self.assertIn(message, err)
        rc.Nyth.open.assert_not_called()
        self.assertEqual(self.fake.writes, [])

    def test_raw_restore_does_not_install_unknown_lighting_effects(self):
        raw = bytearray(self.fake.settings[1])
        raw[20:22] = b"\xf0\xf1"
        self.fake.settings[1] = rc.checksum_settings(raw)
        path = self.path("effects.json")
        self.assertEqual(self.run_cli("backup", "-o", path)[0], 0)
        self.assertIn("No changes", self.run_cli("restore", path)[1])
        self.run_cli("reset", "--yes", "--no-backup")
        self.run_cli("set", "-p", "1", "--polling", "125", "--no-backup")
        self.fake.writes.clear()
        code, _, err = self.run_cli("restore", path)
        self.assertEqual(code, 1)
        self.assertIn("unknown lighting effect", err)
        self.assertEqual(self.fake.data_writes(), [])

    def test_maximum_macro_round_trips_through_raw_backup(self):
        cfg = self.path("maximum.toml", '''
[profiles.5]
buttons.shift-side12 = "macro"
[profiles.5.macros.shift-side12]
loop = 255
steps = ''' + json.dumps(["tap a 65535"] * 240))
        self.assertEqual(self.run_cli("apply", cfg)[0], 0)
        original = self.fake.macros[4, 39]
        path = self.path("maximum.json")
        self.assertEqual(self.run_cli("backup", "-o", path)[0], 0)
        self.run_cli("reset", "--yes", "--no-backup")
        code, _, err = self.run_cli("restore", path)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.macros[4, 39], original)

    def test_restore_rejects_invalid_macro_targets_and_metadata(self):
        self.run_cli("bind", "-p", "1", "side1", "macro", "--step", "tap a", "--no-backup")
        p = rc.NythProfile.read(self.dev, 1).to_json()
        original = p["macros"]["side1"]
        self.fake.writes.clear()
        for offset, val in [(0, 2), (1, 3), (2, 0), (75, 0), (76, 255), (78, 0), (82, 3)]:
            with self.subTest(offset=offset):
                raw = bytearray.fromhex(original)
                raw[offset] = val
                p["macros"] = {"side1": raw.hex()}
                path = self.path("bad.json", json.dumps({"tool": "roccat-nyth", "profiles": {"1": p}}))
                code, _, err = self.run_cli("restore", path)
                self.assertEqual(code, 1, err)
                self.assertIn("side1", err)
        p["macros"] = {"side1": original, "thumb1": original}
        path = self.path("bad.json", json.dumps({"tool": "roccat-nyth", "profiles": {"1": p}}))
        self.assertIn("duplicate", self.run_cli("restore", path)[2])
        self.assertEqual(self.fake.writes, [])

    def test_stale_or_corrupt_read_cannot_be_backed_up_and_written(self):
        for section in (self.fake.settings, self.fake.buttons, self.fake.button_set):
            with self.subTest(report=section[0][0]):
                original = section[0]
                section[0] = section[1]
                code, _, err = self.run_cli("set", "-p", "1", "--polling", "250")
                self.assertEqual(code, 1)
                self.assertIn("expected profile 1", err)
                section[0] = original
        self.fake.settings[0] = self.fake.settings[0][:-2] + b"\0\0"
        self.assertIn("checksum", self.run_cli("reset", "--yes")[2])
        self.assertFalse(os.path.exists(rc.state_dir("nyth")))
        self.assertEqual(self.fake.data_writes(), [])

    def test_bad_macro_reply_fails_verification_with_recovery_hint(self):
        get = self.fake.get_feature
        for n, (part, offset) in enumerate([(1, 0), (1, 1), (2, 1), (1, 2), (1, 3)], 1):
            with self.subTest(part=part, offset=offset):
                def corrupt(rid, size):
                    raw = bytearray(get(rid, size))
                    if rid == rc.R_MACRO and raw[1] == part:
                        raw[offset] ^= 1
                    return bytes(raw)

                with mock.patch.object(self.fake, "get_feature", corrupt):
                    code, _, err = self.run_cli("bind", "-p", str(n), "side1", "macro", "--step", "tap a")
                self.assertEqual(code, 1, err)
                self.assertIn("could not verify", err)
                self.assertIn("restore with:", err)

    def test_invalid_control_or_profile_reply_blocks_changes(self):
        get = self.fake.get_feature
        for report in (b"\x05\x03\0\x05", b"\x05\x04\x05\x05", b"\x05\x04\0\0", b"\x05\x04\0\x06"):
            with mock.patch.object(self.fake, "get_feature", return_value=report):
                self.assertEqual(self.run_cli("profile", "3")[0], 1)
        with mock.patch.object(self.fake, "get_feature", side_effect=lambda r, s:
                               b"\x07\x01\0" if r == rc.R_CONTROL else get(r, s)):
            self.assertEqual(self.run_cli("set", "-p", "1", "--polling", "125")[0], 1)
        self.assertEqual(self.fake.data_writes(), [])

    def test_wrong_interface_is_refused(self):
        self.fake.settings[0] = bytes(33)
        code, _, err = self.run_cli("show", "-p", "1")
        self.assertEqual(code, 1)
        self.assertIn("is this the Nyth's configuration interface?", err)

    def test_bad_input_gives_an_error_not_a_traceback(self):
        cases = [(["set", "-p", "abc", "--polling", "500"], "bad profile list"),
                 (["set", "-p", "1-", "--polling", "500"], "bad profile list"),
                 (["set", "-p", "1", "--cpi", "a,b"], "--cpi must be whole numbers"),
                 (["set", "-p", "1", "--logo", "palette:x"], "whole numbers"),
                 (["set", "-p", "1", "--cpi-active", "0"], "cpi.active must be 1-5"),
                 (["restore", self.path("r.json", '{"tool":"roccat-nyth","profiles":{"1":{"settings":"zz"}}}')],
                  "not a valid roccat-nyth backup"),
                 (["apply", self.path("a.toml", "[profiles.1]\ncpi = 5")], "profile 1: cpi must be a table"),
                 (["apply", self.path("b.toml", "[profiles.1.buttons]\nside1 = 5")], "must be a string"),
                 (["apply", self.path("c.toml", "[profiles.1.side_panel]\nsingles = 99999999")], "0-65535"),
                 (["dump", "-o", "/nonexistent/x.toml"], "No such file or directory")]
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertNotIn("Traceback", err)
        self.assertEqual(self.fake.data_writes(), [])


# ---------------------------------------------------------------------------- Arvo

class ArvoCodecTests(unittest.TestCase):
    def test_key_table_matches_roccat_tools(self):
        self.assertEqual([rc.HID_TO_ARVO[k] for k in (0x04, 0x2C, 0x82, 0xE0, 0xE7, 0x32)],
                         [0x12, 0xA8, 0x87, 0x7D, 0xA3, 0x00])  # a, space, ?, lctrl, rgui, non-US hash

    def test_shortcut_order_like_roccat_tools(self):
        s = rc.arvo_parse_action("key:alt+ctrl+shift+t")  # shift, ctrl, win, alt, key; released in reverse
        self.assertEqual(s, [(0xE1, 1), (0xE0, 1), (0xE2, 1), (0x17, 1),
                             (0x17, 0), (0xE2, 0), (0xE0, 0), (0xE1, 0)])
        self.assertEqual(rc.arvo_action_str(s), "key:shift+ctrl+alt+t")

    def test_sequences(self):
        steps = ["press leftshift", "tap h", "release leftshift", "tap i"]
        self.assertEqual(rc.arvo_action_str(rc.arvo_parse_action(steps)), steps)
        self.assertEqual(rc.arvo_parse_action("seq:tap h, tap i"), rc.arvo_parse_action(["tap h", "tap i"]))
        self.assertEqual(rc.arvo_action_str(rc.arvo_parse_action(["tap q"])), "key:q")
        # modifiers pressed out of roccat-tools' order are a sequence, not a shortcut
        steps = ["press leftctrl", "press leftshift", "tap t", "release leftshift", "release leftctrl"]
        self.assertEqual(rc.arvo_action_str(rc.arvo_parse_action(steps)), steps)

    def test_sequence_limits(self):
        for steps, msg in [(["tap a", "tap b", "tap c", "tap d", "tap e", "tap f"], "holds 10"),
                           (["press a"], "held down"), (["release a"], "isn't held"),
                           (["tap a 20"], "delays"), ("key:hash", "can't be sent"),
                           ("key:f13", "can't be sent")]:
            with self.assertRaisesRegex(rc.RoccatError, msg):
                rc.arvo_parse_action(steps)

    def test_mask(self):
        self.assertEqual(rc.mask_from_keys(["lwin", "rwin", "tab"]), 0b10011)
        self.assertEqual(rc.mask_from_keys(["lwin", "left-win"]), 0b00001)
        self.assertEqual(rc.mask_from_keys(["tab"] * 16), 0b10000)
        self.assertEqual(rc.keys_from_mask(0b01100), ["menu", "capslock"])
        with self.assertRaises(rc.RoccatError):
            rc.mask_from_keys(["esc"])


class ArvoCliTests(Base):
    DEVICE, FAKE = rc.Arvo, FakeArvo

    def test_info(self):
        out = self.run_cli("info")[1]
        self.assertIn("Firmware:       1.05", out)
        self.assertIn("Disabled keys:  tab", out)

    def test_bad_active_profile_reply_cannot_select_a_button_target(self):
        for reply in (bytes([rc.A_KEY_MASK, 3]), bytes([rc.A_PROFILE, 0]), bytes([rc.A_PROFILE, 6])):
            with self.subTest(reply=reply), mock.patch.object(self.fake, "get_feature", return_value=reply):
                for argv in (("bind", "1", "key:a"), ("profile", "--reapply")):
                    code, _, err = self.run_cli(*argv)
                    self.assertEqual(code, 1, err)
                    self.assertTrue(err)
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_invalid_mode_and_mask_are_not_silently_displayed(self):
        self.fake.mode = 2
        self.assertIn("invalid Arvo game mode", self.run_cli("info")[2])
        self.fake.mode, self.fake.mask = 1, 0x20
        self.assertIn("invalid Arvo key mask", self.run_cli("show")[2])

    def test_bind_writes_button_report(self):
        code, out, err = self.run_cli("bind", "1", "key:ctrl+c", "M2", "seq:tap h,tap i")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.strokes(1, 1), [("leftctrl", 1), ("c", 1), ("c", 0), ("leftctrl", 0)])
        self.assertEqual(self.fake.strokes(1, 2), [("h", 1), ("h", 0), ("i", 1), ("i", 0)])
        state = json.loads(pathlib.Path(rc.arvo_state_path()).read_text())
        self.assertEqual(state["profiles"]["1"]["buttons"]["1"], "key:ctrl+c")
        before = len(self.fake.writes)
        self.assertIn("No changes.", self.run_cli("bind", "1", "key:ctrl+c")[1])
        self.assertEqual(len(self.fake.writes), before)

    def reject_report(self, *prefix):
        write = self.fake.set_feature

        def reject(data):
            if data.startswith(bytes(prefix)):
                raise OSError("disconnected")
            write(data)

        return mock.patch.object(self.fake, "set_feature", reject)

    def test_partial_bind_records_only_successful_buttons(self):
        self.run_cli("bind", "1", "key:a", "2", "key:b")
        path = pathlib.Path(rc.arvo_state_path())
        before = path.read_text()
        with self.reject_report(rc.A_BUTTON, 1, 2):
            code, _, err = self.run_cli("bind", "-p", "1,2", "1", "key:c", "2", "key:d", "3", "key:e")
        self.assertEqual(code, 1)
        self.assertEqual(rc.load_state()[1]["buttons"], {1: "key:c", 2: "key:b"})
        self.assertEqual(path.with_suffix(".json.bak").read_text(), before)
        self.assertEqual(set(self.fake.buttons), {(1, 1), (1, 2)})
        self.assertIn("profile 1", err)
        self.assertIn("button 2", err)
        self.assertIn("disconnected", err)
        self.assertIn("wrote button 1", err)

        # Reverting M1 must actually send a report, not say "No changes."
        self.assertEqual(self.run_cli("bind", "1", "key:a")[0], 0)
        self.assertEqual(self.fake.strokes(1, 1), [("a", 1), ("a", 0)])

    def test_failed_first_write_does_not_create_state(self):
        with self.reject_report(rc.A_BUTTON):
            code, _, err = self.run_cli("bind", "1", "key:a")
        self.assertEqual(code, 1)
        self.assertIn("button 1", err)
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_partial_mode_write_records_buttons_and_mode_but_not_mask(self):
        cfg = self.path("mode.toml", '''
[profiles.1]
name = "Work"
game_mode = false
disabled_keys = ["lwin"]
buttons = { 1 = "key:a" }
''')
        with self.reject_report(rc.A_KEY_MASK):
            code, _, err = self.run_cli("apply", cfg)
        self.assertEqual(code, 1)
        self.assertIn("key mask", err)
        self.assertEqual((self.fake.mode, self.fake.mask), (0, 0x10))
        self.assertEqual(rc.load_state()[1], {"name": "Default", "game_mode": False,
                                               "disabled_keys": ["tab"], "buttons": {1: "key:a"}})
        self.fake.writes.clear()
        self.assertEqual(self.run_cli("apply", cfg)[0], 0)
        self.assertEqual(self.fake.mask, 1)
        self.assertFalse(any(w[0] == rc.A_BUTTON for w in self.fake.writes))
        self.assertEqual(rc.load_state()[1]["name"], "Work")

    def test_state_save_error_does_not_hide_partial_write(self):
        with self.reject_report(rc.A_BUTTON, 1, 2), \
                mock.patch.object(rc, "save_state", side_effect=OSError("disk full")):
            code, _, err = self.run_cli("bind", "1", "key:a", "2", "key:b")
        self.assertEqual(code, 1)
        self.assertIn("wrote button 1", err)
        self.assertIn("button 2", err)
        self.assertIn("disconnected", err)
        self.assertIn("profiles.json", err)
        self.assertIn("disk full", err)

    def test_interrupt_during_button_delay_preserves_binding(self):
        self.dev.sleep = mock.Mock(side_effect=KeyboardInterrupt)
        self.assertEqual(self.run_cli("bind", "1", "key:a")[0], 130)
        self.assertEqual(rc.load_state()[1]["buttons"], {1: "key:a"})

    def test_interrupt_reports_failed_state_save_and_retains_exit_status(self):
        self.dev.sleep = mock.Mock(side_effect=KeyboardInterrupt)
        with mock.patch.object(rc, "save_state", side_effect=OSError("disk full")):
            code, _, err = self.run_cli("bind", "1", "key:a")
        self.assertEqual(code, 130)
        self.assertIn("profiles.json", err)
        self.assertIn("disk full", err)
        self.assertIn("wrote button 1", err)
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_read_modify_write_uses_snapshot_after_device_lock(self):
        # Another process finishes a bind immediately before this one acquires the device lock.
        self.run_cli("bind", "1", "key:a")
        path = self.path("later.toml", '[profiles.1.buttons]\n3 = "key:c"')

        def finish_first_writer(args):
            rc.Arvo.open.side_effect = None
            self.assertEqual(self.run_cli("bind", "2", "key:b")[0], 0)
            return self.dev

        for cmd in [("apply", path), ("bind", "3", "key:c"), ("sync", "-p", "1")]:
            with self.subTest(cmd=cmd):
                self.run_cli("bind", "2", "key:d", "3", "key:e")
                rc.Arvo.open.side_effect = finish_first_writer
                self.assertEqual(self.run_cli(*cmd)[0], 0)
                self.assertEqual(rc.load_state()[1]["buttons"][2], "key:b")
                self.assertEqual(self.fake.strokes(1, 2), [("b", 1), ("b", 0)])

    def test_concurrent_keyboard_cannot_claim_same_state(self):
        args = rc.build_parser().parse_args(["arvo", "-d", "/dev/hidraw1", "bind", "1", "key:a"])
        with rc.arvo_session(args):
            code, _, err = self.run_cli("-d", "/dev/hidraw2", "bind", "1", "key:b")
            self.assertEqual(code, 1)
            self.assertIn("in use", err)
            self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.run_cli("-d", "/dev/hidraw2", "bind", "1", "key:b")[0], 0)

    def test_two_keyboards_keep_separate_bindings_settings_and_backups(self):
        first, second = self.fake, FakeArvo()
        first.usb_identifier, second.usb_identifier = "usb:port-a", "usb:port-b"
        dev2 = rc.Arvo(second, sleep=lambda s: None)
        self.assertEqual(self.run_cli("-d", "/dev/hidraw1", "bind", "1", "key:a")[0], 0)
        self.assertEqual(self.run_cli("set", "--game-mode", "off", "--disable", "lwin")[0], 0)
        primary = pathlib.Path(rc.arvo_state_path())
        before = primary.read_bytes()
        # The second device now has the same hidraw number the first used to have.
        rc.Arvo.open.return_value = dev2
        self.assertIn("no saved profiles", self.run_cli("sync")[2])
        self.assertEqual(second.writes, [])
        self.assertEqual(self.run_cli("-d", "/dev/hidraw1", "bind", "1", "key:a")[0], 0)
        self.assertIn((1, 1), second.buttons)
        self.assertEqual(self.run_cli("bind", "1", "key:b")[0], 0)
        secondary, = primary.parent.glob("profiles-*.json")
        self.assertEqual(json.loads(secondary.with_suffix(".json.bak").read_bytes())
                         ["profiles"]["1"]["buttons"]["1"], "key:a")
        self.assertIn('1 = "key:b"', self.run_cli("dump", "-p", "1")[1])
        self.assertIn("key:b", self.run_cli("show", "-p", "1")[1])
        self.assertEqual(self.run_cli("profile", "--reapply")[0], 0)
        self.assertEqual((second.mode, second.mask), (1, 16))
        self.assertEqual(primary.read_bytes(), before)
        rc.Arvo.open.return_value = self.dev
        self.assertIn("No changes", self.run_cli("-d", "/dev/hidraw9", "bind", "1", "key:a")[1])
        self.assertEqual(self.run_cli("sync", "-p", "1")[0], 0)
        self.assertEqual((first.mode, first.mask), (0, 1))
        self.assertEqual(first.strokes(1, 1), [("a", 1), ("a", 0)])
        self.assertEqual(second.strokes(1, 1), [("b", 1), ("b", 0)])

    def test_legacy_state_claim_preserves_offline_export_and_dry_run(self):
        path = pathlib.Path(rc.arvo_state_path())
        path.parent.mkdir()
        old = '{"profiles":{"1":{"buttons":{"1":"key:a"}}}}'
        path.write_text(old)
        self.fake.usb_identifier = "usb:port-a"
        self.assertIn("No changes", self.run_cli("bind", "1", "key:a", "-n")[1])
        self.assertEqual(path.read_text(), old)
        self.assertFalse(path.with_suffix(".json.bak").exists())
        self.assertIn("No changes", self.run_cli("bind", "1", "key:a")[1])
        self.assertEqual(json.loads(path.read_text())["device"], self.dev.state_key(None))
        self.assertEqual(path.with_suffix(".json.bak").read_text(), old)
        rc.Arvo.open.side_effect = rc.RoccatError("no keyboard")
        self.assertIn('1 = "key:a"', self.run_cli("dump", "-p", "1")[1])
        self.assertIn("key:a", self.run_cli("show", "-p", "1")[1])
        self.assertEqual(self.run_cli("-d", "/dev/hidraw9", "dump")[0], 1)
        self.assertEqual(self.fake.writes, [])

    def test_force_is_limited_to_supplied_buttons_and_settings(self):
        self.run_cli("bind", "1", "key:a", "2", "key:b")
        self.run_cli("game-mode", "off")
        self.fake.writes.clear()
        cfg = self.path("one.toml", '[profiles.1.buttons]\n1 = "key:a"')
        code, out, err = self.run_cli("apply", cfg, "--force", "-n")
        self.assertEqual(code, 0, err)
        self.assertIn("buttons.1: unchanged; rewriting", out)
        self.assertNotIn("buttons.2", out)
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.run_cli("apply", cfg, "--force")[0], 0)
        self.assertEqual(self.fake.writes, [self.fake.buttons[1, 1]])
        self.assertEqual(self.fake.mode, 0)
        self.assertEqual(rc.load_state()[1]["buttons"], {1: "key:a", 2: "key:b"})
        self.fake.writes.clear()
        name = self.path("name.toml", '[profiles.1]\nname = "Local"')
        self.assertEqual(self.run_cli("apply", name, "--force")[0], 0)
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(rc.load_state()[1]["name"], "Local")
        mask = self.path("mask.toml", '[profiles.1]\ndisabled_keys = ["tab"]')
        self.assertEqual(self.run_cli("apply", mask, "--force")[0], 0)
        self.assertEqual(self.fake.writes, [bytes([rc.A_KEY_MASK, 16])])

    def test_mode_and_mask_update_independently(self):
        self.fake.mode = 0  # mode key toggled since the last profile activation
        mask = self.path("mask.toml", '[profiles.1]\ndisabled_keys = ["menu"]')
        self.assertEqual(self.run_cli("apply", mask)[0], 0)
        self.assertEqual(self.fake.mode, 0)
        self.assertEqual(self.fake.writes, [bytes([rc.A_KEY_MASK, 4])])
        self.fake.mask = 1
        self.assertEqual(self.run_cli("set", "--game-mode", "off")[0], 0)
        self.assertEqual(self.fake.mask, 1)
        self.assertEqual(self.fake.writes[-1], bytes([rc.A_MODE_KEY, 0]))
        self.assertEqual(self.run_cli("sync")[0], 0)
        self.assertEqual(self.fake.writes[-2:], [bytes([rc.A_MODE_KEY, 0]), bytes([rc.A_KEY_MASK, 4])])

    def test_bind_other_profile_doesnt_touch_game_mode(self):
        self.run_cli("bind", "-p", "3", "5", "key:f12")
        self.assertEqual(set(self.fake.buttons), {(3, 5)})
        self.assertFalse([w for w in self.fake.writes if w[0] in (rc.A_MODE_KEY, rc.A_KEY_MASK)])

    def test_game_mode_stored_and_applied_on_activate(self):
        code, out, err = self.run_cli("set", "-p", "2", "--game-mode", "off", "--disable", "lwin,rwin")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.fake.mode, self.fake.mask), (1, 0x10))  # profile 2 isn't active
        self.assertIn("applies when activated", out)
        self.run_cli("profile", "2")
        self.assertEqual((self.fake.active, self.fake.mode, self.fake.mask), (2, 0, 0b11))
        self.run_cli("set", "--disable", "none")  # active profile: written now
        self.assertEqual(self.fake.mask, 0)

    def test_dry_run(self):
        self.assertIn("Dry run", self.run_cli("bind", "1", "key:a", "-n")[1])
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_apply_dump_round_trip(self):
        code, out, err = self.run_cli("apply", self.path("arvo.toml", '''
[profiles.1]
name = "Work"
game_mode = false
disabled_keys = []
[profiles.1.buttons]
1 = "key:ctrl+shift+t"
2 = ["press leftctrl", "tap c", "tap v", "release leftctrl"]
3 = "disabled"
[profiles.4.buttons]
1 = "key:f12"
'''))
        self.assertEqual(code, 0, err)
        self.assertEqual((self.fake.mode, self.fake.mask), (0, 0))
        self.assertEqual(len(self.fake.strokes(1, 2)), 6)
        self.assertEqual(self.fake.buttons[(1, 3)][3:], bytes(21))
        self.assertIn((4, 1), self.fake.buttons)
        self.run_cli("dump", "-o", self.path("d.toml"))
        self.assertIn('name = "Work"', pathlib.Path(self.path("d.toml")).read_text())
        before = len(self.fake.writes)
        self.assertIn("No changes.", self.run_cli("apply", self.path("d.toml"))[1])
        self.assertEqual(len(self.fake.writes), before)

    def test_bad_file_rejected_before_writing(self):
        code, _, err = self.run_cli("apply", self.path("bad.toml", '[profiles.1.buttons]\n6 = "key:a"\n'))
        self.assertEqual(code, 1)
        self.assertIn("1-5", err)
        self.assertEqual(self.fake.writes, [])

    def test_ambiguous_bindings_masks_and_selectors_are_rejected(self):
        cfg = self.path("input.toml", '[profiles.1.buttons]\n1="key:a"\n[profiles.2.buttons]\n2="key:b"')
        for argv in [("apply", cfg, "-p", ""), ("apply", cfg, "-p", "1,9-2"),
                     ("bind", "M1", "bogus", "1", "key:b"), ("bind", "1", "key:a", "1", "key:b"),
                     ("bind", "mm1", "key:b"), ("set", "--disable", ""), ("set", "--disable", "lwin,,rwin")]:
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(*argv)[0], 1)
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_bad_arvo_toml_cannot_write_an_earlier_profile(self):
        for setting in ('game_mode = "false"', 'name = 2', 'buttons.01 = "key:b"', 'buttons."²" = "key:b"',
                        'buttons.1 = "key:ctrl++b"', 'buttons.1 = []', 'disabled_keys = ["tab", false]'):
            with self.subTest(setting=setting):
                cfg = '[profiles.1]\nbuttons.1 = "key:a"\n[profiles.2]\n' + setting
                code, _, err = self.run_cli("apply", self.path("bad.toml", cfg), "--force")
                self.assertEqual(code, 1)
                self.assertIn("bad.toml: profile 2:", err)
        rc.Arvo.open.assert_not_called()
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_sync_and_reapply(self):
        self.run_cli("bind", "1", "key:a", "2", "key:b")
        self.fake.buttons.clear()
        self.assertEqual(self.run_cli("sync", "-p", "1")[0], 0)
        self.assertEqual(set(self.fake.buttons), {(1, 1), (1, 2)})
        self.fake.mode = 0  # someone pressed the mode key
        self.run_cli("profile", "--reapply")
        self.assertEqual(self.fake.mode, 1)

    def test_invalid_saved_actions_and_masks_block_writes(self):
        path = pathlib.Path(rc.arvo_state_path())
        path.parent.mkdir()
        for command, bad, message in [(("sync",), {"buttons": {"1": "key:f13"}}, "button 1"),
                                      (("sync",), {"buttons": {"2": ["press a"]}}, "held down"),
                                      (("profile", "2"), {"disabled_keys": ["esc"]}, "esc"),
                                      (("profile", "2"), {"disabled_keys": [1]}, "list of key names")]:
            with self.subTest(command=command, bad=bad):
                text = json.dumps({"tool": "roccat-arvo", "format": 1,
                                   "profiles": {"1": {"buttons": {"1": "key:a"}}, "2": bad}})
                path.write_text(text)
                code, _, err = self.run_cli(*command)
                self.assertEqual(code, 1)
                self.assertIn("profiles.json", err)
                self.assertIn("profile 2", err)
                self.assertIn(message, err)
                self.assertEqual(self.fake.writes, [])
                self.assertEqual(path.read_text(), text)
                self.assertFalse(path.with_suffix(".json.bak").exists())

    def test_damaged_state_file_is_reported(self):
        os.makedirs(os.path.dirname(rc.arvo_state_path()))
        for text in ("{", "[]", "{}", '{"profiles": {"6": {}}}', '{"profiles": {"1": 3}}',
                     '{"profiles": {"1": {"buttons": {"1":"bad", "1":"key:b"}}}}',
                     '{"tool": "roccat-nyth", "profiles": {"1": {}}}', '{"format": 2, "profiles": {"1": {}}}',
                     '{"profiles": {"1": {"name": null}}}', '{"profiles": {"1": {"buttons": {"x": "key:a"}}}}'):
            pathlib.Path(rc.arvo_state_path()).write_text(text)
            code, _, err = self.run_cli("bind", "1", "key:a")
            self.assertEqual(code, 1, text)
            self.assertIn("profiles.json", err)
        self.assertEqual(self.fake.writes, [])

    def test_bad_input_gives_an_error_not_a_traceback(self):
        for argv, message in [(["set", "-p", "x", "--name", "a"], "bad profile list"),
                              (["apply", self.path("a.toml", "[profiles.1]\nbuttons = 3")], "buttons must be a table"),
                              (["apply", self.path("b.toml", "[profiles.1.buttons]\n1 = [1, 2]")], "bad step 1"),
                              (["apply", self.path("c.toml", "[profiles.1]\ndisabled_keys = [1]")], "list of key names")]:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual((code, self.fake.writes), (1, []))
                self.assertIn(message, err)

    def test_show(self):
        self.run_cli("bind", "1", "key:ctrl+c")
        out = self.run_cli("show", "-p", "1")[1]
        self.assertIn("[active]", out)
        self.assertIn("M1          key:ctrl+c", out)
        self.assertIn("M2          unknown", out)


# ---------------------------------------------------------------------------- shared

class HidrawTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.path = root / "hidraw3"
        self.path.touch()
        self.alias = root / "mouse"
        self.alias.symlink_to(self.path)
        # Simulate the device number on the open fd, independently of the path used to open it.
        st = os.stat(os.devnull)
        self.node = root / f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}"
        self.node.mkdir()
        (root / "hidraw").mkdir()
        (self.node / "subsystem").symlink_to(root / "hidraw")
        hid = root / "usb-interface" / "hid-device"
        hid.mkdir(parents=True)
        (self.node / "device").symlink_to(hid)
        self.uevent = hid / "uevent"
        self.interface = hid.parent / "bInterfaceNumber"
        self.interface.write_text("00\n")
        self.enterContext(mock.patch.object(rc, "SYS_DEV_CHAR", str(root)))
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(root)}))
        self.enterContext(mock.patch.object(rc.os, "fstat", return_value=st))
        self.ioctl = self.enterContext(mock.patch.object(rc.fcntl, "ioctl"))

    def open_device(self, tool, path=None):
        dev = tool.open(mock.Mock(device=path, verbose=False))
        self.addCleanup(os.close, dev.t.fd)
        return dev

    def test_verified_config_nodes_accept_symlinks(self):
        for tool, product in [(rc.Nyth, "2E7C"), (rc.Nyth, "2E7D"), (rc.Arvo, "30D4")]:
            with self.subTest(product=product):
                self.uevent.write_text(f"HID_ID=0003:00001E7D:0000{product}\n")
                dev = tool.open(mock.Mock(device=str(self.alias), verbose=False))
                os.close(dev.t.fd)
        self.ioctl.assert_not_called()

    def test_arvo_identifier_tracks_usb_port_and_serial_not_hidraw_alias(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:000030D4\n")
        dev = self.open_device(rc.Arvo, str(self.alias))
        key = dev.state_key(str(self.alias))
        self.assertEqual(key, dev.state_key(str(self.path)))
        serial = self.interface.parent.parent / "serial"
        serial.write_text("ABC123\n")
        with_serial = dev.state_key(None)
        self.assertNotEqual(key, with_serial)
        serial.write_text("ABC124\n")
        self.assertNotEqual(with_serial, dev.state_key(None))
        self.ioctl.assert_not_called()

    def test_explicit_device_must_match_before_any_feature_report(self):
        for identity, interface in [("0003:0000046D:00002E7C", "00"),  # vendor
                                    ("0003:00001E7D:000030D4", "00"),  # other Roccat model
                                    ("0005:00001E7D:00002E7C", "00"),  # non-USB bus
                                    ("0003:00001E7D:00002E7C", "01"),  # keyboard interface
                                    ("0003:00001E7D:00002E7C", "?"),
                                    ("not a HID ID", "00")]:
            with self.subTest(identity=identity, interface=interface):
                self.uevent.write_text(f"HID_ID={identity}\n")
                self.interface.write_text(interface)
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    code = rc.main(["nyth", "-d", str(self.alias), "reset", "--yes", "--no-backup"])
                self.assertEqual(code, 1)
                self.assertIn(str(self.alias), err.getvalue())
                self.ioctl.assert_not_called()
        # Rejection must release the lock, even after repeated failed opens.
        self.interface.write_text("00\n")
        self.uevent.write_text("HID_ID=0003:00001E7D:00002E7C\n")
        self.open_device(rc.Nyth, str(self.alias))

    def test_autodetection_skips_unknown_interfaces_and_rechecks_open_fd(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:000030D4\n")
        candidates = [{"path": str(self.path), "interface": -1}]
        with mock.patch.object(rc, "find_devices", return_value=candidates):
            with self.assertRaises(rc.RoccatError):
                self.open_device(rc.Arvo)
            candidates[0]["interface"] = 0
            with self.assertRaises(rc.RoccatError):
                self.open_device(rc.Nyth)
            self.open_device(rc.Arvo)
        self.ioctl.assert_not_called()

    def test_unverifiable_interface_and_non_hidraw_nodes_are_refused(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:000030D4\n")
        self.interface.unlink()
        with self.assertRaises(rc.RoccatError):
            self.open_device(rc.Arvo, str(self.path))
        self.interface.write_text("00\n")
        (self.node / "subsystem").unlink()
        with self.assertRaises(rc.RoccatError):
            self.open_device(rc.Arvo, str(self.path))
        self.ioctl.assert_not_called()

    def test_short_button_read_cannot_replace_a_backup(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:00002E7C\n")
        dev = self.open_device(rc.Nyth, str(self.path))
        dev.sleep = lambda seconds: None
        fake = FakeNyth()

        def transfer(fd, request, buf, mutate):
            if request == rc._ioc(0x06, len(buf)):
                fake.set_feature(buf)
                return len(buf)
            data = fake.get_feature(buf[0], len(buf))
            if buf[0] == rc.R_BUTTONS:
                data = data[:60]  # valid report header, truncated payload
            buf[:len(data)] = data
            return len(data)

        self.ioctl.side_effect = transfer
        backup = self.path.with_name("backup.json")
        backup.write_text("previous backup")
        with mock.patch.object(rc.Nyth, "open", return_value=dev), contextlib.redirect_stderr(io.StringIO()) as err:
            code = rc.main(["nyth", "backup", "-o", str(backup)])
        self.assertEqual(code, 1)
        self.assertIn("expected 123 bytes, got 60", err.getvalue())
        self.assertEqual(backup.read_text(), "previous backup")
        self.assertEqual(fake.data_writes(), [])

    def test_short_arvo_button_write_is_not_saved(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:000030D4\n")
        dev = self.open_device(rc.Arvo, str(self.path))

        def transfer(fd, request, buf, mutate):
            if buf[0] == rc.A_PROFILE:
                buf[1] = 1
                return len(buf)
            self.assertEqual(buf[0], rc.A_BUTTON)
            return len(buf) - 1

        self.ioctl.side_effect = transfer
        with (mock.patch.object(rc.Arvo, "open", return_value=dev),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err):
            code = rc.main(["arvo", "bind", "1", "key:a"])
        self.assertEqual(code, 1)
        self.assertIn("expected 24 bytes, got 23", err.getvalue())
        self.assertFalse(os.path.exists(rc.arvo_state_path()))

    def test_arvo_show_does_not_hide_a_short_read_as_offline(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:000030D4\n")
        dev = self.open_device(rc.Arvo, str(self.path))
        self.ioctl.return_value = 1
        with mock.patch.object(rc.Arvo, "open", return_value=dev), contextlib.redirect_stderr(io.StringIO()) as err:
            code = rc.main(["arvo", "show"])
        self.assertEqual(code, 1)
        self.assertIn("expected 2 bytes, got 1", err.getvalue())

    def test_feature_counts_include_report_id_and_large_macros(self):
        self.uevent.write_text("HID_ID=0003:00001E7D:00002E7C\n")
        dev = self.open_device(rc.Nyth, str(self.path))
        self.ioctl.return_value = rc.SZ_MACRO_REPORT
        report = bytes([rc.R_MACRO]).ljust(rc.SZ_MACRO_REPORT, b"\0")
        self.assertEqual(dev.get(rc.R_MACRO, len(report)), report)
        dev.set(report)
        for count in (0, 60, 124):
            with self.subTest(count=count):
                self.ioctl.return_value = count
                with self.assertRaisesRegex(rc.RoccatError, rf"0x07.*123 bytes.*{count}"):
                    dev.get(rc.R_BUTTONS, 123)
                with self.assertRaisesRegex(rc.RoccatError, rf"0x07.*123 bytes.*{count}"):
                    dev.set(DEFAULT_BUTTONS)


class SharedTests(unittest.TestCase):
    def test_find_devices_from_fake_sysfs(self):
        with tempfile.TemporaryDirectory() as root:
            for n, intf, vid, pid in ((3, 0, "1E7D", "2E7C"), (4, 1, "1E7D", "2E7C"), (5, 0, "1E7D", "30D4"),
                                      (6, 0, "046D", "C52B")):
                intf_dir = os.path.join(root, "devices", f"1-1:1.{intf}-{n}")
                hid = os.path.join(intf_dir, f"0003:{vid}:{pid}.000{n}")
                os.makedirs(hid)
                pathlib.Path(intf_dir, "bInterfaceNumber").write_text(f"{intf:02x}\n")
                pathlib.Path(hid, "uevent").write_text(f"HID_ID=0003:0000{vid}:0000{pid}\nHID_NAME=ROCCAT\n")
                os.makedirs(node := os.path.join(root, "class", f"hidraw{n}"))
                os.symlink(hid, os.path.join(node, "device"))
            found = lambda cls: [(d["path"], d["interface"]) for d in  # noqa: E731
                                 rc.find_devices(cls.PRODUCTS, os.path.join(root, "class"))]
            self.assertEqual(found(rc.Nyth), [("/dev/hidraw3", 0), ("/dev/hidraw4", 1)])
            self.assertEqual(found(rc.Arvo), [("/dev/hidraw5", 0)])

    def test_atomic_json_preserves_adjacent_files_and_cleans_up_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            target = pathlib.Path(root, "profiles.json")
            adjacent = pathlib.Path(root, "profiles.json.tmp")
            adjacent.write_text("unrelated")
            target.write_text("old")
            with mock.patch.object(rc.json, "dump", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    rc.write_json(str(target), {"new": 1})
            self.assertEqual(target.read_text(), "old")
            rc.write_json(str(target), {"new": 2})
            self.assertEqual(json.loads(target.read_text()), {"new": 2})
            self.assertEqual(adjacent.read_text(), "unrelated")
            self.assertEqual(set(target.parent.iterdir()), {target, adjacent})

    def test_profile_lists_and_symlink_names(self):
        self.assertEqual(rc.parse_profiles("1,3-5,3"), [1, 3, 4, 5])
        self.assertEqual(rc.parse_profiles(None, default=[2]), [2])
        for bad in ("6", "5-1", "1,4-3", "1,9-2", "0-1", "1-6", "", "1,", "9" * 5000):
            with self.subTest(bad=bad), self.assertRaises(rc.RoccatError):
                rc.parse_profiles(bad)
        with mock.patch.object(rc.sys, "argv", ["/usr/bin/roccat-arvo"]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rc.main(["actions"]), 0)
        self.assertIn("M1-M5", out.getvalue())

    def test_missing_or_busy_device_node(self):
        with self.assertRaisesRegex(rc.RoccatError, "cannot open /nonexistent/hidraw9"):
            rc.Hidraw("/nonexistent/hidraw9")
        with tempfile.NamedTemporaryFile() as f:
            first = rc.Hidraw(f.name)
            with self.assertRaisesRegex(rc.RoccatError, "in use by another roccat process"):
                rc.Hidraw(f.name)
            os.close(first.fd)

    def test_closed_pipe_exits_quietly(self):
        with mock.patch.object(rc, "cmd_keys", side_effect=BrokenPipeError), \
                mock.patch.object(rc.os, "dup2") as dup2, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(rc.main(["nyth", "keys"]), 141)  # e.g. `roccat nyth keys | head -1`
        self.assertEqual(err.getvalue(), "")
        dup2.assert_called_once()

    def test_man_pages_cover_every_command_and_option(self):
        root = HERE.parent
        spec_version = re.search(r"^Version:\s*(\S+)", (root / "roccat-cli.spec").read_text(), re.M)[1]
        self.assertEqual(spec_version, rc.VERSION)
        tools = rc.build_parser()._subparsers._group_actions[0].choices
        for tool, parser in tools.items():
            page = (root / "man" / f"roccat-{tool}.1").read_text().replace("\\-", "-")
            self.assertIn(f'"roccat-cli {rc.VERSION}"', page)
            for cmd, sub in parser._subparsers._group_actions[0].choices.items():
                with self.subTest(tool=tool, command=cmd):
                    self.assertRegex(page, rf"(?m)^(?:\.(?:B|BR|BI) .*\b|\\fB){re.escape(cmd)}\b", f"{cmd} not documented")
                    for action in sub._actions:
                        for opt in action.option_strings:
                            if opt.startswith("--") and opt != "--help":
                                self.assertIn(opt, page, f"{tool} {cmd} {opt} not documented")
        for name in ("roccat.1", "roccat-profiles.5"):
            self.assertIn(f'"roccat-cli {rc.VERSION}"', (root / "man" / name).read_text())

    def test_toml_header_and_profile_numbers_are_strict(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root, "input.toml")
            for bad in ("extra = true", "format = 2", "format = true", "format = 1.0", 'format = "1"',
                        "[profiles.01]", '[profiles."²"]', "[profiles.6]", "[other]"):
                with self.subTest(bad=bad):
                    path.write_text(bad + "\n[profiles.1]\n")
                    with self.assertRaisesRegex(rc.RoccatError, "input.toml"):
                        rc.load_toml(str(path))
            path.write_bytes(b"[profiles.1]\n# \xff")
            with self.assertRaisesRegex(rc.RoccatError, "input.toml"):
                rc.load_toml(str(path))

    def test_toml_dump_round_trips(self):
        data = {"format": 1, "profiles": {"1": {"a": [True, False], "t": {"x": "q\"", "n": 3},
                                                "long": [f"step {i}" for i in range(20)]}}}
        self.assertEqual(rc.tomllib.loads("\n".join(rc.toml_dump(data))), data)


if __name__ == "__main__":
    unittest.main()
