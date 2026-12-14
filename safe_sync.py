"""Conservative Git synchronization used by Windows and macOS launchers."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from version_state import get_git_version_state, git_noninteractive_options


_GIT_CREATION_FLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
)

_SAFE_UNTRACKED_SOURCE_ROOTS = (
    "workers/",
    "tests/",
    "routes/",
    "static/",
    "docs/",
    "crm-order-dark-mode-extension/",
)
_SAFE_UNTRACKED_SOURCE_PATHS = {
    "queue_order_work.py",
    "process_locks.py",
    "shipping_bypasser_product_color_mappings.json",
}
_SAFE_UNTRACKED_SOURCE_EXTENSIONS = {
    ".bat",
    ".cmd",
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".mjs",
    ".ps1",
    ".py",
    ".sh",
    ".toml",
    ".ts",
    ".txt",
    ".vbs",
    ".yaml",
    ".yml",
}
_SENSITIVE_UNTRACKED_NAME_MARKERS = (
    ".env",
    "credential",
    "password",
    "private",
    "secret",
    "session",
    "token",
)


def _git_process_options():
    if not _GIT_CREATION_FLAGS:
        return {}
    return {"creationflags": _GIT_CREATION_FLAGS}


def _write_status(message):
    stream = getattr(sys, "stdout", None)
    if stream is None:
        return
    try:
        print(message, file=stream)
    except (AttributeError, OSError):
        pass


def _run(repo_dir, *args, timeout=120, unattended=False):
    result = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        timeout=timeout,
        **_git_process_options(),
        **(git_noninteractive_options() if unattended else {}),
    )
    detail = (result.stdout or result.stderr or "").strip()
    return result.returncode, detail


def _status_rows(status_detail):
    """Parse both newline and NUL-delimited porcelain-v1 output."""
    rows = []
    for chunk in str(status_detail or "").split("\0"):
        rows.extend(row for row in chunk.splitlines() if row.strip())
    return rows


def _safe_untracked_source_path(path):
    """Allow new source files in known app folders, never local secrets/state."""
    normalized = str(path or "").strip().replace("\\", "/").lstrip("./")
    lowered = normalized.lower()
    if not normalized or normalized.startswith("/") or ":" in normalized:
        return False
    if (
        lowered not in _SAFE_UNTRACKED_SOURCE_PATHS
        and not any(lowered.startswith(root) for root in _SAFE_UNTRACKED_SOURCE_ROOTS)
    ):
        return False
    basename = lowered.rsplit("/", 1)[-1]
    if any(marker in basename for marker in _SENSITIVE_UNTRACKED_NAME_MARKERS):
        return False
    return os.path.splitext(basename)[1] in _SAFE_UNTRACKED_SOURCE_EXTENSIONS


def sync_repository(repo_dir, *, fetch=True):
    repo_dir = os.path.abspath(repo_dir)
    before = get_git_version_state(repo_dir)
    if not before.get("available"):
        return {"success": False, "updated": False, "blocked": True, "message": before.get("error") or "Git is unavailable.", "state": before}
    if before.get("dirty"):
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Safe Sync refused because this computer has uncommitted changes.",
            "state": before,
        }

    if fetch:
        code, detail = _run(repo_dir, "fetch", "origin", "main")
        if code != 0:
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": f"Could not fetch origin/main: {detail}",
                "state": get_git_version_state(repo_dir),
            }

    state = get_git_version_state(repo_dir)
    relation = state.get("relation")
    if relation == "current":
        return {"success": True, "updated": False, "blocked": False, "message": "Already current with origin/main.", "state": state}
    if relation == "behind":
        code, detail = _run(repo_dir, "pull", "--ff-only", "origin", "main")
        after = get_git_version_state(repo_dir)
        if code == 0 and after.get("relation") == "current" and not after.get("dirty"):
            return {"success": True, "updated": True, "blocked": False, "message": detail or "Updated from origin/main.", "state": after}
        return {"success": False, "updated": False, "blocked": True, "message": detail or "Fast-forward pull failed.", "state": after}
    if relation == "ahead":
        message = "Safe Sync refused because local commits have not been pushed to origin/main."
    elif relation == "diverged":
        message = "Safe Sync refused because local and origin/main histories have diverged."
    else:
        message = "Safe Sync could not verify origin/main."
    return {"success": False, "updated": False, "blocked": True, "message": message, "state": state}


def publish_repository_update(repo_dir, *, commit_message="Update automation app", unattended=False):
    """Safely publish tracked local edits, synchronize main, and verify a clean tree."""
    repo_dir = os.path.abspath(repo_dir)
    before = get_git_version_state(repo_dir)
    if not before.get("available"):
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": before.get("error") or "Git is unavailable.",
            "state": before,
        }
    if str(before.get("branch") or "") != "main":
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Automatic Update only publishes from the main branch.",
            "state": before,
        }

    if unattended:
        code, git_dir = _run(repo_dir, "rev-parse", "--absolute-git-dir")
        operation_markers = (
            "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
            "rebase-apply", "sequencer", "BISECT_START",
        )
        if code != 0 or any(os.path.exists(os.path.join(git_dir, marker)) for marker in operation_markers):
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": "Check for an unfinished Git operation before publishing.",
                "state": before,
            }
        code, ignored_files = _run(repo_dir, "ls-files", "--cached", "--ignored", "--exclude-standard", "-z")
        if code != 0 or ignored_files:
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": "Review ignored files in the Git index before publishing.",
                "state": before,
            }

    code, status_detail = _run(
        repo_dir,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        "-z",
    )
    if code != 0:
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Could not inspect local changes." if unattended else f"Could not inspect local changes: {status_detail}",
            "state": before,
        }
    status_rows = _status_rows(status_detail)
    untracked_paths = [row[3:] for row in status_rows if row.startswith("?? ")]
    unsafe_untracked = [path for path in untracked_paths if not _safe_untracked_source_path(path)]
    if unsafe_untracked:
        preview = ", ".join(unsafe_untracked[:3])
        if len(unsafe_untracked) > 3:
            preview += f", and {len(unsafe_untracked) - 3} more"
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": (
                "Automatic Update found untracked files that require review: "
                f"{preview}. Add, ignore, or remove them before updating."
            ),
            "state": before,
        }
    conflict_codes = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
    if any(row[:2] in conflict_codes for row in status_rows):
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Automatic Update found unresolved Git conflicts.",
            "state": before,
        }

    code, detail = _run(repo_dir, "fetch", "origin", "main", unattended=unattended)
    if code != 0:
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Could not fetch origin/main." if unattended else f"Could not fetch origin/main: {detail}",
            "state": get_git_version_state(repo_dir),
        }
    refreshed = get_git_version_state(repo_dir)
    if unattended and (refreshed.get("branch") != "main" or refreshed.get("relation") not in {"current", "ahead"}):
        return {
            "success": False,
            "updated": False,
            "blocked": True,
            "message": "Review the local checkout against origin/main before publishing.",
            "state": refreshed,
        }

    if untracked_paths:
        code, detail = _run(repo_dir, "add", "--", *untracked_paths)
        if code != 0:
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": "Could not stage new application files." if unattended else f"Could not stage new application files: {detail}",
                "state": get_git_version_state(repo_dir),
            }

    committed = False
    if refreshed.get("dirty") or untracked_paths:
        code, detail = _run(repo_dir, "add", "--update", "--", ".")
        if code != 0:
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": "Could not stage tracked app changes." if unattended else f"Could not stage tracked app changes: {detail}",
                "state": get_git_version_state(repo_dir),
            }
        code, detail = _run(repo_dir, "commit", "-m", str(commit_message or "Update automation app"), unattended=unattended)
        if code != 0:
            return {
                "success": False,
                "updated": False,
                "blocked": True,
                "message": "Could not commit local app changes. Check the Git configuration and hooks." if unattended else f"Could not save local app changes: {detail}",
                "state": get_git_version_state(repo_dir),
            }
        committed = True

    state = get_git_version_state(repo_dir)
    relation = str(state.get("relation") or "unknown")
    if unattended and (state.get("branch") != "main" or state.get("dirty") or relation not in {"current", "ahead"}):
        return {
            "success": False,
            "updated": committed,
            "blocked": True,
            "message": "The checkout changed during the update. Review it before publishing.",
            "state": state,
        }
    if relation == "behind":
        code, detail = _run(repo_dir, "pull", "--ff-only", "origin", "main")
        if code != 0:
            return {
                "success": False,
                "updated": committed,
                "blocked": True,
                "message": f"Could not fast-forward from origin/main: {detail}",
                "state": get_git_version_state(repo_dir),
            }
    elif relation == "diverged":
        code, detail = _run(repo_dir, "rebase", "origin/main")
        if code != 0:
            _run(repo_dir, "rebase", "--abort")
            return {
                "success": False,
                "updated": True,
                "blocked": True,
                "message": f"Local changes were saved, but they conflict with origin/main: {detail}",
                "state": get_git_version_state(repo_dir),
            }

    if not unattended:
        state = get_git_version_state(repo_dir)
    if str(state.get("relation") or "") == "ahead":
        source = state["commit"] if unattended else "HEAD"
        code, detail = _run(repo_dir, "push", "origin", f"{source}:main", timeout=180, unattended=unattended)
        if code != 0:
            return {
                "success": False,
                "updated": True,
                "blocked": True,
                "message": (
                    "Could not push the saved local changes to origin/main. Check Git access and branch protection."
                    if unattended else f"Local changes were saved, but could not be pushed to origin/main: {detail}"
                ),
                "state": get_git_version_state(repo_dir),
            }

    final = get_git_version_state(repo_dir)
    if final.get("dirty") or str(final.get("relation") or "") != "current" or (unattended and final.get("branch") != "main"):
        return {
            "success": False,
            "updated": committed,
            "blocked": True,
            "message": "Automatic Update could not verify a clean checkout matching origin/main.",
            "state": final,
        }
    return {
        "success": True,
        "updated": bool(committed or before.get("relation") != "current"),
        "blocked": False,
        "message": "Local changes were saved and all computers can now sync from origin/main.",
        "state": final,
    }


def _start_server(repo_dir, block_reason=""):
    env = os.environ.copy()
    env["AUTOMATION_SAFE_SYNC_COMPLETED"] = "1"
    if block_reason:
        env["AUTOMATION_VERSION_BLOCK_REASON"] = block_reason
    else:
        env.pop("AUTOMATION_VERSION_BLOCK_REASON", None)
    python_executable = sys.executable
    server_path = os.path.join(repo_dir, "server.py")
    os.execve(python_executable, [python_executable, server_path], env)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Safely update and start Work Automation.")
    parser.add_argument("action", choices=("status", "sync", "start"), nargs="?", default="sync")
    parser.add_argument("--repo", default=os.path.dirname(os.path.abspath(__file__)))
    parser.add_argument("--no-fetch", action="store_true")
    options = parser.parse_args(argv)
    repo_dir = os.path.abspath(options.repo)
    if options.action == "status":
        _write_status(get_git_version_state(repo_dir))
        return 0
    result = sync_repository(repo_dir, fetch=not options.no_fetch)
    _write_status(result.get("message") or "Safe Sync finished.")
    if options.action == "start":
        _start_server(repo_dir, result.get("message") if result.get("blocked") else "")
    return 0 if result.get("success") else 2


if __name__ == "__main__":
    raise SystemExit(main())
