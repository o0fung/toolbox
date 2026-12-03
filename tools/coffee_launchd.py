"""Per-user login agent for ``lf coffee``.

Plain ``lf coffee`` does not call this. ``enable`` writes a LaunchAgent that
runs the same command at graphical login. The agent sets
``LF_COFFEE_LAUNCHD=1`` and never asks for a password.

``launchctl`` targets are not interchangeable. ``gui/<uid>`` is the domain
(``bootstrap``, ``print-disabled``). ``gui/<uid>/com.lf.coffee`` is the
service (``enable``, ``disable``, ``kickstart``, ``print``).
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

try:
    from . import coffee_awake as awake
except ImportError:  # pragma: no cover - direct script execution fallback
    from tools import coffee_awake as awake


LABEL = "com.lf.coffee"
DESCRIPTION = "keep this Mac awake"
LAUNCHD_ENV = "LF_COFFEE_LAUNCHD"
LOG_TAIL_LINES = 10
_STAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
# Right-align labels so the values share one column, as in systemctl status.
# ``Main PID:`` is the widest label; the extra indent matches that sample.
_LABEL_WIDTH = 12
_STATE_RE = re.compile(r"(?m)^\s*state = (.+?)\s*$")
_PID_RE = re.compile(r"(?m)^\s*pid = (\d+)\s*$")
_DISABLED_RE = re.compile(
    r'"([^"]+)"\s*=>\s*(enabled|disabled|true|false)',
    re.IGNORECASE,
)

Run = Callable[..., awake.CommandResult]

NOT_READY_MESSAGE = (
    "Amphetamine is not ready for a closed lid. "
    "Run `lf coffee setup`, then `lf coffee start`."
)
NOT_INSTALLED_MESSAGE = "Login agent is not installed. Run `lf coffee enable` first."
DISABLED_MESSAGE = "Login agent is disabled. Run `lf coffee enable` first."
MISSING_LF_MESSAGE = "Install the `lf` command first. The login agent needs its absolute path."
ROOT_MESSAGE = "Run this as your user. A root agent cannot see your Cursor session."


def launchd_requested(env: dict[str, str] | None = None) -> bool:
    """True when this process was started by the login agent."""
    source = os.environ if env is None else env
    return source.get(LAUNCHD_ENV) == "1"


def gui_domain(uid: int) -> str:
    return f"gui/{uid}"


def service_target(uid: int) -> str:
    return f"{gui_domain(uid)}/{LABEL}"


def agent_plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def service_log_path(home: Path) -> Path:
    return home / "Library" / "Logs" / "lf-coffee.log"


def background_log_path(home: Path) -> Path:
    return home / ".config" / "lf-toolbox" / "coffee" / "coffee.log"


def resolve_lf(
    argv0: str,
    *,
    which: Callable[[str], str | None] | None = None,
) -> Path | None:
    """Absolute path of the ``lf`` executable this command should install.

    Prefer ``argv0`` when it is already that executable. Otherwise use
    ``which``. launchd does not search ``~/.local/bin``.
    """
    finder = shutil.which if which is None else which
    candidate = Path(argv0)
    if candidate.name == "lf" and not candidate.is_absolute():
        found = finder("lf")
        if found:
            candidate = Path(found)
    chosen = _usable_lf(candidate)
    if chosen is not None:
        return chosen
    found = finder("lf")
    if not found:
        return None
    return _usable_lf(Path(found))


def _usable_lf(path: Path) -> Path | None:
    if path.name != "lf" or not path.is_file():
        return None
    # Keep a symlink such as pipx's ``~/.local/bin/lf``. Following it would
    # pin a venv path that changes on the next reinstall.
    absolute = path.absolute()
    if not os.access(absolute, os.X_OK):
        return None
    return absolute


def build_agent_plist(lf_path: Path, home: Path) -> dict[str, Any]:
    """Plist for one foreground ``lf coffee``. No ``--background``.

    ``SuccessfulExit`` false is launchd's ``Restart=on-failure``: a crash
    starts again, and a clean stop stays down. ``LF_COFFEE_LAUNCHD`` tells
    that process not to call sudo.
    """
    lf_path = lf_path.absolute()
    home = home.absolute()
    log_path = service_log_path(home)
    return {
        "Label": LABEL,
        "ProgramArguments": [str(lf_path), "coffee"],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "LimitLoadToSessionType": "Aqua",
        "WorkingDirectory": str(home),
        "EnvironmentVariables": {
            "PATH": f"{lf_path.parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            "PYTHONUNBUFFERED": "1",
            LAUNCHD_ENV: "1",
        },
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
    }


def write_plist(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` as XML. A crash mid-write does not replace the live plist."""
    path.parent.mkdir(parents=True, exist_ok=True)
    log_path = payload.get("StandardOutPath")
    if isinstance(log_path, str) and log_path:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            plistlib.dump(payload, handle, fmt=plistlib.FMT_XML, sort_keys=False)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    temporary.replace(path)


@dataclass(frozen=True)
class AgentSnapshot:
    """What launchd and the coffee lock look like right now."""

    home: Path
    uid: int
    plist_path: Path
    service_log_path: Path
    installed: bool
    # None when ``print-disabled`` could not be read.
    enabled: bool | None
    loaded: bool
    running: bool
    main_pid: int | None
    started_at: datetime | None
    tail_path: Path | None


@dataclass(frozen=True)
class ServicePlan:
    """Commands and plist to apply. Callers perform the I/O."""

    messages: tuple[str, ...]
    plist: dict[str, Any] | None
    plist_path: Path | None
    calls: tuple[tuple[str, ...], ...]
    stop_first: bool
    exit_code: int


def probe(argv: Sequence[str], *, run: Run | None = None) -> tuple[int, str]:
    """Run a command that is allowed to fail.

    ``launchctl print`` exits non-zero when this login has not loaded the
    job. Status and start treat that as "not loaded", not as a failure.
    """
    runner = awake.default_run if run is None else run
    try:
        result = runner(list(argv), interactive=False, timeout=15)
    except awake.CommandError as exc:
        return exc.returncode, exc.stderr
    return result.returncode, result.stdout


def load_snapshot(
    *,
    home: Path,
    uid: int,
    coffee_pid: int | None,
    run: Run | None = None,
) -> AgentSnapshot:
    """Read the plist, the disabled override, and whether the job is loaded.

    Order:
    1. A missing plist means the agent was never enabled.
    2. ``print-disabled`` says whether the next login will start it. A label
       that is absent is enabled. A failed read stays unknown.
    3. ``print`` says whether this login has the job loaded, and its pid.
    4. The coffee lock pid wins over the launchd pid when both exist, because
       the lock is the process holding sleep.
    """
    try:
        return _load_snapshot(home=home, uid=uid, coffee_pid=coffee_pid, run=run)
    except OSError:
        return _blank_snapshot(home=home, uid=uid)


def _blank_snapshot(*, home: Path, uid: int) -> AgentSnapshot:
    plist_path = agent_plist_path(home)
    log_path = service_log_path(home)
    return AgentSnapshot(
        home=home,
        uid=uid,
        plist_path=plist_path,
        service_log_path=log_path,
        installed=False,
        enabled=None,
        loaded=False,
        running=False,
        main_pid=None,
        started_at=None,
        tail_path=None,
    )


def _load_snapshot(
    *,
    home: Path,
    uid: int,
    coffee_pid: int | None,
    run: Run | None,
) -> AgentSnapshot:
    home = home.expanduser()
    plist_path = agent_plist_path(home)
    log_path = service_log_path(home)
    installed = plist_path.is_file()
    enabled = _enabled_override(uid, run=run)
    loaded, service_pid, service_running = _service_runtime(uid, run=run)
    running = coffee_pid is not None or service_running
    main_pid = coffee_pid if coffee_pid is not None else (service_pid if service_running else None)
    started_at = _pid_started_at(main_pid, run=run) if main_pid is not None else None
    tail_path = choose_log(log_path, background_log_path(home))
    return AgentSnapshot(
        home=home,
        uid=uid,
        plist_path=plist_path,
        service_log_path=log_path,
        installed=installed,
        enabled=enabled,
        loaded=loaded,
        running=running,
        main_pid=main_pid,
        started_at=started_at,
        tail_path=tail_path,
    )


def _enabled_override(uid: int, *, run: Run | None) -> bool | None:
    """True when the next login may start the agent. None if the list cannot be read."""
    code, text = probe(["launchctl", "print-disabled", gui_domain(uid)], run=run)
    if code != 0:
        return None
    found: dict[str, str] = {}
    for label, state in _DISABLED_RE.findall(text):
        found[label] = state.lower()
    state = found.get(LABEL)
    if state is None:
        return True
    # ``true`` is the disabled flag in older print-disabled output.
    if state in {"disabled", "true"}:
        return False
    return True


def _service_runtime(uid: int, *, run: Run | None) -> tuple[bool, int | None, bool]:
    """Return loaded, pid, and whether launchd says the job is running."""
    code, text = probe(["launchctl", "print", service_target(uid)], run=run)
    if code != 0:
        return False, None, False
    state_match = _STATE_RE.search(text)
    pid_match = _PID_RE.search(text)
    state = state_match.group(1) if state_match else ""
    pid = int(pid_match.group(1)) if pid_match else None
    return True, pid, state == "running"


def _pid_started_at(pid: int, *, run: Run | None) -> datetime | None:
    code, text = probe(["ps", "-p", str(pid), "-o", "lstart="], run=run)
    if code != 0:
        return None
    return parse_lstart(text)


def parse_lstart(text: str) -> datetime | None:
    """Parse macOS ``ps -o lstart`` (``Thu Dec 3 09:00:00 2026``)."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    try:
        return datetime.strptime(cleaned, "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None


def choose_log(service_log: Path, background_log: Path) -> Path | None:
    """Return the log status should tail.

    The agent appends stdout and stderr to the service log. ``lf coffee -b``
    appends both to ``coffee.log``. The newer file is the latest run. Equal
    times keep the service log.
    """
    service_mtime = _mtime(service_log)
    background_mtime = _mtime(background_log)
    if service_mtime is None and background_mtime is None:
        return None
    if background_mtime is None:
        return service_log
    if service_mtime is not None and service_mtime >= background_mtime:
        return service_log
    return background_log


def _mtime(path: Path) -> float | None:
    try:
        if not path.is_file():
            return None
        return path.stat().st_mtime
    except OSError:
        return None


def log_tail(path: Path, *, limit: int = LOG_TAIL_LINES, max_bytes: int = 65536) -> list[str]:
    """Last ``limit`` lines. Only the end of a long file is read."""
    try:
        size = path.stat().st_size
        start = max(0, size - max_bytes)
        with path.open("rb") as handle:
            handle.seek(start)
            raw = handle.read()
    except OSError:
        return []
    lines = raw.decode("utf-8", errors="replace").splitlines()
    # A mid-file seek begins inside a line. Drop that fragment.
    if start > 0 and lines:
        lines = lines[1:]
    if limit <= 0:
        return []
    return lines[-limit:]


def format_ago(now: datetime, started_at: datetime) -> str:
    seconds = int((now - started_at).total_seconds())
    if seconds < 0:
        seconds = 0
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        unit = "day" if days == 1 else "days"
        if hours:
            return f"{days} {unit} {hours}h ago"
        return f"{days} {unit} ago"
    if hours:
        if minutes:
            return f"{hours}h {minutes}min ago"
        return f"{hours}h ago"
    if minutes:
        return f"{minutes}min ago"
    return f"{secs}s ago"


def format_status_header(snapshot: AgentSnapshot, *, now: datetime) -> str:
    """systemctl-style block. The hold report and the log tail are separate."""
    lines = [f"● {LABEL} - {DESCRIPTION}"]
    lines.append(_row("Loaded:", _loaded_value(snapshot)))
    lines.append(_row("Active:", _active_value(snapshot, now=now)))
    if snapshot.main_pid is not None:
        lines.append(_row("Main PID:", str(snapshot.main_pid)))
    log_path = snapshot.tail_path or snapshot.service_log_path
    lines.append(_row("Log:", str(log_path)))
    return "\n".join(lines)


def _row(label: str, value: str) -> str:
    return f"{label:>{_LABEL_WIDTH}} {value}"


def _loaded_value(snapshot: AgentSnapshot) -> str:
    if not snapshot.installed:
        return "not-found"
    if snapshot.enabled is True:
        state = "enabled"
    elif snapshot.enabled is False:
        state = "disabled"
    else:
        state = "unknown"
    return f"loaded ({snapshot.plist_path}; {state})"


def _active_value(snapshot: AgentSnapshot, *, now: datetime) -> str:
    if not snapshot.running:
        return "inactive (dead)"
    text = "active (running)"
    if snapshot.started_at is None:
        return text
    stamp = snapshot.started_at.strftime(_STAMP_FORMAT)
    return f"{text} since {stamp}; {format_ago(now, snapshot.started_at)}"


def _start_refusal(snapshot: AgentSnapshot, *, amphetamine_ready: bool) -> ServicePlan | None:
    """Why start must not load the job. None when the checks passed.

    Order: Amphetamine, then the plist, then the enabled bit. A later check
    must not run launchctl, or a missing checkbox would restart every
    ThrottleInterval asking for a password the agent cannot type.
    """
    if not amphetamine_ready:
        return _refuse(NOT_READY_MESSAGE)
    if not snapshot.installed:
        return _refuse(NOT_INSTALLED_MESSAGE)
    if snapshot.enabled is False:
        return _refuse(DISABLED_MESSAGE)
    return None


def plan_enable(
    snapshot: AgentSnapshot,
    *,
    lf_path: Path | None,
    amphetamine_ready: bool,
) -> ServicePlan:
    """Install the plist and arm the next login. Does not start coffee."""
    if lf_path is None:
        return _refuse(MISSING_LF_MESSAGE)
    messages = [
        f"Login agent installed: {snapshot.plist_path}",
        "It will start on the next graphical login.",
    ]
    if snapshot.loaded:
        messages.append(
            "This login is still running the previous agent. "
            "`lf coffee restart` picks up the new file."
        )
    if not amphetamine_ready:
        messages.append(NOT_READY_MESSAGE)
    payload = build_agent_plist(lf_path, snapshot.home)
    return _ok(
        tuple(messages),
        calls=(("launchctl", "enable", service_target(snapshot.uid)),),
        plist=payload,
        plist_path=snapshot.plist_path,
    )


def plan_disable(snapshot: AgentSnapshot) -> ServicePlan:
    """Disarm the next login. Does not stop the current session or delete the plist."""
    if not snapshot.installed:
        return _ok(("Login agent is not installed.",))
    messages = ["Login agent disabled. The next login will not start coffee."]
    if snapshot.running:
        messages.append("This session keeps running until `lf coffee stop`.")
    return _ok(
        tuple(messages),
        calls=(("launchctl", "disable", service_target(snapshot.uid)),),
    )


def plan_start(snapshot: AgentSnapshot, *, amphetamine_ready: bool) -> ServicePlan:
    """Start the agent now. Does not change whether the next login starts it.

    A held lock means coffee is already the sleep holder. kickstart would
    fight that lock and the new process would exit 1, which launchd would
    treat as a failure.
    """
    refused = _start_refusal(snapshot, amphetamine_ready=amphetamine_ready)
    if refused is not None:
        return refused
    if snapshot.running:
        pid = snapshot.main_pid
        if pid is None:
            return _ok(("coffee is already running.",))
        return _ok((f"coffee is already running (pid {pid}).",))
    if snapshot.loaded:
        calls = (("launchctl", "kickstart", "-p", service_target(snapshot.uid)),)
    else:
        calls = (("launchctl", "bootstrap", gui_domain(snapshot.uid), str(snapshot.plist_path)),)
    return _ok(("Started the login agent.",), calls=calls)


def plan_restart(snapshot: AgentSnapshot, *, amphetamine_ready: bool) -> ServicePlan:
    """Stop, then start. A failed check does not send SIGTERM.

    The check matches ``start``. Only after it passes does the caller stop
    the current pid and launch again. ``kickstart -k`` is not used; it kills
    hard and races the sleep-hold restore.
    """
    refused = _start_refusal(snapshot, amphetamine_ready=amphetamine_ready)
    if refused is not None:
        return refused
    if snapshot.loaded:
        calls = (("launchctl", "kickstart", "-p", service_target(snapshot.uid)),)
    else:
        calls = (("launchctl", "bootstrap", gui_domain(snapshot.uid), str(snapshot.plist_path)),)
    return _ok(("Started the login agent.",), calls=calls, stop_first=snapshot.running)


def _refuse(message: str) -> ServicePlan:
    return ServicePlan(
        messages=(message,),
        plist=None,
        plist_path=None,
        calls=(),
        stop_first=False,
        exit_code=1,
    )


def _ok(
    messages: tuple[str, ...],
    calls: tuple[tuple[str, ...], ...] = (),
    *,
    plist: dict[str, Any] | None = None,
    plist_path: Path | None = None,
    stop_first: bool = False,
) -> ServicePlan:
    return ServicePlan(
        messages=messages,
        plist=plist,
        plist_path=plist_path,
        calls=calls,
        stop_first=stop_first,
        exit_code=0,
    )
