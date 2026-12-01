"""Resolve the Codex executable used by the toolkit's entry points."""

import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, TextIO

DESKTOP_BUNDLE_ID = "com.openai.codex"
RECEIPT_LOG_ENV = "CODEX_KIT_RECEIPT_LOG"
AUTO_ASSIGN_ENV = "CODEX_WORKER_AUTO_ASSIGN_PROJECT"
FALLBACK_PROJECT_ENV = "CODEX_WORKER_FALLBACK_PROJECT"
REVEAL_ENV_MAP = {
    "auto": "auto",
    "always": "always",
    "1": "always",
    "true": "always",
    "yes": "always",
    "never": "never",
    "0": "never",
    "false": "never",
    "no": "never",
}


def resolve_task_id(task_id_arg: Optional[str]) -> Optional[str]:
    """Return a validated task ID or generate a short default."""
    if task_id_arg is None:
        return f"t-{uuid.uuid4().hex[:8]}"
    cleaned = task_id_arg.strip()
    if not cleaned:
        print("Error: --task-id must be non-empty.", file=sys.stderr)
        return None
    return cleaned


def receipt_log_requested(receipt_arg: Optional[str]) -> bool:
    """Return True when the caller explicitly configured a receipt log path."""
    if receipt_arg is not None:
        return True
    env_val = os.environ.get(RECEIPT_LOG_ENV)
    return bool(env_val is not None and env_val.strip())


def resolve_receipt_log(receipt_arg: Optional[str]) -> Optional[Path]:
    """Resolve an opt-in regular file path relative to the caller's working directory."""
    if receipt_arg is not None:
        source = "--receipt-log"
        raw_path = receipt_arg
    else:
        source = RECEIPT_LOG_ENV
        env_val = os.environ.get(RECEIPT_LOG_ENV)
        if env_val is None or not env_val.strip():
            return None
        raw_path = env_val

    if not raw_path.strip():
        print(f"Error: {source} must name a non-empty file path.", file=sys.stderr)
        return None

    try:
        path = Path(raw_path.strip()).expanduser().absolute()
    except (KeyError, RuntimeError) as exc:
        print(f"Error: invalid {source} path: {exc}", file=sys.stderr)
        return None
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            print(f"Error: {source} must name a regular file, not a directory or special file: {path}", file=sys.stderr)
            return None
    except FileNotFoundError:
        pass
    except OSError:
        # Leave filesystem access failures to the best-effort append.
        pass
    return path


def append_task_receipt(log_path: Optional[Path], record: dict[str, Any]) -> None:
    """Append one UTF-8 JSONL record (0600 on create) without affecting the task result."""
    if log_path is None:
        return
    fd: Optional[int] = None
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(log_path, flags, 0o600)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"refusing to write receipt to non-regular file: {log_path}")
        summary = (record.get("summary") or "").splitlines()
        row = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            **record,
            "summary": summary[0][:240] if summary else "",
        }
        payload = json.dumps(row, ensure_ascii=False) + "\n"
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            fd = None
            stream.write(payload)
    except (OSError, TypeError, ValueError) as exc:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        print(f"Warning: could not append task receipt to {log_path}: {exc}", file=sys.stderr)


def resolve_target_dir(
    cd_arg: Optional[str],
    default_env_var: Optional[str] = None,
) -> Optional[Path]:
    """Resolve and validate the target working directory for a Codex command."""
    from_env = False
    if cd_arg is not None:
        if not cd_arg.strip():
            print("Error: -C/--cd must name a non-empty directory path.", file=sys.stderr)
            return None
        raw_dir = cd_arg
    elif default_env_var:
        env_val = os.environ.get(default_env_var)
        if env_val is not None and env_val.strip():
            raw_dir = env_val.strip()
            from_env = True
        else:
            raw_dir = "."
    else:
        raw_dir = "."

    target_dir = Path(raw_dir).expanduser().resolve()
    if not target_dir.is_dir():
        source = f"{default_env_var} " if from_env else ""
        print(f"Error: {source}working directory does not exist: {target_dir}", file=sys.stderr)
        return None
    return target_dir


def resolve_codex(target_dir: Path) -> Optional[str]:
    override = os.environ.get("CODEX_BIN")
    if override is not None:
        path = Path(override)
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
        print("Error: CODEX_BIN must name an executable file by absolute path.", file=sys.stderr)
        return None

    # The Codex child runs in target_dir; resolve relative PATH entries there too.
    search_path = os.pathsep.join(
        str(target_dir / entry) for entry in os.get_exec_path()
    )
    path = shutil.which("codex", path=search_path)
    if path:
        return path
    print("Error: codex was not found on PATH. Install Codex CLI or set CODEX_BIN.", file=sys.stderr)
    return None


def report_launch_error(codex_bin: str, error: OSError) -> None:
    print(f"Error: could not launch Codex CLI {codex_bin}: {error.strerror or error}", file=sys.stderr)


def report_config_error(codex_bin: str, *messages: str) -> None:
    if not any(
        "failed to load configuration" in message.lower() or "unknown variant" in message.lower()
        for message in messages
    ):
        return

    version = ""
    try:
        result = subprocess.run(
            [codex_bin, "--version"], capture_output=True, text=True, errors="replace",
            timeout=2, check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            version = f" ({result.stdout.strip().splitlines()[0]})"
    except (OSError, subprocess.TimeoutExpired):
        pass

    print(
        f"Codex CLI: {codex_bin}{version}. "
        "Use a CLI compatible with the current configuration via CODEX_BIN or PATH.",
        file=sys.stderr,
    )


class StderrTail:
    """Continuously drain a CLI pipe while keeping just the last 64 KiB."""

    LIMIT = 64 * 1024

    def __init__(self, stream: TextIO) -> None:
        self._tail = bytearray()
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._drain, args=(stream,), daemon=True)
        self._reader.start()

    def _drain(self, stream: TextIO) -> None:
        with stream:
            try:
                while chunk := os.read(stream.fileno(), 8192):
                    with self._lock:
                        self._tail.extend(chunk)
                        del self._tail[:-self.LIMIT]
            except OSError:
                pass

    def finish(self) -> str:
        # The caller has already reaped the child. A descendant retaining the
        # pipe must not prevent returning diagnostics.
        self._reader.join(timeout=2)
        with self._lock:
            return self._tail.decode("utf-8", errors="replace")


def report_writer_lock_error(*messages: str) -> None:
    if not any("already has an active writer" in message.lower() for message in messages):
        return
    print(
        "Hint: This session is currently locked by another Codex process (usually Codex Desktop "
        "if the thread was opened there). Continue in Codex Desktop, start a new codex-worker "
        "session without --resume, or restart Codex Desktop to release the lock.",
        file=sys.stderr,
    )


def resolve_reveal_mode(reveal_flag: Optional[bool]) -> Optional[str]:
    if reveal_flag is True:
        return "always"
    if reveal_flag is False:
        return "never"

    raw = os.environ.get("CODEX_WORKER_REVEAL")
    if raw is None or not raw.strip():
        return "never"
    mapped = REVEAL_ENV_MAP.get(raw.strip().lower())
    if mapped is not None:
        return mapped
    print(
        "Error: CODEX_WORKER_REVEAL must be one of never, auto, always (or 0/1/false/true).",
        file=sys.stderr,
    )
    return None


def reveal_in_desktop_app(thread_id: Optional[str], mode: str, platform: Optional[str] = None) -> bool:
    """Refresh an already-running macOS Codex Desktop window via official deep link.

    Must be called only after the worker's app-server process has exited so the
    per-thread writer lock has been released. Never cold-launches Codex Desktop,
    never steals window focus (`open -g`), and in `auto` mode avoids switching
    away from an actively focused Codex Desktop window.
    """
    if mode == "never" or not thread_id:
        return False
    if (platform or sys.platform) != "darwin":
        return False

    try:
        canonical_id = str(uuid.UUID(thread_id))
    except ValueError:
        return False

    lsappinfo_bin = shutil.which("lsappinfo")
    open_bin = shutil.which("open")
    if not lsappinfo_bin or not open_bin:
        return False

    try:
        info = subprocess.run(
            [lsappinfo_bin, "info", "-only", "bundleid", "-app", DESKTOP_BUNDLE_ID],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False

    output = info.stdout or ""
    if f'bundleID="{DESKTOP_BUNDLE_ID}"' not in output:
        return False
    if mode == "auto" and "(in front)" in output:
        return False

    try:
        proc = subprocess.run(
            [open_bin, "-g", "-b", DESKTOP_BUNDLE_ID, f"codex://threads/{canonical_id}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def resolve_codex_home() -> Path:
    raw = os.environ.get("CODEX_HOME")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser()
    return Path.home() / ".codex"


def _norm_path(raw: str) -> str:
    return os.path.normpath(os.path.expanduser(raw)).rstrip("/") or "/"


def _is_subpath(child: str, parent: str) -> bool:
    if parent == "/":
        return child.startswith("/")
    return child == parent or child.startswith(parent + "/")


def match_local_project(
    target_dir: str | Path,
    local_projects: dict[str, Any],
    fallback_dir: Optional[str] = None,
    fallback_project: Optional[str] = None,
) -> Optional[tuple[str, str]]:
    """Match a thread cwd to a Codex Desktop local project.

    Priority:
    1. Exact match on a project's primary root (rootPaths[0]).
    2. Exact match on a project's secondary root (rootPaths[1:]).
    3. Longest parent-prefix match on a primary root (rootPaths[0]).
    4. Longest parent-prefix match on a secondary root (rootPaths[1:]).
    5. Fallback project (explicit fallback_project by name/id/root, then fallback_dir).
    """
    norm_target = _norm_path(str(target_dir))
    primary_prefix: list[tuple[int, str, str]] = []
    secondary_exact: list[tuple[str, str]] = []
    secondary_prefix: list[tuple[int, str, str]] = []

    for pid, proj in local_projects.items():
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or pid)
        roots = proj.get("rootPaths")
        if not isinstance(roots, list) or not roots:
            continue
        norm_roots = [_norm_path(r) for r in roots if isinstance(r, str) and r.strip()]
        if not norm_roots:
            continue

        primary = norm_roots[0]
        if norm_target == primary:
            return (pid, name)
        if _is_subpath(norm_target, primary):
            primary_prefix.append((len(primary), pid, name))

        for sec in norm_roots[1:]:
            if norm_target == sec:
                secondary_exact.append((pid, name))
            elif _is_subpath(norm_target, sec):
                secondary_prefix.append((len(sec), pid, name))

    if secondary_exact:
        return secondary_exact[0]
    if primary_prefix:
        primary_prefix.sort(key=lambda item: item[0], reverse=True)
        _, pid, name = primary_prefix[0]
        return (pid, name)
    if secondary_prefix:
        secondary_prefix.sort(key=lambda item: item[0], reverse=True)
        _, pid, name = secondary_prefix[0]
        return (pid, name)

    # Fallback 1: explicit fallback_project (project name, id, or primary root path).
    if fallback_project and fallback_project.strip():
        want = fallback_project.strip()
        norm_want = _norm_path(want)
        for pid, proj in local_projects.items():
            if not isinstance(proj, dict):
                continue
            name = str(proj.get("name") or pid)
            if pid == want or name.strip() == want:
                return (pid, name)
            roots = proj.get("rootPaths")
            if isinstance(roots, list) and roots and isinstance(roots[0], str):
                if _norm_path(roots[0]) == norm_want:
                    return (pid, name)

    # Fallback 2: project whose primary root matches fallback_dir (e.g. CODEX_WORKER_DEFAULT_DIR).
    if fallback_dir and fallback_dir.strip():
        norm_fb = _norm_path(fallback_dir.strip())
        for pid, proj in local_projects.items():
            if not isinstance(proj, dict):
                continue
            roots = proj.get("rootPaths")
            if isinstance(roots, list) and roots and isinstance(roots[0], str):
                if _norm_path(roots[0]) == norm_fb:
                    return (pid, str(proj.get("name") or pid))

    return None


def _read_global_setting(cur: sqlite3.Cursor, key: str, default: Any) -> Any:
    row = cur.execute(
        "SELECT value FROM settings WHERE scope = 'global' AND key = ?",
        (key,),
    ).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return default


def _write_global_setting(cur: sqlite3.Cursor, key: str, value: Any) -> None:
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    cur.execute(
        "INSERT INTO settings (scope, key, value) VALUES ('global', ?, ?) "
        "ON CONFLICT(scope, key) DO UPDATE SET value = excluded.value",
        (key, payload),
    )


def assign_threads_to_projects(
    thread_cwd_pairs: list[tuple[str, str]],
    *,
    codex_home: Optional[Path] = None,
    dry_run: bool = False,
    backup: bool = False,
    fallback_dir: Optional[str] = None,
    fallback_project: Optional[str] = None,
) -> tuple[list[dict[str, str]], Optional[Path]]:
    """Assign unassigned Codex threads to Desktop projects in .codex-global-state.sqlite."""
    home = codex_home or resolve_codex_home()
    db_path = home / ".codex-global-state.sqlite"
    if not db_path.is_file():
        return ([], None)

    fb_dir = fallback_dir if fallback_dir is not None else os.environ.get("CODEX_WORKER_DEFAULT_DIR")
    fb_proj = fallback_project if fallback_project is not None else os.environ.get(FALLBACK_PROJECT_ENV)

    backup_path: Optional[Path] = None
    changes: list[dict[str, str]] = []

    if dry_run:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    else:
        con = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)

    in_tx = False
    try:
        cur = con.cursor()
        # Check if backup is needed before starting a write transaction (SQLite
        # cannot run con.backup() while the source connection holds an active tx).
        if not dry_run and backup:
            preview_projects = _read_global_setting(cur, "local-projects", {})
            preview_assignments = _read_global_setting(cur, "thread-project-assignments", {})
            if isinstance(preview_projects, dict) and preview_projects:
                if not isinstance(preview_assignments, dict):
                    preview_assignments = {}
                needs_write = any(
                    tid and tid not in preview_assignments
                    and match_local_project(cwd, preview_projects, fallback_dir=fb_dir, fallback_project=fb_proj) is not None
                    for tid, cwd in thread_cwd_pairs
                )
                if needs_write:
                    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                    backup_path = home / f".codex-global-state.sqlite.bak-{ts}"
                    dst = sqlite3.connect(str(backup_path))
                    try:
                        con.backup(dst)
                    finally:
                        dst.close()

        if not dry_run:
            cur.execute("BEGIN IMMEDIATE")
            in_tx = True

        local_projects = _read_global_setting(cur, "local-projects", {})
        if not isinstance(local_projects, dict) or not local_projects:
            if in_tx:
                cur.execute("ROLLBACK")
                in_tx = False
            return ([], None)

        assignments = _read_global_setting(cur, "thread-project-assignments", {})
        if not isinstance(assignments, dict):
            assignments = {}
        host_ids = _read_global_setting(cur, "thread-project-membership-host-ids", {})
        if not isinstance(host_ids, dict):
            host_ids = {}
        projectless = _read_global_setting(cur, "projectless-thread-ids", [])
        if not isinstance(projectless, list):
            projectless = []
        projectless_set = set(projectless)

        projectless_changed = False
        for thread_id, cwd in thread_cwd_pairs:
            if not thread_id or thread_id in assignments:
                continue
            matched = match_local_project(
                cwd,
                local_projects,
                fallback_dir=fb_dir,
                fallback_project=fb_proj,
            )
            if not matched:
                continue
            project_id, project_name = matched
            assignments[thread_id] = {"projectKind": "local", "projectId": project_id}
            host_ids.setdefault(thread_id, "local")
            if thread_id in projectless_set:
                projectless_set.remove(thread_id)
                projectless_changed = True
            changes.append({
                "thread_id": thread_id,
                "cwd": cwd,
                "project_id": project_id,
                "project_name": project_name,
            })

        if dry_run or not changes:
            if in_tx:
                cur.execute("ROLLBACK")
                in_tx = False
            return (changes, None)

        _write_global_setting(cur, "thread-project-assignments", assignments)
        _write_global_setting(cur, "thread-project-membership-host-ids", host_ids)
        if projectless_changed:
            new_projectless = [tid for tid in projectless if tid in projectless_set]
            _write_global_setting(cur, "projectless-thread-ids", new_projectless)
        cur.execute("COMMIT")
        in_tx = False
        return (changes, backup_path)
    except Exception:
        if in_tx:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise
    finally:
        con.close()


def assign_thread_project_best_effort(
    thread_id: Optional[str],
    target_dir: Path,
) -> Optional[str]:
    """Best-effort assign a newly created codex-worker thread to a Codex Desktop project."""
    if not thread_id:
        return None
    raw_flag = os.environ.get(AUTO_ASSIGN_ENV)
    if raw_flag is not None and raw_flag.strip().lower() in ("0", "false", "no", "off"):
        return None
    try:
        changes, _ = assign_threads_to_projects([(thread_id, str(target_dir))])
        if changes:
            return changes[0]["project_name"]
    except Exception as exc:
        print(f"Warning: could not assign thread to Codex Desktop project: {exc}", file=sys.stderr)
    return None


def sync_unassigned_worker_threads(
    *,
    codex_home: Optional[Path] = None,
    dry_run: bool = False,
) -> tuple[list[dict[str, str]], Optional[Path]]:
    """Find all active unassigned codex-worker threads and assign them to Desktop projects."""
    home = codex_home or resolve_codex_home()
    state_db = home / "state_5.sqlite"
    if not state_db.is_file():
        return ([], None)

    con = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=5.0)
    try:
        rows = con.execute(
            "SELECT id, cwd, substr(replace(title, char(10), ' '), 1, 48) "
            "FROM threads "
            "WHERE archived = 0 AND source = 'vscode' AND originator = 'codex-worker' "
            "ORDER BY updated_at DESC"
        ).fetchall()
    finally:
        con.close()

    titles = {r[0]: r[2] for r in rows}
    pairs = [(r[0], r[1]) for r in rows]
    changes, backup_path = assign_threads_to_projects(
        pairs,
        codex_home=home,
        dry_run=dry_run,
        backup=not dry_run,
    )
    for item in changes:
        item["title"] = titles.get(item["thread_id"], "")
    return (changes, backup_path)
