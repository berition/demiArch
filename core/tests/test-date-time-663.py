#!/usr/bin/env python3
"""Date & Time settings (demiArch #663): the clock format helper, "demiarch clock", the
Date & Time page of the Settings window, and the calendar popup sharing the settings.
No Hyprland. The page check runs under Xvfb when it is available.

  core/tests/test-date-time-663.py
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HYPR = os.path.join(REPO, "desktops", "shared", "hypr")
CLI = os.path.join(REPO, "tools", "clock")
WINDOW = os.path.join(HYPR, "settings-window.py")
CALENDAR = os.path.join(HYPR, "calendar-panel.py")
NOW = datetime.datetime(2026, 12, 25, 13, 4, 9)
TODAY = ("Friday, December 25th, 2026", "13:04:09")
LOCALES = ("en_US.UTF-8", "en_GB.UTF-8", "sv_SE.UTF-8", "ja_JP.UTF-8", "C")


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


cf = load("clock_format", os.path.join(HYPR, "clock_format.py"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-663-")
        self.env = os.environ.copy()
        for name in ("LC_ALL", "LC_TIME", "LANG", "DEMIARCH_CLOCK_NOW"):
            self.env.pop(name, None)
        for name, sub in (("HOME", ""), ("XDG_CONFIG_HOME", ".config"),
                          ("XDG_STATE_HOME", ".local/state"), ("XDG_RUNTIME_DIR", "run")):
            path = os.path.join(self.tmp, sub) if sub else self.tmp
            os.makedirs(path, mode=0o700, exist_ok=True)
            self.env[name] = path
        self.env["DEMIARCH_LOCALE_CONF"] = os.path.join(self.tmp, "none")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.config = os.path.join(self.tmp, ".config", "demiarch", "clock.json")
        self._saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(self.env)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, data):
        os.makedirs(os.path.dirname(self.config), exist_ok=True)
        with open(self.config, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))

    def cards(self, locale=None, now=NOW):
        env = dict(self.env)
        if locale:
            env["LC_ALL"] = locale
        code = ("import json,sys,datetime,clock_format as c;"
                "print(json.dumps(c.format_bar_cards(datetime.datetime.fromisoformat(sys.argv[1]))))")
        out = subprocess.run([sys.executable, "-c", code, now.isoformat()], cwd=HYPR, env=env,
                             capture_output=True, text=True, check=True).stdout
        return tuple(json.loads(out))

    def cli(self, *args):
        return subprocess.run(["bash", CLI, *args], env=self.env, capture_output=True, text=True,
                              timeout=30)


class FormatterTests(Base):
    def test_auto_is_todays_output_in_every_locale(self):
        for loc in LOCALES:
            self.assertEqual(self.cards(loc), TODAY, loc)
        self.assertEqual(self.cards(), TODAY)
        self.write({"hour": "auto", "seconds": "auto", "date_style": "auto"})
        for loc in LOCALES:
            self.assertEqual(self.cards(loc), TODAY, loc)

    def test_bar_functions_match_today_without_settings(self):
        bar = load("demiarch_bar_663", os.path.join(HYPR, "demiarch-bar.py"))
        self.assertEqual(bar.format_clock_cards(NOW), TODAY)

    def test_locale_style_uses_49_order_and_short_form(self):
        self.write({"date_style": "locale"})
        want = {
            "en_US.UTF-8": "Fri, Dec 25, 2026",
            "en_GB.UTF-8": "Fri 25 Dec 2026",
            "sv_SE.UTF-8": "Fri, Dec 25, 2026",
            "ja_JP.UTF-8": "Fri, Dec 25, 2026",
            "C": "Fri 25 Dec 2026",
        }
        for loc in LOCALES:
            self.assertEqual(self.cards(loc), (want[loc], "13:04:09"), loc)

    def test_every_date_style_override(self):
        want = {
            "auto": "Friday, December 25th, 2026",
            "long": "Friday, December 25th, 2026",
            "day_first": "Fri 25 Dec 2026",
            "month_first": "Fri, Dec 25, 2026",
            "iso": "Fri 2026-12-25",
        }
        for style, text in want.items():
            self.write({"date_style": style})
            for loc in ("en_US.UTF-8", "en_GB.UTF-8"):
                self.assertEqual(self.cards(loc)[0], text, (style, loc))

    def test_hour_and_seconds_overrides(self):
        morning = datetime.datetime(2026, 12, 25, 7, 4, 9)
        self.write({"hour": "12"})
        self.assertEqual(self.cards(now=morning)[1], "7:04:09 AM")
        self.assertEqual(self.cards()[1], "1:04:09 PM")
        self.write({"hour": "24"})
        self.assertEqual(self.cards("en_US.UTF-8", morning)[1], "07:04:09")
        self.write({"hour": "12", "seconds": "off"})
        self.assertEqual(self.cards()[1], "1:04 PM")
        self.write({"seconds": "off"})
        self.assertEqual(self.cards()[1], "13:04")
        self.write({"seconds": "on"})
        self.assertEqual(self.cards()[1], "13:04:09")

    def test_custom_formats_replace_one_card_each(self):
        self.write({"custom_date": "%Y/%m/%d", "hour": "12"})
        self.assertEqual(self.cards(), ("2026/12/25", "1:04:09 PM"))
        self.write({"custom_time": "%H.%M"})
        self.assertEqual(self.cards(), (TODAY[0], "13.04"))
        self.write({"custom_date": "$(touch /tmp/x) %d", "custom_time": "ID %H"})
        self.assertEqual(self.cards(), ("$(touch /tmp/x) 25", "ID 13"))

    def test_invalid_stored_values_fall_back_to_auto(self):
        self.write({"hour": "13", "seconds": "maybe", "date_style": "weird",
                    "custom_date": "hh:mm", "custom_time": "%n%H"})
        self.assertEqual(cf.load_settings(), cf.DEFAULTS)
        self.assertEqual(self.cards("en_US.UTF-8"), TODAY)
        self.write("{not json")
        self.assertEqual(cf.load_settings(), cf.DEFAULTS)
        os.unlink(self.config)
        os.symlink("/etc/hostname", self.config)
        self.assertEqual(cf.load_settings(), cf.DEFAULTS)


class ValidationTests(Base):
    def test_accepts_strftime(self):
        for text in ("%a %d %b", "%H:%M", "%I:%M %p", "%Y-%m-%d", "%-d %B", "%A, %B %e",
                     "%%", "", "Time"):
            self.assertEqual(cf.validate_custom(text), text)

    def test_rejects_bad_strings(self):
        bad = ["%", "100%", "%Q", "%n", "%t", "%Ez", "a\nb", "a\tb", "x\x07", "x" * 65,
               "%H\r"]
        for text in bad:
            with self.assertRaises(cf.FormatError, msg=repr(text)):
                cf.validate_custom(text)
        self.assertEqual(cf.validate_custom("x" * 64), "x" * 64)

    def test_accepts_words_containing_qt_tokens(self):
        for text in ("%d Japan", "Summer %Y", "happy %A", "Classic %H"):
            self.assertEqual(cf.validate_custom(text), text)
        res = self.cli("format", "set", "custom_date", "%d Japan")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.cards()[0], "25 Japan")

    def test_rejects_whole_qt_tokens(self):
        for text in ("hh:mm", "AP", "yyyy", "dd.MM", "HH:mm:ss", "yyyy-MM-dd", "%H (AP)"):
            with self.assertRaises(cf.FormatError, msg=text):
                cf.validate_custom(text)

    def test_rejects_qt_tokens(self):
        for text in ("hh:mm", "HH:mm", "h:mm AP", "h:mm ap", "yyyy-MM-dd", "dddd d MMMM",
                     "mm:ss", "%H hh"):
            with self.assertRaises(cf.FormatError, msg=text):
                cf.validate_custom(text)

    def test_injection_attempts_are_literal_or_rejected(self):
        marker = os.path.join(self.tmp, "pwned")
        for text in ("$(touch " + marker + ")", "touch " + marker + " ;",
                     "%H; touch " + marker, "<b>%H</b>", "&amp; %M"):
            try:
                cf.validate_custom(text)
            except cf.FormatError:
                continue
            self.write({"custom_time": text})
            out = self.cards()[1]
            self.assertTrue(out, text)
        self.write({"custom_time": "<b>%H</b>"})
        self.assertEqual(self.cards()[1], "<b>13</b>")
        self.assertFalse(os.path.exists(marker))
        with open(os.path.join(HYPR, "clock_format.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)

    def test_parse_value_choices(self):
        self.assertEqual(cf.parse_value("hour", "12"), "12")
        self.assertEqual(cf.parse_value("seconds", "false"), "off")
        self.assertEqual(cf.parse_value("date_style", "ISO"), "iso")
        for key, value in (("hour", "13"), ("date_style", "us"), ("colour", "red")):
            with self.assertRaises(ValueError):
                cf.parse_value(key, value)


class CliTests(Base):
    def start_fake_bar(self):
        rundir = os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch-bar")
        os.makedirs(rundir, exist_ok=True)
        got = os.path.join(self.tmp, "usr2")
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import signal,sys,time\n"
             "signal.signal(signal.SIGUSR2, lambda *a: open(sys.argv[1], 'w').write('usr2'))\n"
             "open(sys.argv[2], 'w').write('ready')\n"
             "time.sleep(30)\n", got, got + ".ready"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        deadline = time.monotonic() + 5
        while not os.path.exists(got + ".ready") and time.monotonic() < deadline:
            time.sleep(0.02)
        with open(os.path.join(rundir, "pid"), "w", encoding="utf-8") as fh:
            fh.write(str(proc.pid))
        return got

    def wait_for(self, path):
        deadline = time.monotonic() + 5
        while not os.path.exists(path) and time.monotonic() < deadline:
            time.sleep(0.02)
        return os.path.exists(path)

    def test_get_defaults(self):
        res = self.cli("format", "get")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "hour: auto", "seconds: auto", "date_style: auto", "custom_date: ", "custom_time: "])
        res = self.cli("format", "get", "--json")
        self.assertEqual(json.loads(res.stdout), cf.DEFAULTS)
        self.assertFalse(os.path.exists(self.config), "get does not write")

    def test_set_saves_and_signals_the_bar(self):
        got = self.start_fake_bar()
        res = self.cli("format", "set", "hour", "12")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("(reloaded)", res.stdout)
        self.assertTrue(self.wait_for(got), "the running bar was not sent SIGUSR2")
        with open(self.config, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["hour"], "12")
        self.assertFalse(os.path.islink(self.config))
        self.assertEqual(self.cli("format", "set", "date_style", "locale").returncode, 0)
        self.assertEqual(self.cli("format", "set", "custom_date", "%Y-%m-%d").returncode, 0)
        data = json.loads(self.cli("format", "get", "--json").stdout)
        self.assertEqual((data["hour"], data["date_style"], data["custom_date"]),
                         ("12", "locale", "%Y-%m-%d"))

    def test_set_rejects_invalid_values_without_saving(self):
        for key, value in (("hour", "13"), ("custom_time", "hh:mm"), ("custom_date", "%n"),
                           ("custom_date", "x" * 65), ("nope", "1")):
            res = self.cli("format", "set", key, value)
            self.assertEqual(res.returncode, 2, (key, value, res.stdout, res.stderr))
        self.assertFalse(os.path.exists(self.config))

    def test_reset_removes_the_file_and_signals(self):
        self.cli("format", "set", "seconds", "off")
        self.assertTrue(os.path.exists(self.config))
        got = self.start_fake_bar()
        res = self.cli("format", "reset")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(self.config))
        self.assertTrue(self.wait_for(got))
        self.assertEqual(json.loads(self.cli("format", "get", "--json").stdout), cf.DEFAULTS)

    def test_demiarch_dispatches_to_the_tool(self):
        res = subprocess.run(["bash", os.path.join(REPO, "bin", "demiarch"), "clock", "format",
                              "get", "--json"], env=self.env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), cf.DEFAULTS)


class CalendarTests(Base):
    def dump(self, locale):
        env = dict(self.env, LC_ALL=locale)
        out = subprocess.run([sys.executable, CALENDAR, "--dump", "--now", "2026-12-24T15:04:00"],
                             env=env, capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    def test_defaults_keep_the_locale(self):
        us = self.dump("en_US.UTF-8")
        self.assertEqual((us["date"], us["time"]), ("Thu, Dec 24, 2026", "3:04 PM"))
        gb = self.dump("en_GB.UTF-8")
        self.assertEqual((gb["date"], gb["time"]), ("Thu 24 Dec 2026", "15:04"))

    def test_shares_hour_and_date_order(self):
        self.write({"hour": "24", "date_style": "day_first"})
        us = self.dump("en_US.UTF-8")
        self.assertEqual((us["date"], us["time"]), ("Thu 24 Dec 2026", "15:04"))
        self.write({"hour": "12", "date_style": "month_first"})
        gb = self.dump("en_GB.UTF-8")
        self.assertEqual((gb["date"], gb["time"]), ("Thu, Dec 24, 2026", "3:04 pm"))
        self.write({"date_style": "iso"})
        self.assertEqual(self.dump("en_GB.UTF-8")["date"], "Thu 2026-12-24")

    def test_ignores_custom_strings_and_seconds_and_keeps_first_weekday(self):
        before_gb = self.dump("en_GB.UTF-8")
        before_us = self.dump("en_US.UTF-8")
        self.write({"custom_date": "%Y", "custom_time": "%S", "seconds": "on"})
        after = self.dump("en_GB.UTF-8")
        self.assertEqual((after["date"], after["time"]), (before_gb["date"], before_gb["time"]))
        self.write({"hour": "12", "date_style": "iso"})
        self.assertEqual(self.dump("en_GB.UTF-8")["first_weekday"], before_gb["first_weekday"])
        self.assertEqual(self.dump("en_US.UTF-8")["first_weekday"], before_us["first_weekday"])


class BarCacheTests(Base):
    def setUp(self):
        super().setUp()
        if HYPR not in sys.path:
            sys.path.insert(0, HYPR)
        sys.modules["clock_format"] = cf
        self.bar = load("demiarch_bar_cache_663", os.path.join(HYPR, "demiarch-bar.py"))

    def extract_handlers(self):
        import ast
        import types
        from pathlib import Path
        from unittest import mock

        bar = self.bar
        src = Path(HYPR, "demiarch-bar.py").read_text(encoding="utf-8")
        ns = dict(vars(bar))
        ns["GLib"] = types.SimpleNamespace(SOURCE_CONTINUE=True)
        nodes = [n for n in ast.walk(ast.parse(src))
                 if isinstance(n, ast.FunctionDef)
                 and n.name in ("_on_reload_signal", "_refresh_clock")]
        self.assertEqual(len(nodes), 2)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "demiarch-bar.py", "exec"), ns)
        ns["load_config"] = lambda resolve_hyprland=False: {"bar_height": 44}
        ns["apply_reduced_effects"] = lambda cfg: cfg
        ns["load_palette"] = lambda: {}
        ns["load_workspace_count"] = lambda: 1
        ns["record_last_action"] = lambda *a, **k: None
        ns["compute_bar_visibility"] = lambda hidden, cfg: (True, True)

        class Label:
            text = ""

            def get_label(self):
                return self.text

            def set_label(self, text):
                self.text = text

        date, clock = Label(), Label()
        top = types.SimpleNamespace(_widgets={"date": date, "time": clock},
                                    get_visible=lambda: False)
        app = mock.MagicMock()
        app.windows_by_monitor = types.SimpleNamespace(pairs=lambda: [(top, None)])
        app.hidden = False
        app._refresh_clock = types.MethodType(ns["_refresh_clock"], app)
        app._on_reload_signal = types.MethodType(ns["_on_reload_signal"], app)
        bar_register = src.index("unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, self._on_reload_signal)")
        self.assertGreater(bar_register, 0)
        return app, date, clock

    def test_bar_reads_no_files_per_tick_and_reloads_on_sigusr2(self):
        import builtins
        import io
        from contextlib import ExitStack
        from unittest import mock

        os.environ["DEMIARCH_CLOCK_NOW"] = "2026-12-25T13:04:09"
        os.environ["LC_ALL"] = "en_US.UTF-8"
        self.write({"date_style": "locale", "hour": "12"})
        app, date, clock = self.extract_handlers()

        with mock.patch.object(cf, "load_settings", wraps=cf.load_settings) as loads, \
             mock.patch.object(cf, "locale_formats", wraps=cf.locale_formats) as locales:
            self.bar.reload_clock_cache()
            self.assertEqual(loads.call_count, 1)
            self.assertEqual(locales.call_count, 1)
            app._refresh_clock()
            self.assertEqual((date.text, clock.text), ("Fri, Dec 25, 2026", "1:04:09 PM"))

            self.write({"date_style": "iso", "seconds": "off"})
            with ExitStack() as stack:
                opened = [stack.enter_context(mock.patch.object(mod, "open", wraps=mod.open))
                          for mod in (builtins, io, os)]
                procs = stack.enter_context(mock.patch.object(subprocess, "run",
                                                              wraps=subprocess.run))
                for second in range(5):
                    os.environ["DEMIARCH_CLOCK_NOW"] = f"2026-12-25T13:04:{10 + second:02d}"
                    app._refresh_clock()
                    self.bar.format_date_card()
                    self.bar.format_time_card()
                for patch in opened:
                    self.assertEqual(patch.call_count, 0, patch.call_args_list)
                self.assertEqual(procs.call_count, 0)
            self.assertEqual(loads.call_count, 1)
            self.assertEqual(locales.call_count, 1)
            self.assertEqual(clock.text, "1:04:14 PM")

            app._on_reload_signal()
            self.assertEqual(loads.call_count, 2)
            self.assertEqual((date.text, clock.text), ("Fri 2026-12-25", "13:04"))

            self.write({"date_style": "locale"})
            os.environ["LC_ALL"] = "en_GB.UTF-8"
            app._on_reload_signal()
            self.assertEqual(loads.call_count, 3)
            self.assertEqual(locales.call_count, 2)
            self.assertEqual((date.text, clock.text), ("Fri 25 Dec 2026", "13:04:14"))
            self.write({"date_style": "locale", "hour": "12"})
            os.environ["LC_ALL"] = "en_US.UTF-8"
            app._on_reload_signal()
            self.assertEqual(locales.call_count, 3)
            self.assertEqual(date.text, "Fri, Dec 25, 2026")

            cf.reset_settings()
            app._on_reload_signal()
            self.assertEqual((date.text, clock.text), ("Friday, December 25th, 2026", "13:04:14"))

    def test_default_bar_output_is_unchanged(self):
        for day in (1, 11, 22, 25):
            dt = datetime.datetime(2026, 2, day, 7, 4, 9)
            self.bar.reload_clock_cache()
            want = (f"{cf.WEEKDAYS_EN[dt.weekday()]}, February {cf.ordinal_day(day)}, 2026",
                    "07:04:09")
            self.assertEqual(self.bar.format_clock_cards(dt), want)

    def test_preview_uses_pending_values_without_reading_the_file(self):
        import types
        from unittest import mock

        ui = load("datetime_settings_663", os.path.join(HYPR, "datetime-settings.py"))
        entry = lambda text: types.SimpleNamespace(get_text=lambda: text)
        labels = [mock.Mock(), mock.Mock()]
        page = types.SimpleNamespace(
            state=dict(cf.DEFAULTS, hour="12"),
            custom={"custom_date": entry("Summer %Y"), "custom_time": entry("%Q")},
            _locale=("month", True),
            preview_date=labels[0], preview_time=labels[1],
        )
        os.environ["DEMIARCH_CLOCK_NOW"] = "2026-12-25T13:04:09"
        with mock.patch.object(ui.cf, "load_settings", side_effect=AssertionError("read")):
            ui.DateTimeSettings.update_preview(page)
        labels[0].set_label.assert_called_once_with("Summer 2026")
        labels[1].set_label.assert_called_once_with("1:04:09 PM")


class PageTests(Base):
    def test_pages_list_date_and_time_after_bar(self):
        out = subprocess.run([sys.executable, WINDOW, "--pages"], env=self.env,
                             capture_output=True, text=True, check=True).stdout
        rows = [line.split("\t") for line in out.splitlines()]
        ids = [r[1] for r in rows]
        self.assertEqual(ids[ids.index("bar") + 1], "datetime")
        row = rows[ids.index("datetime")]
        self.assertEqual(row[0], "Appearance")
        self.assertEqual(row[2], "Date & Time")

    def test_profiles_link_the_new_files(self):
        for profile in ("floating", "tiling"):
            with open(os.path.join(REPO, "desktops", profile, "profile.conf"),
                      encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("shared/hypr/clock_format.py:hypr/clock_format.py", text)
            self.assertIn("shared/hypr/datetime-settings.py:hypr/datetime-settings.py", text)

    def test_page_preview_under_xvfb(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run is not installed")
        self.write({"hour": "12", "date_style": "iso"})
        env = dict(self.env, DEMIARCH_CLOCK_NOW="2026-12-25T13:04:09")
        script = r'''
import importlib.machinery, importlib.util, sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
sys.path.insert(0, sys.argv[1])
import demiarch_gtk as dg
def load(name, fn):
    l = importlib.machinery.SourceFileLoader(name, sys.argv[1] + "/" + fn)
    s = importlib.util.spec_from_loader(name, l)
    m = importlib.util.module_from_spec(s)
    sys.modules[name] = m
    l.exec_module(m)
    return m
dg.init()
sw = load("sw", "settings-window.py")
shell = sw.SettingsShell(dg, Gtk, GLib, "datetime")
host, ctl = shell.pages["datetime"]
assert ctl.preview_date.get_label() == "Fri 2026-12-25", ctl.preview_date.get_label()
assert ctl.preview_time.get_label() == "1:04:09 PM", ctl.preview_time.get_label()
assert not ctl.advanced.get_expanded()
assert ctl.hour.get_active_id() == "12"
shell.win.destroy()
print("page ok")
'''
        res = subprocess.run(["xvfb-run", "-a", sys.executable, "-c", script, HYPR], env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("page ok", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
