"""Local history of completed copyright cancellations and reachouts."""

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import unicodedata
from uuid import uuid4

from process_locks import exclusive_process_lock
from runtime_paths import write_json_atomically


HISTORY_FILENAME = "copyright_data.json"
COPYRIGHT_CANCEL = "copyright_cancel"
COPYRIGHT_REACHOUT = "copyright_reachout"
TRACKED_WORKFLOWS = frozenset({COPYRIGHT_CANCEL, COPYRIGHT_REACHOUT})
KNOWN_ALIASES = {
    "disney": ("disney", "disney world", "disney studios", "walt disney", "walt disney world", "walt disney studios"),
    "wwe": ("wwe", "w w e", "world wrestling entertainment"),
    "philadelphia-eagles": ("philadelphia eagles", "philly eagles"),
}


def _name_key(name):
    normalized = unicodedata.normalize("NFKC", name).casefold()
    normalized = normalized.replace("'", "").replace("’", "")
    return " ".join(re.findall(r"[^\W_]+", normalized))


def parse_names(reason):
    """Split the submitted reason while retaining each name's spelling."""
    names = [" ".join(part.split()) for part in str(reason or "").split(",")]
    if len(names) >= 3 and names[-1].startswith("and "):
        # Accept an Oxford comma from an older queued request.
        names[-1] = names[-1][4:]
    if not all(_name_key(name) for name in names):
        raise ValueError("Enter copyright names separated by commas, without empty entries.")
    return names


def format_reason(reason):
    """Format customer-facing copy without changing the saved request or receipt key."""
    try:
        names = list(dict.fromkeys(parse_names(reason)))
    except ValueError:
        # Existing queued requests accepted free text, including punctuation.
        return " ".join(str(reason or "").split())
    if len(names) < 3:
        return " and ".join(names)
    return f"{', '.join(names[:-1])}, and {names[-1]}"


def _is_typo(name, other):
    if (min(len(name), len(other)) < 5 or abs(len(name) - len(other)) > 1
            or name[0] != other[0] or name.count(" ") != other.count(" ")
            or re.findall(r"\d+", name) != re.findall(r"\d+", other)):
        return False
    start = next((i for i, (left, right) in enumerate(zip(name, other)) if left != right), min(len(name), len(other)))
    first, second = name[start:], other[start:]
    if len(first) > len(second):
        return first[1:] == second
    if len(second) > len(first):
        return first == second[1:]
    return bool(first and (first[1:] == second[1:] or (first[:2] == second[:2][::-1] and first[2:] == second[2:])))


def _initials(key):
    words = key.split()
    return "".join(word[0] for word in words) if 3 <= len(words) <= 6 else ""


def _assign_group(key, assignments, abbreviations):
    for family, aliases in KNOWN_ALIASES.items():
        if key in aliases:
            groups = {assignments[alias] for alias in aliases if alias in assignments}
            return next(iter(groups)) if len(groups) == 1 else family
    nearby = {group for alias, group in assignments.items() if _is_typo(key, alias)}
    for family, aliases in KNOWN_ALIASES.items():
        if any(_is_typo(key, alias) for alias in aliases):
            nearby.update({assignments[alias] for alias in aliases if alias in assignments} or {family})
    if key in abbreviations:
        nearby.update(group for alias, group in assignments.items() if _initials(alias) == key)
    else:
        initials = _initials(key)
        if initials in abbreviations and not any(_initials(alias) == initials for alias in assignments):
            nearby.add(assignments[initials])
    return next(iter(nearby)) if len(nearby) == 1 else uuid4().hex


def _read_history(path):
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "runs": [], "assignments": {}, "abbreviations": []}
    if (not isinstance(history, dict) or history.get("version") != 1
            or not isinstance(history.get("runs"), list) or not isinstance(history.get("assignments"), dict)
            or not isinstance(history.get("abbreviations"), list)
            or not all(isinstance(key, str) for key in history["abbreviations"])
            or not all(isinstance(group, str) for group in history["assignments"].values())):
        raise ValueError("Invalid Copyright Data format")
    return history


def _history_lock(path):
    return exclusive_process_lock(path.with_suffix(".lock"), timeout=5, timeout_message="Copyright Data is busy. Try again shortly.")


def record_run(state_dir, order_id, method, reason):
    """Record one successful live run independently of the queue's history."""
    try:
        names = parse_names(reason)
    except ValueError:
        # Preserve a legacy free-text reason when it cannot be split safely.
        names = [" ".join(str(reason or "").split())]
    if not all(_name_key(name) for name in names):
        raise ValueError("Copyright Data requires a name")
    run = {
        "order_id": order_id, "method": method, "input": reason, "names": names,
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    path = Path(state_dir) / HISTORY_FILENAME
    with _history_lock(path):
        history = _read_history(path)
        assignments = history["assignments"]
        abbreviations = set(history["abbreviations"]) & assignments.keys()
        for name in names:
            key = _name_key(name)
            if re.fullmatch(r"[A-Z]{3,6}", name):
                abbreviations.add(key)
            if key not in assignments:
                assignments[key] = _assign_group(key, assignments, abbreviations)
        history["abbreviations"] = sorted(abbreviations)
        history["runs"].append(run)
        write_json_atomically(path, history)


def _most_common(labels):
    return min(labels, key=lambda name: (-labels[name], name.casefold(), name))


def load_groups(state_dir):
    """Group each run once per matching copyright and show the prevalent labels."""
    history = _read_history(Path(state_dir) / HISTORY_FILENAME)
    groups = {}
    for run in sorted(history["runs"], key=lambda run: run["completed_at"], reverse=True):
        by_group = {}
        for name in dict.fromkeys(run["names"]):
            key = _name_key(name)
            group_id = history["assignments"][key]
            group = groups.setdefault(group_id, {"runs": [], "labels": Counter(), "variants": {}})
            group["labels"][name] += 1
            group["variants"].setdefault(key, Counter())[name] += 1
            by_group.setdefault(group_id, []).append(name)
        for group_id, names in by_group.items():
            entry = {**run, "names": names}
            groups[group_id]["runs"].append(entry)
    return [
        {"id": group_id, "name": _most_common(group["labels"]), "runs": group["runs"],
         "variants": [{"key": key, "name": _most_common(labels)} for key, labels in group["variants"].items()]}
        for group_id, group in groups.items()
    ]


def move_variants(state_dir, source, variants, destination):
    """Move saved spellings together, preserving the original inputs and timestamps."""
    if (not isinstance(source, str)
            or (variants is not None and (not isinstance(variants, list) or not all(isinstance(key, str) for key in variants)))
            or (destination is not None and (not isinstance(destination, str) or source == destination))):
        raise ValueError("Choose the names to move and a different copyright group.")
    path = Path(state_dir) / HISTORY_FILENAME
    with _history_lock(path):
        history = _read_history(path)
        assignments = history["assignments"]
        source_keys = {key for key, group in assignments.items() if group == source}
        selected = source_keys if variants is None else set(variants)
        if not selected or not selected <= source_keys or (destination is not None and destination not in assignments.values()):
            raise ValueError("These groups changed. Refresh Copyright Data before trying again.")
        if destination is None and selected == source_keys:
            raise ValueError("To split a group, choose a variation to move.")
        target = destination or uuid4().hex
        for key in selected:
            assignments[key] = target
        write_json_atomically(path, history)
