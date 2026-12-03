"""Hold a Mac awake for the whole ``lf coffee`` session.

``lf coffee`` keeps the machine awake until the process exits, whether or
not a local Cursor agent is busy. The status line still names local agents.
Cloud agents are left off that line. The screen may sleep. The hold ends
on exit, and on battery when ``--ac-only`` is set.

Amphetamine is preferred when it is installed and Session Defaults already
disallow system sleep with the display closed. coffee cannot change that
checkbox. If Amphetamine is missing, not usable, or not configured for a
closed lid, coffee says so in two short lines and uses ``pmset disablesleep``
instead. ``--pmset`` selects that path up front. The password is asked once
per run; a root helper keeps the privilege across sleep. The previous
``disablesleep`` value is restored on exit, on SIGINT/SIGTERM, and if this
process dies. ``sudo lf coffee`` does not ask a second time, and still reads
the invoking user's Cursor files.

The foreground process keeps one live status line while you can see the
terminal. It prints a real line when the session starts, when the lid
closes, and when that closed-lid decision changes. Dark wakes stay in a
running total until you open the lid or wake the Mac from the keyboard,
trackpad, or power button; then one line covers the whole stretch.
``--verbose`` prints every cycle, agent, and hold change. Releasing the
hold is not system sleep. Agent idle time does not release it.

``lf coffee enable`` installs an optional login agent. Plain ``lf coffee``
does not write that agent or call launchctl. The agent never asks for a
password; it holds sleep only when Amphetamine is already ready.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import typer

try:
    from ._cli_common import new_typer_app
    from ._cli_output import fatal, info
except ImportError:  # pragma: no cover - direct script execution fallback
    from tools._cli_common import new_typer_app
    from tools._cli_output import fatal, info

try:
    from . import coffee_activity as activity
    from . import coffee_awake as awake
    from . import coffee_launchd as launchd
except ImportError:  # pragma: no cover - direct script execution fallback
    from tools import coffee_activity as activity
    from tools import coffee_awake as awake
    from tools import coffee_launchd as launchd


app = new_typer_app()

_LOCK_FD: int | None = None
# After a failed acquire, wait this long before prompting again.
_ACQUIRE_RETRY_SECONDS = 300
# With --ac-only, this many failed polls in a row release the hold so a stuck
# power read cannot pin a laptop that might be on battery. The default
# (battery allowed) keeps the hold for the whole session.
_OBSERVATION_FAILURES_BEFORE_RELEASE = 3


@dataclass(frozen=True)
class CoffeeConfig:
    idle_seconds: int
    poll_seconds: int
    force_pmset: bool
    allow_battery: bool
    dry_run: bool
    background: bool
    verbose: bool


class DryRunBackend:
    """Report hold changes without touching Amphetamine or pmset."""

    name = "dry-run"
    owns_setting = False

    def __init__(self, real_name: str):
        self.real_name = real_name

    def acquire(self) -> str:
        return f"dry-run; would use {self.real_name}"

    def release(self) -> str:
        return "dry-run; sleep settings unchanged"

    def keep_warm(self) -> bool:
        return True

    def refresh_if_due(self) -> None:
        return None


class HoldController:
    """Remember whether this process currently believes the hold is on."""

    def __init__(
        self,
        backend: Any,
        *,
        backend_reason: str = "",
        amphetamine_state: str = "",
    ):
        self.backend = backend
        self.held = False
        # Logged on every status read so a pmset fallback is not only in the
        # startup scrollback.
        self.backend_reason = backend_reason
        self.amphetamine_state = amphetamine_state

    def acquire(self) -> str:
        note = self.backend.acquire()
        self.held = True
        return str(note)

    def release(self) -> str:
        if not self.held:
            return ""
        note = self.backend.release()
        self.held = False
        return str(note)


def coffee_state_dir() -> Path:
    return awake.real_home() / ".config" / "lf-toolbox" / "coffee"


_STAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
# Longer phrases first so "Wi-Fi still down" is not partly colored as "Wi-Fi on".
_PAINT_PHRASES: tuple[tuple[str, str], ...] = (
    ("Wi-Fi still down", typer.colors.RED),
    ("hold was on", typer.colors.RED),
    ("lid closed", typer.colors.YELLOW),
    ("sleep hold off", typer.colors.YELLOW),
    ("lid opened", typer.colors.GREEN),
    ("lid open", typer.colors.GREEN),
    ("hold off", typer.colors.YELLOW),
    ("hold on", typer.colors.GREEN),
    ("Wi-Fi on", typer.colors.GREEN),
)


def paint(text: str, *, enabled: bool | None = None) -> str:
    """Color the few words that change what a coffee line means.

    Stored status text stays plain. Color is only for a terminal, and
    ``NO_COLOR`` turns it off.
    """
    if enabled is None:
        enabled = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    if not enabled or not text:
        return text
    pieces: list[tuple[str, str | None]] = [(text, None)]
    for phrase, color in _PAINT_PHRASES:
        next_pieces: list[tuple[str, str | None]] = []
        for chunk, existing in pieces:
            if existing is not None or phrase not in chunk:
                next_pieces.append((chunk, existing))
                continue
            parts = chunk.split(phrase)
            for index, part in enumerate(parts):
                if part:
                    next_pieces.append((part, None))
                if index != len(parts) - 1:
                    next_pieces.append((phrase, color))
        pieces = next_pieces
    return "".join(chunk if color is None else typer.style(chunk, fg=color) for chunk, color in pieces)


def _say(text: str) -> None:
    info(paint(text))


def require_macos() -> None:
    if sys.platform == "darwin":
        return
    fatal(
        "lf coffee keeps a Mac awake until you stop it. "
        "It drives Amphetamine or `pmset disablesleep`, which exist only on macOS. "
        f"This machine is {sys.platform}; sleep settings were not changed."
    )


class LiveLine:
    """One status row rewritten in place on a foreground terminal.

    A log file stays append-only. ``break_for_log`` ends the row before a
    dated line so that line is not painted over the status. ``close`` does
    the same on the way out so the shell prompt does not eat the row.
    """

    def __init__(self, stream: Any, *, enabled: bool) -> None:
        self._stream = stream
        self.enabled = enabled
        self._text: str | None = None
        self._open = False

    def draw(self, text: str) -> None:
        if not self.enabled or (self._open and text == self._text):
            return
        self._stream.write(f"\r{paint(text)}\x1b[K")
        self._stream.flush()
        self._text = text
        self._open = True

    def break_for_log(self) -> None:
        if not self.enabled or not self._open:
            return
        self._stream.write("\n")
        self._stream.flush()
        self._open = False

    def close(self) -> None:
        self.break_for_log()


# The foreground loop sets this so ``emit`` can end the live row first.
_LIVE: LiveLine | None = None


def emit(text: str, *, now: datetime | None = None) -> None:
    """Print one dated status line. Callers should not print every poll.

    The stored event text is the plain ``text``. Color is applied only to
    the line written to the terminal. A live status row is ended first so
    this line starts on its own row.
    """
    if _LIVE is not None:
        _LIVE.break_for_log()
    stamp = (now or datetime.now()).strftime(_STAMP_FORMAT)
    _say(f"{stamp}  {text}")


def session_start_line(*, hold_available: bool) -> str | None:
    """Confirmation that this run is going, once the password has succeeded.

    ``None`` when the pmset helper did not start. That path already said the
    hold was not taken; a second "session started" would be wrong.
    """
    if not hold_available:
        return None
    return "coffee session started"


def _live_line_enabled(config: CoffeeConfig) -> bool:
    """The rewriting row is only for a foreground terminal, and not ``--verbose``."""
    return sys.stdout.isatty() and not config.verbose and not config.background


def release_line(note: str) -> str:
    """Say the sleep hold is gone.

    This is coffee's decision. It does not mean macOS has entered system
    sleep; that is a separate line printed after the Mac wakes.
    """
    cleaned = " ".join(note.split())
    if cleaned:
        return f"hold off ({cleaned})"
    return "hold off"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    awake.chown_invoker(path.parent)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    awake.chown_invoker(path)


def _ensure_single_instance(state_dir: Path) -> None:
    """Hold an exclusive flock for the life of the daemon."""
    import fcntl

    global _LOCK_FD
    lock_path = state_dir / "daemon.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    awake.chown_invoker(lock_path)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        fatal("coffee is already running. Use `lf coffee status` or `lf coffee stop`.")
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    _LOCK_FD = fd


def daemon_is_running(state_dir: Path) -> bool:
    import fcntl

    path = state_dir / "daemon.lock"
    if not path.exists():
        return False
    fd = os.open(path, os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _read_pid(state_dir: Path) -> int | None:
    lock_path = state_dir / "daemon.lock"
    try:
        lines = lock_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    if lines:
        try:
            return int(lines[0].strip())
        except ValueError:
            pass
    state = _read_json(state_dir / "state.json")
    pid = state.get("pid") if state else None
    return pid if isinstance(pid, int) else None


def _wait_dead(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not awake.pid_alive(pid):
            return True
        time.sleep(0.1)
    return not awake.pid_alive(pid)


def _cursor_running() -> bool | None:
    try:
        result = awake.default_run(["ps", "-ax", "-o", "comm="], interactive=False, timeout=3)
    except awake.CommandError:
        return None
    return activity.cursor_running_from_ps(result.stdout)


def _backend_label(backend: Any) -> str:
    real_name = getattr(backend, "real_name", None)
    if isinstance(real_name, str) and real_name:
        return f"dry-run:{real_name}"
    name = getattr(backend, "name", None)
    return str(name) if name else "unknown"


_EVENT_NAMES = ("lid", "sleep", "wake")


def _state_payload(
    controller: HoldController,
    snapshot: activity.MonitorSnapshot,
    config: CoffeeConfig,
    events: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "pid": os.getpid(),
        "backend": _backend_label(controller.backend),
        "hold": controller.held,
        "lid": snapshot.lid,
        "lid_detail": snapshot.lid_detail,
        "phase": snapshot.phase.value,
        "reason": snapshot.reason,
        "power": snapshot.power,
        "agents": [
            {
                "key": agent.key,
                "name": agent.name,
                "id": agent.composer_id,
                "workspace": agent.workspace,
                "reason": agent.reason,
            }
            for agent in snapshot.agents
        ],
        "updated_at": time.time(),
        "dry_run": config.dry_run,
        "backend_reason": controller.backend_reason,
        "amphetamine": controller.amphetamine_state,
    }
    if events:
        payload["events"] = events
    return payload


def _load_events(state_dir: Path) -> dict[str, dict[str, Any]]:
    """Keep the last lid, sleep, and wake across polls and restarts.

    A new coffee process rewrites state.json on the first poll. Loading the
    previous events first means ``lf coffee status`` still shows a sleep that
    already finished.
    """
    state = _read_json(state_dir / "state.json")
    raw = state.get("events") if state else None
    if not isinstance(raw, dict):
        return {}
    loaded: dict[str, dict[str, Any]] = {}
    for key in _EVENT_NAMES:
        item = raw.get(key)
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        at = item.get("at")
        loaded[key] = {"text": text, "at": at if isinstance(at, (int, float)) else None}
    return loaded


def _remember_events(
    events: dict[str, dict[str, Any]],
    steps: list[activity.StatusStep],
    *,
    now: float,
) -> None:
    """Record monitored events. Later polls must not drop earlier ones."""
    for step in steps:
        if step.kind != "log" or step.event not in _EVENT_NAMES:
            continue
        at = step.event_at if isinstance(step.event_at, (int, float)) else now
        events[step.event] = {"text": step.text, "at": at}
        # The summary already names the wake. Drop a previous wake line so
        # status does not show an older wake beside the new summary.
        if step.event == "sleep" and step.text.startswith(("asleep ", "unavailable")):
            events.pop("wake", None)


def _format_saved_agent(payload: dict[str, Any]) -> str:
    agent = activity.BusyAgent(
        key=str(payload.get("key") or payload.get("id") or "agent"),
        name=str(payload.get("name") or payload.get("key") or "agent"),
        composer_id=payload.get("id") if isinstance(payload.get("id"), str) else None,
        workspace=payload.get("workspace") if isinstance(payload.get("workspace"), str) else None,
        reason=str(payload.get("reason") or ""),
    )
    return activity.format_agent(agent)


def _print_saved_state(state_dir: Path, *, running: bool) -> None:
    state = _read_json(state_dir / "state.json")
    if not state:
        return
    prefix = "" if running else "last "
    _say(f"{prefix}backend: {state.get('backend', 'unknown')}")
    backend_reason = state.get("backend_reason")
    if isinstance(backend_reason, str) and backend_reason:
        _say(f"{prefix}backend detail: {backend_reason}")
    amphetamine_state = state.get("amphetamine")
    if isinstance(amphetamine_state, str) and amphetamine_state:
        _say(f"{prefix}amphetamine: {amphetamine_state}")
    _say(f"{prefix}hold: {'yes' if state.get('hold') else 'no'}")
    lid = state.get("lid", "unknown")
    detail = state.get("lid_detail") or "best-effort"
    _say(f"{prefix}lid: {lid} ({detail})")
    _print_events(state, prefix=prefix)
    _say(f"{prefix}power: {state.get('power', 'unknown')}")
    _say(f"{prefix}agent: {state.get('phase', 'unknown')}")
    agents = state.get("agents")
    if isinstance(agents, list) and agents:
        for item in agents:
            if isinstance(item, dict):
                _say(f"  {_format_saved_agent(item)}")
    else:
        _say("  none")
    reason = state.get("reason")
    if isinstance(reason, str) and reason:
        _say(f"{prefix}reason: {reason}")
    updated = state.get("updated_at")
    if isinstance(updated, (int, float)):
        _say(f"{prefix}updated: {datetime.fromtimestamp(updated).strftime(_STAMP_FORMAT)}")


def _print_events(state: dict[str, Any], *, prefix: str) -> None:
    """Print the latest lid, system sleep, and user wake.

    Sleep and wake lines already carry their own clock time. The lid line
    does not, so its observed time is added here.
    """
    events = state.get("events")
    if not isinstance(events, dict):
        return
    # "last " is already the prefix when coffee is stopped. The label itself
    # stays "lid event" so a stopped run does not print "last last lid".
    labels = (("lid", "lid event"), ("sleep", "sleep event"), ("wake", "wake event"))
    for key, label in labels:
        item = events.get(key)
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        at = item.get("at")
        if key == "lid" and isinstance(at, (int, float)):
            stamp = datetime.fromtimestamp(at).strftime(_STAMP_FORMAT)
            _say(f"{prefix}{label}: {text} ({stamp})")
        else:
            _say(f"{prefix}{label}: {text}")


def startup_lines(
    config: CoffeeConfig,
    backend_name: str,
    readiness: awake.AmphetamineReadiness,
) -> tuple[str, ...]:
    """The lines printed before the password. Two at most.

    Amphetamine's checkbox steps stay on ``lf coffee setup`` and
    ``lf coffee status``. ``--verbose`` prints them after the password.
    A child started with ``--background`` inherits the helper socket and
    does not ask again.
    """
    head = f"coffee · {backend_name} · idle {config.idle_seconds}s · poll {config.poll_seconds}s"
    if config.dry_run:
        return (head, "dry-run: detection only; sleep settings will not change")
    if backend_name != "pmset" or os.environ.get("LF_COFFEE_PMSET_SOCK") or os.geteuid() == 0:
        return (head,)
    second = {
        "missing": "Amphetamine is not installed. Password once for this run.",
        "not-configured": "Amphetamine is not ready for a closed lid. Password once for this run.",
        "not-usable": "Amphetamine is not usable. Password once for this run.",
    }.get(readiness.state, "Password once for this run.")
    return (head, second)


def _emit_details(config: CoffeeConfig, readiness: awake.AmphetamineReadiness) -> None:
    """The longer setup and detection notes. ``--verbose`` only."""
    for line in awake.amphetamine_fallback_lines(readiness, dry_run=config.dry_run):
        emit(line)
    if readiness.state == "ready":
        emit(
            "Using Amphetamine. The display may sleep. "
            "Session Defaults already disallow system sleep when the display is closed. "
            "coffee did not change that checkbox."
        )
    emit(
        "The sleep hold stays on until coffee exits. "
        "Agent lines are heuristic (local transcripts and composer status) and may need "
        f"--idle-seconds tuning. That timer does not release the hold. Cloud agents are ignored. "
        "Lid state is best-effort. With the lid open the log stays quiet. "
        "A closed lid without an external display is not clamshell mode; "
        "coffee turns Wi-Fi back on if macOS powered the radio off. "
        "Dark wakes are one catch-up summary when you open the lid or wake "
        "the Mac from the keyboard, trackpad, or power button."
    )


@dataclass
class _PmsetAccess:
    """How this run will change ``disablesleep``.

    ``client`` is the root helper. ``direct`` means this process is already
    root (``sudo lf coffee``). ``failed`` means the helper did not start, so
    later acquires must not ask for the password again.
    """

    client: awake.PmsetHelperClient | None = None
    direct: bool = False
    failed: bool = False
    opened: bool = False


class _UnavailablePmset:
    """A pmset backend that refuses without prompting."""

    name = "pmset"
    owns_setting = False

    def acquire(self) -> str:
        raise awake.CommandError(["pmset"], 1, "hold was not taken")

    def release(self) -> str:
        return "hold was not taken"

    def keep_warm(self) -> bool:
        return True


def _open_pmset(state_dir: Path, access: _PmsetAccess, *, announced: bool) -> None:
    """Ask for the password once, then start the root helper.

    Already-root and a child that inherited the helper socket skip the prompt.
    A cancelled password stops coffee. A helper that exits after the password
    is one line, and later holds are not taken.
    """
    if access.opened:
        return
    access.opened = True
    if os.geteuid() == 0:
        access.direct = True
        return
    sock = os.environ.get("LF_COFFEE_PMSET_SOCK")
    if sock:
        access.client = awake.PmsetHelperClient(Path(sock))
        return
    if not announced:
        emit("Password once for this run.")
    try:
        awake.default_run(["sudo", "-v"], interactive=True, timeout=180)
    except awake.CommandError as exc:
        fatal(f"hold was not taken: {exc}")
    try:
        access.client = awake.start_pmset_helper(state_dir, os.getpid())
    except awake.CommandError as exc:
        access.failed = True
        emit(f"hold was not taken: {exc}")
        return
    os.environ["LF_COFFEE_PMSET_SOCK"] = str(access.client.sock_path)


def _pmset_backend(state_dir: Path, access: _PmsetAccess) -> Any:
    if access.failed:
        return _UnavailablePmset()
    return awake.PmsetBackend(state_dir, client=access.client)


def _build_backend(
    name: str,
    state_dir: Path,
    *,
    dry_run: bool,
    access: _PmsetAccess | None = None,
) -> Any:
    if dry_run:
        return DryRunBackend(name)
    if name == "amphetamine":
        return awake.AmphetamineBackend(state_dir)
    return _pmset_backend(state_dir, access or _PmsetAccess(direct=os.geteuid() == 0, opened=True))


def _observe(config: CoffeeConfig) -> activity.MonitorSnapshot:
    decision = activity.scan_activity(
        now=time.time(),
        idle_seconds=float(config.idle_seconds),
        cursor_running=_cursor_running(),
        config_dir=activity.default_cursor_config_dir(),
        user_dir=activity.default_cursor_user_dir(),
    )
    platform = awake.read_platform_state()
    power = awake.read_power_source()
    transition = activity.transition_hold(
        power=power,
        allow_battery=config.allow_battery,
    )
    block = None if transition.hold else transition.reason
    recorded = platform.power
    external_display: bool | None = None
    wifi_note: str | None = None
    # Only a closed lid needs the display and Wi-Fi read. Restore the radio
    # while this poll wants the hold, including when no agent is busy: a shut
    # lid can power Wi-Fi off, and the session is still supposed to stay awake.
    # Real clamshell already keeps the network up. --ac-only on battery does
    # not fight the radio, because that session is allowed to sleep.
    if platform.lid.position == "closed":
        network = awake.assess_closed_lid_network(restore_wifi=transition.hold)
        external_display = network.external_display
        wifi_note = network.wifi_note
    return activity.MonitorSnapshot(
        lid=platform.lid.position,
        lid_detail=platform.lid.detail,
        agents=decision.agents,
        phase=decision.phase,
        reason=decision.reason,
        power=power,
        want_hold=transition.hold,
        block_reason=block,
        warning=decision.warning,
        external_display=external_display,
        wifi_note=wifi_note,
        sleep_reason=recorded.sleep_reason,
        wake_reason=recorded.wake_reason,
        wake_type=recorded.wake_type,
        user_wake=recorded.user_wake,
        sleep_wake_id=recorded.sleep_wake_id,
        wake_at=recorded.wake_at,
    )


def _with_power_gap(
    previous: activity.MonitorSnapshot | None,
    snapshot: activity.MonitorSnapshot,
    *,
    suspended_seconds: float,
    gap_start: float | None,
) -> activity.MonitorSnapshot:
    """Attach ``pmset -g log`` rows for the gap since the previous wait.

    Read only after a freeze or a new sleep id. The first poll has no gap,
    so a wake from before coffee started is not replayed.
    """
    if previous is None or gap_start is None:
        return snapshot
    changed = activity._sleep_cycle_changed(previous, snapshot)
    if suspended_seconds < activity._MIN_SUSPEND_SECONDS and not changed:
        return snapshot
    end = time.time()
    try:
        raw = awake.read_pmset_log()
    except awake.CommandError:
        return replace(snapshot, power_cycles=(), power_log_read=False)
    cycles = activity.parse_pmset_log(raw, start=gap_start, end=end)
    return replace(snapshot, power_cycles=cycles, power_log_read=True)


def _acquire_steps_for_poll(
    steps: list[activity.StatusStep],
    *,
    now: float,
    retry_at: float,
    want_hold: bool,
    held: bool,
    quiet: bool,
) -> list[activity.StatusStep]:
    """Decide whether this poll may try to take the sleep hold.

    Flow:
    1. After a failed acquire, ``retry_at`` is a few minutes ahead. Drop
       every acquire the status plan already queued. That plan adds one on
       every poll while the hold is wanted and still off, which would
       otherwise log the same failure on every poll.
    2. ``retry_at`` of 0 means the failure wait has elapsed, or never
       started. That is session start, and the poll after a hold that
       stuck. Keep an acquire the plan already queued. If it did not, and
       the hold is still wanted, append one. ``quiet`` hides the success
       line while the lid is open.
    """
    if now < retry_at:
        return [step for step in steps if step.kind != "acquire"]
    if want_hold and not held and not any(step.kind == "acquire" for step in steps):
        return [*steps, activity.StatusStep("acquire", "", quiet=quiet)]
    return steps


def _apply_steps(
    steps: list[activity.StatusStep],
    controller: HoldController,
    state_dir: Path,
    *,
    on_acquire_failure: Callable[[], None],
) -> None:
    """Print status lines and change the hold between them.

    A ``release`` step is executed before ``hold off`` so the final line
    means the backend has already restored sleep (or reported why it could
    not). That line is coffee's hold, not macOS entering system sleep.
    """
    for step in steps:
        if step.kind == "log":
            emit(step.text)
            continue
        if step.kind == "acquire":
            try:
                note = controller.acquire()
            except awake.CommandError as exc:
                if getattr(controller.backend, "name", "") == "amphetamine":
                    # The session did not start. Say why, print the checkbox
                    # step, then take the pmset hold in this same poll so the
                    # switch is in the log before "hold on".
                    failed = awake.session_failed_readiness()
                    controller.backend_reason = f"{failed.reason} ({exc})"
                    controller.amphetamine_state = failed.state
                    for line in awake.amphetamine_fallback_lines(failed, dry_run=False):
                        emit(line)
                    emit(controller.backend_reason)
                    access = getattr(controller, "pmset_access", None)
                    if isinstance(access, _PmsetAccess):
                        _open_pmset(state_dir, access, announced=False)
                        controller.backend = _pmset_backend(state_dir, access)
                    else:
                        controller.backend = awake.PmsetBackend(state_dir)
                    try:
                        note = controller.acquire()
                    except awake.CommandError as pmset_error:
                        on_acquire_failure()
                        emit(f"hold was not taken: {pmset_error}")
                        continue
                else:
                    on_acquire_failure()
                    emit(f"hold was not taken: {exc}")
                    continue
            if not step.quiet:
                emit(f"hold on ({note})" if note else "hold on")
            continue
        if step.kind == "release":
            try:
                note = controller.release()
            except awake.CommandError as exc:
                emit(f"could not release sleep hold: {exc}")
                continue
            if not step.quiet:
                emit(release_line(note))


def _maintain(controller: HoldController, warned: dict[str, bool]) -> None:
    backend = controller.backend
    if not controller.held:
        return
    refresh = getattr(backend, "refresh_if_due", None)
    if callable(refresh):
        try:
            refresh()
        except awake.CommandError as exc:
            if not warned.get("refresh"):
                emit(f"could not refresh the awake session: {exc}")
                warned["refresh"] = True
    keep_warm = getattr(backend, "keep_warm", None)
    if callable(keep_warm) and backend.__class__ is awake.PmsetBackend:
        if not keep_warm() and not warned.get("sudo"):
            emit(
                "sudo timestamp could not be refreshed; "
                "restore-on-death may fail until the next `lf coffee` command."
            )
            warned["sudo"] = True


def _relaunch_in_background() -> int:
    """Detach coffee. The caller points the root helper at the child pid."""
    argv = [arg for arg in sys.argv if arg not in {"--background", "-b"}]
    state_dir = coffee_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    awake.chown_invoker(state_dir)
    log_path = state_dir / "coffee.log"
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    handle = open(log_path, "a", encoding="utf-8", buffering=1)
    try:
        proc = subprocess.Popen(
            argv,
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=env,
        )
    finally:
        handle.close()
    info(f"coffee started in the background (pid {proc.pid}). Log: {log_path}")
    return proc.pid


def _release_for_exit(controller: HoldController) -> None:
    if not controller.held:
        return
    emit("stopping; releasing sleep hold")
    try:
        note = controller.release()
    except awake.CommandError as exc:
        emit(f"could not release sleep hold: {exc}")
        return
    emit(release_line(note))


def _current_readiness(*, force_pmset: bool) -> awake.AmphetamineReadiness:
    """Read the app bundle and the closed-lid preference. Does not write either."""
    installed = awake.amphetamine_installed()
    usable = awake.amphetamine_bundle_usable() if installed else False
    allowed = awake.read_closed_display_sleep_allowed() if installed and usable else None
    return awake.assess_amphetamine(
        force_pmset=force_pmset,
        installed=installed,
        usable=usable,
        closed_display_sleep_allowed=allowed,
    )


def _print_live_readiness(readiness: awake.AmphetamineReadiness) -> None:
    """Print what a plain ``lf coffee`` would do right now."""
    backend_name, why = awake.choose_backend(readiness)
    info(f"amphetamine: {readiness.state}")
    info(f"default backend: {backend_name} ({why})")
    for line in awake.amphetamine_fallback_lines(readiness, dry_run=False):
        info(line)
    if readiness.state == "ready":
        info(
            "Session Defaults already disallow system sleep when the display is closed. "
            "coffee does not change that checkbox. `lf coffee --pmset` skips Amphetamine."
        )


def _maybe_open_setup_helper(
    *,
    readiness: awake.AmphetamineReadiness,
    state_dir: Path,
    dry_run: bool,
    interactive: bool,
    mas_on_path: bool,
    run: awake.Run | None = None,
) -> str | None:
    """Open the App Store page or Amphetamine once for this unreadiness state.

    Instructions are printed on every start even when this returns None.
    Dry-run and non-interactive sessions never open a window. A failed open
    leaves the marker unset so the next foreground start can retry.
    """
    if dry_run or not interactive or readiness.state not in {"missing", "not-configured", "not-usable"}:
        return None
    marker = state_dir / f"setup-opened-{readiness.state}"
    if marker.exists():
        return None
    # Not configured: open the app so Session Defaults is one menu away.
    # Missing or not usable: open the store page (mas, else the public URL).
    plan = awake.plan_amphetamine_setup(
        installed=readiness.state == "not-configured",
        mas_on_path=mas_on_path,
        closed_display_sleep_allowed=None,
    )
    used = awake.run_setup_plan(plan, run=run)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("opened\n", encoding="utf-8")
    return used.message


def serve(config: CoffeeConfig) -> None:
    """Poll until coffee exits, and hold sleep for that whole session.

    Each iteration reads the lid, the last system sleep/wake, the power
    source, and local agent signals. The hold follows power, not agents.
    A foreground terminal shows that as one rewriting status line, not a
    log row per agent. A closed lid prints one summary, including whether
    an external display makes this clamshell and whether Wi-Fi is up.
    While the lid stays closed, the next log line is an agent-count change,
    a hold change, or Wi-Fi crossing to still-down. Dark wakes accumulate
    until the lid opens or a keyboard, trackpad, or power-button wake, then
    one summary covers the whole stretch. ``--verbose`` keeps the per-agent
    lines and lists each sleep cycle as it happens.

    Observation errors do not drop the hold when battery is allowed. With
    ``--ac-only``, three failed polls in a row release it, so a stuck power
    read cannot pin a laptop that might be on battery. A failed acquire is
    retried after a few minutes, not every poll.
    """
    global _LIVE
    require_macos()
    state_dir = coffee_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    awake.chown_invoker(state_dir)

    # Two short lines, then the password, then anything longer. A background
    # parent still has the terminal; the child repeats the short line in the
    # log and reuses the helper socket instead of asking again.
    readiness = _current_readiness(force_pmset=config.force_pmset)
    backend_name, why = awake.choose_backend(readiness)
    # The login agent has no terminal. Amphetamine can take the hold without
    # sudo. Anything else would call sudo, fail, and exit 1, and KeepAlive
    # would start another copy. Exit 0 so a missing checkbox stays quiet.
    if launchd.launchd_requested() and backend_name != "amphetamine":
        emit(launchd.NOT_READY_MESSAGE)
        raise typer.Exit(0)
    for line in startup_lines(config, backend_name, readiness):
        emit(line)
    access = _PmsetAccess()
    hold_available = True
    if backend_name == "pmset" and not config.dry_run:
        _open_pmset(state_dir, access, announced=True)
        hold_available = not access.failed
    started = session_start_line(hold_available=hold_available)
    if started:
        emit(started)
    if config.verbose:
        _emit_details(config, readiness)
    if readiness.state in {"missing", "not-configured", "not-usable"}:
        try:
            opened = _maybe_open_setup_helper(
                readiness=readiness,
                state_dir=state_dir,
                dry_run=config.dry_run,
                interactive=sys.stdin.isatty() and sys.stdout.isatty(),
                mas_on_path=shutil.which("mas") is not None,
            )
        except awake.CommandError as exc:
            emit(f"could not open the Amphetamine setup helper: {exc}")
        else:
            if opened:
                emit(opened)

    if config.background:
        child_pid = _relaunch_in_background()
        if access.client is not None:
            try:
                access.client.watch(child_pid)
            except awake.CommandError as exc:
                emit(f"hold was not taken: {exc}")
        raise typer.Exit()

    _ensure_single_instance(state_dir)

    # The helper already restored a dead owner's lock. A root process, or a
    # run that has no helper, still clears one here.
    if access.client is None:
        restored = awake.recover_orphan_lock(state_dir, direct=os.geteuid() == 0)
        if restored:
            emit(restored)

    controller = HoldController(
        _build_backend(backend_name, state_dir, dry_run=config.dry_run, access=access),
        backend_reason=why,
        amphetamine_state=readiness.state,
    )
    controller.pmset_access = access

    def _safety_release() -> None:
        if controller.held:
            try:
                controller.release()
            except awake.CommandError:
                return

    atexit.register(_safety_release)

    def _request_stop(signum: int, frame: object) -> None:
        del signum, frame
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)

    previous: activity.MonitorSnapshot | None = None
    # 0 means "not waiting". A future monotonic time is the pause after
    # "hold was not taken". Infinity is always in the future, so it would
    # drop the first acquire and the Mac would sleep with the lid closed.
    acquire_retry_at = 0.0
    observation_failures = 0
    warned = {"refresh": False, "sudo": False}
    last_maintenance = time.monotonic()
    state_path = state_dir / "state.json"
    events = _load_events(state_dir)
    # How long the previous poll wait was frozen. The first pass has not
    # waited yet. Wall time jumps during system sleep and the monotonic
    # clock does not, so their difference is the suspend length. Measuring
    # only the wait keeps a slow Cursor read from looking like sleep.
    # ``gap_start`` is the wall clock when that wait began. The power log
    # is read for events after it, which is the gap this process was frozen.
    suspended_seconds = 0.0
    gap_start: float | None = None
    # Dark wakes stay here until the user is looking. Verbose prints each
    # cycle itself and does not use the digest.
    digest = activity.SleepDigest()
    live = LiveLine(sys.stdout, enabled=_live_line_enabled(config))
    _LIVE = live

    def _note_acquire_failure() -> None:
        nonlocal acquire_retry_at
        acquire_retry_at = time.monotonic() + _ACQUIRE_RETRY_SECONDS

    def _remember_pending_sleep() -> None:
        """Keep ``lf coffee status`` on the running total before it is printed.

        The foreground log stays quiet. The saved sleep event is the same
        sentence the catch-up line will use, growing as dark wakes arrive.
        """
        if config.verbose or not digest.pending:
            return
        text, at = digest.catch_up()
        events["sleep"] = {"text": text, "at": at}
        events.pop("wake", None)

    try:
        while True:
            try:
                snapshot = _observe(config)
                observation_failures = 0
            except Exception as exc:
                # Flow for a failed poll:
                # 1. Fewer than three failures, and a hold is already on:
                #    reuse the previous snapshot so one bad ioreg/pmset/sqlite
                #    read does not flap the status line.
                # 2. Otherwise, battery allowed (the default): still want the
                #    hold. A failed read is not a request to sleep.
                # 3. ``--ac-only``: release. Power cannot be shown to be AC,
                #    and a stuck reader must not pin a laptop on battery.
                observation_failures += 1
                warning = f"observation failed ({exc})"
                if (
                    observation_failures < _OBSERVATION_FAILURES_BEFORE_RELEASE
                    and previous is not None
                    and controller.held
                ):
                    snapshot = replace(previous, warning=warning, power_cycles=None, power_log_read=False)
                else:
                    # Keep the last sleep/wake identity. Clearing it would make
                    # the next good poll look like a baseline, and a real wake
                    # during the blip would never be printed.
                    want_hold = config.allow_battery
                    failed = activity.MonitorSnapshot(
                        lid="unknown",
                        lid_detail="best-effort; observation failed",
                        agents=(),
                        phase=activity.AgentPhase.IDLE,
                        reason=warning,
                        power="unknown",
                        want_hold=want_hold,
                        block_reason=None,
                        warning=warning,
                    )
                    if previous is not None:
                        failed = replace(
                            failed,
                            sleep_reason=previous.sleep_reason,
                            wake_reason=previous.wake_reason,
                            wake_type=previous.wake_type,
                            user_wake=previous.user_wake,
                            sleep_wake_id=previous.sleep_wake_id,
                            wake_at=previous.wake_at,
                        )
                    snapshot = failed

            snapshot = _with_power_gap(
                previous,
                snapshot,
                suspended_seconds=suspended_seconds,
                gap_start=gap_start,
            )
            steps = activity.plan_status_events(
                previous,
                snapshot,
                hold=controller.held,
                verbose=config.verbose,
                suspended_seconds=suspended_seconds,
                sleep_digest=None if config.verbose else digest,
            )
            steps = _acquire_steps_for_poll(
                steps,
                now=time.monotonic(),
                retry_at=acquire_retry_at,
                want_hold=snapshot.want_hold,
                held=controller.held,
                quiet=not config.verbose and snapshot.lid != "closed",
            )
            # A flush already cleared the digest and put the summary in
            # ``steps``. A pending digest is the running total for status.
            _remember_pending_sleep()
            _remember_events(events, steps, now=time.time())
            _apply_steps(steps, controller, state_dir, on_acquire_failure=_note_acquire_failure)
            # A hold that stuck clears the failure wait. A later release
            # (--ac-only on battery, then back on AC) can acquire again.
            if controller.held:
                acquire_retry_at = 0.0
            previous = snapshot
            try:
                _write_json(state_path, _state_payload(controller, snapshot, config, events))
            except OSError as exc:
                emit(f"could not write status file: {exc}")
            if time.monotonic() - last_maintenance >= 60:
                _maintain(controller, warned)
                last_maintenance = time.monotonic()
            # Draw after every log line this poll, so the status row sits
            # underneath them for the wait.
            live.draw(
                activity.format_live_status(
                    snapshot,
                    hold=controller.held,
                    digest=None if config.verbose else digest,
                )
            )
            wait_wall = time.time()
            wait_mono = time.monotonic()
            time.sleep(config.poll_seconds)
            # System sleep advances wall time and pauses the monotonic clock.
            # The difference is how long this wait was frozen. The next poll
            # reads the power log from ``wait_wall`` forward instead of
            # treating that freeze as one sleep.
            gap_start = wait_wall
            suspended_seconds = (time.time() - wait_wall) - (time.monotonic() - wait_mono)
            if suspended_seconds < 0:
                suspended_seconds = 0.0
    except KeyboardInterrupt:
        pass
    finally:
        # Ctrl+C and SIGTERM land here. A digest that was never flushed is
        # printed first, so quitting without opening the lid still records
        # the night. Then release only when this process still owns the hold.
        try:
            if not config.verbose and digest.pending:
                text, at = digest.catch_up()
                emit(text)
                events["sleep"] = {"text": text, "at": at}
                events.pop("wake", None)
                digest.clear()
            if controller.held:
                _release_for_exit(controller)
            else:
                emit("stopping")
            if previous is not None:
                try:
                    _write_json(state_path, _state_payload(controller, previous, config, events))
                except OSError:
                    pass
        finally:
            live.close()
            _LIVE = None


def _print_log_tail(snapshot: launchd.AgentSnapshot) -> None:
    if snapshot.tail_path is None:
        return
    lines = launchd.log_tail(snapshot.tail_path)
    if not lines:
        return
    typer.echo("")
    for line in lines:
        typer.echo(line)


def _status() -> None:
    require_macos()
    snapshot = _agent_snapshot()
    typer.echo(launchd.format_status_header(snapshot, now=datetime.now()))
    typer.echo("")
    _print_live_readiness(_current_readiness(force_pmset=False))
    state_dir = coffee_state_dir()
    running = state_dir.exists() and daemon_is_running(state_dir)
    if not running:
        note = awake.recover_orphan_lock(state_dir) if state_dir.exists() else None
        info("running: no")
        if note:
            info(note)
        if state_dir.exists():
            _print_saved_state(state_dir, running=False)
        _print_log_tail(snapshot)
        return
    pid = _read_pid(state_dir)
    info("running: yes")
    if pid is not None:
        info(f"pid: {pid}")
    _print_saved_state(state_dir, running=True)
    _print_log_tail(snapshot)


def _session_uid() -> int:
    """Uid of the login that owns the agent. sudo keeps the invoking user."""
    if os.geteuid() == 0:
        text = os.environ.get("SUDO_UID")
        if text and text.isdigit():
            return int(text)
    return os.getuid()


def _coffee_pid() -> int | None:
    state_dir = coffee_state_dir()
    if not state_dir.exists() or not daemon_is_running(state_dir):
        return None
    pid = _read_pid(state_dir)
    if pid is None or not awake.pid_alive(pid):
        return None
    return pid


def _agent_snapshot() -> launchd.AgentSnapshot:
    return launchd.load_snapshot(
        home=awake.real_home(),
        uid=_session_uid(),
        coffee_pid=_coffee_pid(),
    )


def _refuse_root_agent() -> None:
    if os.geteuid() == 0:
        fatal(launchd.ROOT_MESSAGE)


def _apply_plan(plan: launchd.ServicePlan) -> None:
    """Write the plist, stop if requested, then run launchctl.

    A non-zero plan is a refusal: nothing is written and coffee is left
    running. Restart relies on that order.
    """
    if plan.exit_code != 0:
        fatal(plan.messages[0] if plan.messages else "coffee login agent was not changed.")
    if plan.plist is not None and plan.plist_path is not None:
        try:
            launchd.write_plist(plan.plist_path, plan.plist)
        except OSError as exc:
            fatal(f"could not write the login agent: {exc}")
    if plan.stop_first:
        _stop(announce_login=False)
        if _coffee_pid() is not None:
            fatal("coffee is still running, so the login agent was not started.")
    for argv in plan.calls:
        try:
            awake.default_run(list(argv), interactive=False, timeout=30)
        except awake.CommandError as exc:
            fatal(str(exc))
    for message in plan.messages:
        info(message)


def _stop(*, announce_login: bool = True) -> None:
    require_macos()
    state_dir = coffee_state_dir()
    if not state_dir.exists() or not daemon_is_running(state_dir):
        note = awake.recover_orphan_lock(state_dir) if state_dir.exists() else None
        info("coffee is not running.")
        if note:
            info(note)
    else:
        pid = _read_pid(state_dir)
        if pid is None or not awake.pid_alive(pid):
            note = awake.recover_orphan_lock(state_dir)
            info("coffee is not running.")
            if note:
                info(note)
        else:
            os.kill(pid, signal.SIGTERM)
            if not _wait_dead(pid, 5):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                _wait_dead(pid, 2)
            info(f"stopped coffee (pid {pid}).")
            note = awake.recover_orphan_lock(state_dir)
            if note:
                info(note)
    # enable stays on across a clean stop. Say so, or the next login looks
    # like the stop did not stick.
    if announce_login and _agent_will_start_next_login():
        info("The next login will start coffee again.")


def _agent_will_start_next_login() -> bool:
    try:
        snapshot = _agent_snapshot()
    except OSError:
        return False
    return snapshot.installed and snapshot.enabled is True


def _service_plan_inputs() -> tuple[launchd.AgentSnapshot, bool]:
    snapshot = _agent_snapshot()
    readiness = _current_readiness(force_pmset=False)
    return snapshot, readiness.state == "ready"


@app.callback(invoke_without_command=True)
def coffee(
    ctx: typer.Context,
    idle_seconds: int = typer.Option(
        activity.DEFAULT_IDLE_SECONDS,
        "--idle-seconds",
        help=(
            "Seconds without local agent output before the status line counts "
            "that session as idle. Does not release the sleep hold."
        ),
    ),
    poll_seconds: int = typer.Option(
        activity.DEFAULT_POLL_SECONDS,
        "--poll-seconds",
        help="How often to re-check Cursor and the lid.",
    ),
    pmset: bool = typer.Option(
        False,
        "--pmset",
        help="Use sudo pmset disablesleep instead of Amphetamine.",
    ),
    allow_battery: bool = typer.Option(
        True,
        "--allow-battery/--ac-only",
        help="Hold sleep on battery. This is the default. --ac-only requires AC power.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Print detection and hold decisions without changing sleep settings.",
    ),
    background: bool = typer.Option(
        False,
        "-b",
        "--background",
        help="Detach and write status lines to the coffee log. Foreground is the default.",
    ),
    verbose: bool = typer.Option(
        False,
        "-V",
        "--verbose",
        help=(
            "Print a line on every poll, plus every agent and hold change, "
            "and print each sleep cycle as it happens. The default keeps a "
            "live status line and one catch-up summary when you look again."
        ),
    ),
) -> None:
    """Keep this Mac awake until coffee exits.

    Runs in the foreground. After the password, one line says the session
    started. The sleep hold stays on whether or not a local Cursor agent is
    busy. The screen may still sleep. With the lid open a single status line
    shows the hold and rewrites itself; the log stays quiet. When the lid
    closes it prints one summary: clamshell or not, how many agents, and
    whether Wi-Fi is up. A closed lid without an external display is not
    clamshell mode; coffee turns Wi-Fi back on if macOS powered the radio
    off while the hold is on. ``--ac-only`` skips the hold on battery.
    Cloud agents appear only as status and do not change the hold. Dark
    wakes become one summary when you open the lid or wake the Mac from the
    keyboard, trackpad, or power button. Ctrl+C restores sleep settings
    before exiting.
    """
    if ctx.invoked_subcommand is not None:
        return
    if idle_seconds < 15:
        raise typer.BadParameter("--idle-seconds must be at least 15")
    if poll_seconds < 1:
        raise typer.BadParameter("--poll-seconds must be at least 1")
    serve(
        CoffeeConfig(
            idle_seconds=idle_seconds,
            poll_seconds=poll_seconds,
            force_pmset=pmset,
            allow_battery=allow_battery,
            dry_run=dry_run,
            background=background,
            verbose=verbose,
        )
    )


@app.command("setup")
def setup() -> None:
    """Open the Amphetamine App Store page, or the app, and print the closed-lid step.

    ``--pmset`` does not need this. coffee cannot uncheck Session Defaults;
    this only opens the page or the app and tells you which box to change.
    """
    require_macos()
    installed = awake.amphetamine_installed()
    usable = awake.amphetamine_bundle_usable() if installed else False
    allowed = awake.read_closed_display_sleep_allowed() if installed and usable else None
    readiness = awake.assess_amphetamine(
        force_pmset=False,
        installed=installed,
        usable=usable,
        closed_display_sleep_allowed=allowed,
    )
    for line in awake.amphetamine_fallback_lines(readiness, dry_run=False):
        info(line)
    if readiness.state == "ready":
        info(
            "Amphetamine is already set up for a closed lid. "
            "coffee did not change Session Defaults. "
            "`lf coffee --pmset` remains the zero-setup path."
        )
    # A broken bundle should get the store page, not `open -a` on a dead app.
    # A saved-off checkbox still opens Amphetamine so the setting can be checked.
    open_app = readiness.state in {"not-configured", "ready"}
    plan = awake.plan_amphetamine_setup(
        installed=open_app,
        mas_on_path=shutil.which("mas") is not None,
        closed_display_sleep_allowed=allowed if open_app else None,
    )
    try:
        used = awake.run_setup_plan(plan)
    except awake.CommandError as exc:
        fatal(f"could not open the Amphetamine setup helper: {exc}")
    info(used.message)


@app.command("status")
def status() -> None:
    """Show the login agent, then Amphetamine, the lid, the last sleep and wake, and the last log lines.

    This does not start or stop coffee, and it does not change the next login.
    """
    _status()


@app.command("stop")
def stop() -> None:
    """Stop coffee and restore sleep settings.

    This session stays down. A clean stop does not disable the login agent,
    so the next graphical login starts coffee again when the agent is enabled.
    """
    _stop()


@app.command("enable")
def enable() -> None:
    """Install the login agent and start it on each graphical login.

    Does not start coffee now. The next login does, after you log in graphically.
    """
    require_macos()
    _refuse_root_agent()
    snapshot, ready = _service_plan_inputs()
    _apply_plan(
        launchd.plan_enable(
            snapshot,
            lf_path=launchd.resolve_lf(sys.argv[0]),
            amphetamine_ready=ready,
        )
    )


@app.command("disable")
def disable() -> None:
    """Do not start the login agent on the next login.

    Does not stop coffee that is already running, and does not delete the agent file.
    """
    require_macos()
    _refuse_root_agent()
    snapshot, _ready = _service_plan_inputs()
    _apply_plan(launchd.plan_disable(snapshot))


@app.command("start")
def start() -> None:
    """Start the login agent now.

    Does not change whether the next login starts it. Run ``enable`` first.
    """
    require_macos()
    _refuse_root_agent()
    snapshot, ready = _service_plan_inputs()
    _apply_plan(launchd.plan_start(snapshot, amphetamine_ready=ready))


@app.command("restart")
def restart() -> None:
    """Stop coffee, then start the login agent again.

    Checks Amphetamine and the agent first. A failed check leaves the current
    session running. This does not change whether the next login starts it.
    """
    require_macos()
    _refuse_root_agent()
    snapshot, ready = _service_plan_inputs()
    _apply_plan(launchd.plan_restart(snapshot, amphetamine_ready=ready))


if __name__ == "__main__":
    app()
