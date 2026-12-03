"""Tests for the lf coffee login agent. No real launchctl."""

from __future__ import annotations

import os
import plistlib
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

try:
    import typer
    from typer.testing import CliRunner
    from tools import coffee, coffee_awake, coffee_launchd as launchd
except ModuleNotFoundError as exc:  # pragma: no cover - env-dependent
    typer = None  # type: ignore[assignment]
    CliRunner = None  # type: ignore[assignment]
    coffee = None  # type: ignore[assignment]
    coffee_awake = None  # type: ignore[assignment]
    launchd = None  # type: ignore[assignment]
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


def _snapshot(home: Path, **overrides: object) -> "launchd.AgentSnapshot":
    payload = {
        "home": home,
        "uid": 501,
        "plist_path": launchd.agent_plist_path(home),
        "service_log_path": launchd.service_log_path(home),
        "installed": True,
        "enabled": True,
        "loaded": False,
        "running": False,
        "main_pid": None,
        "started_at": None,
        "tail_path": None,
    }
    payload.update(overrides)
    return launchd.AgentSnapshot(**payload)


def _ready_patches():
    return (
        patch.object(coffee.sys, "platform", "darwin"),
        patch.object(coffee.awake, "amphetamine_installed", return_value=True),
        patch.object(coffee.awake, "amphetamine_bundle_usable", return_value=True),
        patch.object(coffee.awake, "read_closed_display_sleep_allowed", return_value=False),
    )


def _missing_patches():
    return (
        patch.object(coffee.sys, "platform", "darwin"),
        patch.object(coffee.awake, "amphetamine_installed", return_value=False),
        patch.object(coffee.awake, "amphetamine_bundle_usable", return_value=False),
        patch.object(coffee.awake, "read_closed_display_sleep_allowed", return_value=None),
    )


def _stacked(*managers):
    """One context manager. A star inside ``with ()`` is a tuple on this Python."""
    stack = ExitStack()
    try:
        for manager in managers:
            stack.enter_context(manager)
    except Exception:
        stack.close()
        raise
    return stack


@unittest.skipIf(launchd is None or coffee is None, f"Missing dependency: {_IMPORT_ERROR}")
class CoffeeLaunchdTests(unittest.TestCase):
    def test_plist_is_a_foreground_agent_that_restarts_only_on_failure(self) -> None:
        home = Path("/Users/lf")
        lf_path = Path("/Users/lf/.local/bin/lf")
        payload = launchd.build_agent_plist(lf_path, home)
        self.assertEqual(payload["ProgramArguments"], [str(lf_path), "coffee"])
        self.assertNotIn("--background", payload["ProgramArguments"])
        self.assertNotIn("-b", payload["ProgramArguments"])
        self.assertFalse(payload["KeepAlive"]["SuccessfulExit"])
        self.assertEqual(payload["ThrottleInterval"], 10)
        self.assertEqual(payload["LimitLoadToSessionType"], "Aqua")
        self.assertTrue(payload["RunAtLoad"])
        self.assertEqual(payload["WorkingDirectory"], str(home))
        self.assertEqual(payload["EnvironmentVariables"]["LF_COFFEE_LAUNCHD"], "1")
        self.assertEqual(payload["EnvironmentVariables"]["PYTHONUNBUFFERED"], "1")
        self.assertIn(str(lf_path.parent), payload["EnvironmentVariables"]["PATH"])
        self.assertEqual(payload["StandardOutPath"], payload["StandardErrorPath"])
        self.assertEqual(payload["StandardOutPath"], str(launchd.service_log_path(home)))

    def test_resolve_lf_prefers_the_running_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "lf"
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(0o755)
            resolved = launchd.resolve_lf(str(path), which=lambda _name: "/other/lf")
        self.assertEqual(resolved, path.absolute())

    def test_resolve_lf_uses_which_when_argv_is_not_lf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "lf"
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(0o755)
            resolved = launchd.resolve_lf("cli.py", which=lambda _name: str(path))
        self.assertEqual(resolved, path.absolute())

    def test_enable_arms_the_next_login_and_does_not_start(self) -> None:
        home = Path("/Users/lf")
        plan = launchd.plan_enable(
            _snapshot(home, loaded=True),
            lf_path=Path("/Users/lf/.local/bin/lf"),
            amphetamine_ready=True,
        )
        self.assertEqual(plan.exit_code, 0)
        self.assertEqual(plan.calls, (("launchctl", "enable", "gui/501/com.lf.coffee"),))
        self.assertFalse(plan.stop_first)
        self.assertIsNotNone(plan.plist)
        assert plan.plist is not None
        self.assertNotIn("kickstart", plan.calls[0])
        self.assertNotIn("--background", plan.plist["ProgramArguments"])
        self.assertIn("restart", " ".join(plan.messages))

    def test_disable_does_not_boot_out_or_signal(self) -> None:
        plan = launchd.plan_disable(_snapshot(Path("/Users/lf"), running=True, main_pid=9))
        joined = " ".join(" ".join(call) for call in plan.calls)
        self.assertEqual(plan.exit_code, 0)
        self.assertEqual(plan.calls, (("launchctl", "disable", "gui/501/com.lf.coffee"),))
        self.assertNotIn("bootout", joined)
        self.assertNotIn("kill", joined)
        self.assertFalse(plan.stop_first)
        self.assertIn("keeps running", " ".join(plan.messages))

    def test_disable_of_a_missing_agent_is_a_clean_no(self) -> None:
        plan = launchd.plan_disable(_snapshot(Path("/Users/lf"), installed=False))
        self.assertEqual(plan.exit_code, 0)
        self.assertEqual(plan.calls, ())
        self.assertIn("not installed", plan.messages[0])

    def test_start_refuses_before_launchctl_when_amphetamine_is_not_ready(self) -> None:
        plan = launchd.plan_start(
            _snapshot(Path("/Users/lf"), running=True, main_pid=4),
            amphetamine_ready=False,
        )
        self.assertEqual(plan.exit_code, 1)
        self.assertEqual(plan.calls, ())
        self.assertFalse(plan.stop_first)
        self.assertIn("lf coffee setup", plan.messages[0])

    def test_start_without_a_plist_or_while_disabled_says_to_enable(self) -> None:
        missing = launchd.plan_start(
            _snapshot(Path("/Users/lf"), installed=False),
            amphetamine_ready=True,
        )
        disabled = launchd.plan_start(
            _snapshot(Path("/Users/lf"), enabled=False),
            amphetamine_ready=True,
        )
        self.assertEqual(missing.exit_code, 1)
        self.assertEqual(disabled.exit_code, 1)
        self.assertIn("lf coffee enable", missing.messages[0])
        self.assertIn("lf coffee enable", disabled.messages[0])
        self.assertEqual(missing.calls, ())
        self.assertEqual(disabled.calls, ())

    def test_start_does_not_kickstart_when_the_lock_is_held(self) -> None:
        plan = launchd.plan_start(
            _snapshot(Path("/Users/lf"), loaded=True, running=True, main_pid=4),
            amphetamine_ready=True,
        )
        self.assertEqual(plan.exit_code, 0)
        self.assertEqual(plan.calls, ())
        self.assertIn("already running", plan.messages[0])

    def test_start_bootstraps_only_when_the_job_is_not_loaded(self) -> None:
        home = Path("/Users/lf")
        plan = launchd.plan_start(_snapshot(home, loaded=False), amphetamine_ready=True)
        self.assertEqual(
            plan.calls,
            (("launchctl", "bootstrap", "gui/501", str(launchd.agent_plist_path(home))),),
        )
        loaded = launchd.plan_start(_snapshot(home, loaded=True), amphetamine_ready=True)
        self.assertEqual(loaded.calls[0][:3], ("launchctl", "kickstart", "-p"))

    def test_restart_does_not_stop_when_the_check_fails(self) -> None:
        plan = launchd.plan_restart(
            _snapshot(Path("/Users/lf"), running=True, main_pid=4, loaded=True),
            amphetamine_ready=False,
        )
        self.assertEqual(plan.exit_code, 1)
        self.assertFalse(plan.stop_first)
        self.assertEqual(plan.calls, ())

    def test_restart_stops_before_start_when_the_check_passes(self) -> None:
        plan = launchd.plan_restart(
            _snapshot(Path("/Users/lf"), running=True, main_pid=4, loaded=True),
            amphetamine_ready=True,
        )
        self.assertEqual(plan.exit_code, 0)
        self.assertTrue(plan.stop_first)
        self.assertEqual(plan.calls[0][:2], ("launchctl", "kickstart"))
        self.assertNotIn("kill", " ".join(plan.calls[0]))

    def test_status_text_for_enabled_running_disabled_and_not_found(self) -> None:
        home = Path("/Users/lf")
        now = datetime(2026, 12, 3, 13, 12, 0)
        started = datetime(2026, 12, 3, 9, 0, 0)
        enabled = launchd.format_status_header(
            _snapshot(
                home,
                enabled=True,
                loaded=True,
                running=True,
                main_pid=1234,
                started_at=started,
                tail_path=launchd.service_log_path(home),
            ),
            now=now,
        )
        self.assertIn("● com.lf.coffee - keep this Mac awake", enabled)
        self.assertIn(f"Loaded: loaded ({launchd.agent_plist_path(home)}; enabled)", enabled)
        self.assertIn("Active: active (running) since 2026-12-03 09:00:00; 4h 12min ago", enabled)
        self.assertIn("Main PID: 1234", enabled)
        disabled = launchd.format_status_header(
            _snapshot(home, enabled=False, running=False),
            now=now,
        )
        self.assertIn(f"Loaded: loaded ({launchd.agent_plist_path(home)}; disabled)", disabled)
        self.assertIn("Active: inactive (dead)", disabled)
        self.assertNotIn("Main PID", disabled)
        missing = launchd.format_status_header(
            _snapshot(home, installed=False, enabled=None, running=False),
            now=now,
        )
        self.assertIn("Loaded: not-found", missing)
        self.assertIn("Active: inactive (dead)", missing)
        hand = launchd.format_status_header(
            _snapshot(
                home,
                installed=False,
                enabled=None,
                running=True,
                main_pid=5,
                started_at=started,
            ),
            now=now,
        )
        self.assertIn("Loaded: not-found", hand)
        self.assertIn("Active: active (running) since 2026-12-03 09:00:00; 4h 12min ago", hand)

    def test_tail_is_the_newer_log_and_keeps_an_error_line(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            service = root / "lf-coffee.log"
            background = root / "coffee.log"
            service.write_text("service old\n", encoding="utf-8")
            lines = [f"row {index:02d}" for index in range(11)]
            lines.append("[error] hold was not taken: Amphetamine is not ready")
            background.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.utime(service, (1_000, 1_000))
            os.utime(background, (2_000, 2_000))
            chosen = launchd.choose_log(service, background)
            self.assertEqual(chosen, background)
            tail = launchd.log_tail(chosen)
            self.assertEqual(len(tail), 10)
            self.assertEqual(tail[-1], "[error] hold was not taken: Amphetamine is not ready")
            self.assertNotIn("row 00", tail)
            self.assertNotIn("row 01", tail)
            os.utime(service, (3_000, 3_000))
            self.assertEqual(launchd.choose_log(service, background), service)

    def test_print_disabled_and_a_missing_job(self) -> None:
        disabled = 'disabled services = {\n\t"com.lf.coffee" => disabled\n}\n'

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            if argv[1] == "print-disabled":
                return coffee_awake.CommandResult(0, disabled, "")
            if argv[1] == "print":
                raise coffee_awake.CommandError(list(argv), 113, "Could not find service")
            raise AssertionError(argv)

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            plist = launchd.agent_plist_path(home)
            plist.parent.mkdir(parents=True)
            plist.write_text("not a real plist\n", encoding="utf-8")
            snapshot = launchd.load_snapshot(home=home, uid=501, coffee_pid=None, run=run)
        self.assertTrue(snapshot.installed)
        self.assertIs(snapshot.enabled, False)
        self.assertFalse(snapshot.loaded)
        self.assertFalse(snapshot.running)

    def test_plain_coffee_does_not_call_launchctl_or_write_a_plist(self) -> None:
        calls: list[list[str]] = []

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            calls.append(list(argv))
            raise AssertionError(argv)

        def serve(_config):
            raise typer.Exit(0)

        def write(*_args, **_kwargs):
            raise AssertionError("plist write")

        with (
            patch.object(coffee, "serve", serve),
            patch.object(coffee.awake, "default_run", run),
            patch.object(coffee.launchd, "write_plist", write),
        ):
            result = CliRunner().invoke(coffee.app, [])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(calls, [])

    def test_launchd_without_amphetamine_exits_clean_and_does_not_call_sudo(self) -> None:
        calls: list[list[str]] = []

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            calls.append(list(argv))
            return coffee_awake.CommandResult(0, "", "")

        with tempfile.TemporaryDirectory() as temp:
            with _stacked(
                patch.object(coffee, "coffee_state_dir", return_value=Path(temp)),
                patch.object(coffee.awake, "default_run", run),
                *_missing_patches(),
            ):
                result = CliRunner().invoke(
                    coffee.app,
                    [],
                    env={"LF_COFFEE_LAUNCHD": "1"},
                )
        text = (result.output or "") + (result.stderr or "")
        self.assertEqual(result.exit_code, 0, text)
        self.assertIn("lf coffee setup", text)
        self.assertEqual(calls, [])
        self.assertNotIn("sudo", text)

    def test_launchd_with_amphetamine_does_not_call_sudo(self) -> None:
        calls: list[list[str]] = []

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            calls.append(list(argv))
            return coffee_awake.CommandResult(0, "", "")

        def stop_at_lock(_state_dir):
            raise typer.Exit(7)

        with tempfile.TemporaryDirectory() as temp:
            with _stacked(
                patch.object(coffee, "coffee_state_dir", return_value=Path(temp)),
                patch.object(coffee.awake, "default_run", run),
                patch.object(coffee, "_ensure_single_instance", stop_at_lock),
                *_ready_patches(),
            ):
                result = CliRunner().invoke(
                    coffee.app,
                    [],
                    env={"LF_COFFEE_LAUNCHD": "1"},
                )
        text = (result.output or "") + (result.stderr or "")
        self.assertEqual(result.exit_code, 7, text)
        self.assertEqual(calls, [])
        self.assertNotIn("sudo", text)

    def test_enable_writes_the_plist_and_does_not_kickstart(self) -> None:
        calls: list[list[str]] = []

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            calls.append(list(argv))
            return coffee_awake.CommandResult(0, "", "")

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            lf_path = home / "bin" / "lf"
            lf_path.parent.mkdir()
            lf_path.write_text("#!/bin/sh\n", encoding="utf-8")
            lf_path.chmod(0o755)
            snapshot = _snapshot(home, installed=False, loaded=False)
            with _stacked(
                patch.object(coffee, "_agent_snapshot", return_value=snapshot),
                patch.object(coffee.launchd, "resolve_lf", return_value=lf_path),
                patch.object(coffee.awake, "default_run", run),
                *_missing_patches(),
            ):
                result = CliRunner().invoke(coffee.app, ["enable"])
            plist_path = launchd.agent_plist_path(home)
            payload = plistlib.loads(plist_path.read_bytes())
        text = (result.output or "") + (result.stderr or "")
        self.assertEqual(result.exit_code, 0, text)
        self.assertEqual(payload["ProgramArguments"], [str(lf_path.absolute()), "coffee"])
        self.assertFalse(payload["KeepAlive"]["SuccessfulExit"])
        self.assertEqual(payload["EnvironmentVariables"]["LF_COFFEE_LAUNCHD"], "1")
        self.assertEqual(calls, [["launchctl", "enable", "gui/501/com.lf.coffee"]])
        self.assertIn("lf coffee setup", text)

    def test_root_does_not_write_an_agent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            with (
                patch.object(coffee.sys, "platform", "darwin"),
                patch.object(coffee.os, "geteuid", return_value=0),
                patch.object(coffee.awake, "real_home", return_value=home),
            ):
                result = CliRunner().invoke(coffee.app, ["enable"])
            self.assertFalse(launchd.agent_plist_path(home).exists())
        text = (result.output or "") + (result.stderr or "")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("your user", text)

    def test_restart_command_stops_before_kickstart(self) -> None:
        events: list[object] = []

        def stop(*_args, **_kwargs):
            events.append("stop")

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            events.append(tuple(argv))
            return coffee_awake.CommandResult(0, "100\n", "")

        snapshot = _snapshot(Path("/Users/lf"), loaded=True, running=True, main_pid=4)
        with _stacked(
            patch.object(coffee, "_agent_snapshot", return_value=snapshot),
            patch.object(coffee, "_stop", stop),
            patch.object(coffee, "_coffee_pid", return_value=None),
            patch.object(coffee.awake, "default_run", run),
            *_ready_patches(),
        ):
            result = CliRunner().invoke(coffee.app, ["restart"])
        text = (result.output or "") + (result.stderr or "")
        self.assertEqual(result.exit_code, 0, text)
        self.assertEqual(events[0], "stop")
        self.assertEqual(events[1][:2], ("launchctl", "kickstart"))

    def test_restart_command_leaves_the_session_when_amphetamine_is_not_ready(self) -> None:
        events: list[object] = []

        def stop(*_args, **_kwargs):
            events.append("stop")

        def run(argv, interactive=False, timeout=30):
            del interactive, timeout
            events.append(tuple(argv))
            return coffee_awake.CommandResult(0, "", "")

        snapshot = _snapshot(Path("/Users/lf"), loaded=True, running=True, main_pid=4)
        with _stacked(
            patch.object(coffee, "_agent_snapshot", return_value=snapshot),
            patch.object(coffee, "_stop", stop),
            patch.object(coffee.awake, "default_run", run),
            *_missing_patches(),
        ):
            result = CliRunner().invoke(coffee.app, ["restart"])
        text = (result.output or "") + (result.stderr or "")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(events, [])
        self.assertIn("lf coffee setup", text)

    def test_status_prints_the_header_and_the_log_tail(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            log_path = home / "lf-coffee.log"
            lines = [f"line {index}" for index in range(11)]
            lines.append("[error] hold was not taken: Amphetamine is not ready")
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            snapshot = _snapshot(
                home,
                enabled=True,
                loaded=True,
                running=True,
                main_pid=1234,
                started_at=datetime(2026, 12, 3, 9, 0, 0),
                tail_path=log_path,
            )
            with _stacked(
                patch.object(coffee, "_agent_snapshot", return_value=snapshot),
                patch.object(coffee, "coffee_state_dir", return_value=home / "missing-state"),
                *_ready_patches(),
            ):
                result = CliRunner().invoke(coffee.app, ["status"])
        text = (result.output or "") + (result.stderr or "")
        self.assertEqual(result.exit_code, 0, text)
        self.assertIn("Loaded: loaded", text)
        self.assertIn("enabled", text)
        self.assertIn("active (running)", text)
        self.assertIn("Main PID: 1234", text)
        self.assertIn("[error] hold was not taken: Amphetamine is not ready", text)
        self.assertNotIn("line 0", text)
        self.assertIn("running: no", text)
