#!/usr/bin/env python3
"""Materialize a frozen plan, or roll back when installed as output/rollback.py."""
import argparse
import contextlib
import errno
import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path


def digest(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"not a regular file: {path}")
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def safe(root, relative):
    if root.is_symlink():
        raise ValueError(f"symlink root: {root}")
    path = Path(relative)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError(f"unsafe path: {relative!r}")
    for part in path.parts:
        root /= part
        if root.is_symlink():
            raise ValueError(f"symlink component: {root}")
    return root


def sync_folder(folder):
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(staged, path)
            sync_folder(path.parent)
        finally:
            staged.unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@contextlib.contextmanager
def locked(output):
    path = safe(output, "_index/.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if not path.stat().st_size:
                stream.write(b"\n")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


def stage_copy(source, staged, expected):
    staged.parent.mkdir(parents=True, exist_ok=True)
    with staged.open("xb") as output, source.open("rb") as input_file:
        shutil.copyfileobj(input_file, output, length=1024 * 1024)
        output.flush()
        os.fsync(output.fileno())
    shutil.copystat(source, staged)
    staged.chmod(stat.S_IMODE(staged.stat().st_mode) | stat.S_IWUSR)
    if digest(staged) != expected:
        raise ValueError("staged content failed SHA-256 verification")


def publish(staged, destination, remember=None):
    """Called under the output lock. Persist staging identity before a rename."""
    try:
        os.link(staged, destination)
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV}:
            raise
        if remember:
            remember(staged.stat())
        if os.path.lexists(destination):
            raise FileExistsError(f"destination appeared during publication: {destination}")
        os.replace(staged, destination)
    sync_folder(destination.parent)


def already_published(row, staged, destination):
    if not destination.exists():
        return False
    if staged.exists():
        return staged.samefile(destination)
    info = destination.lstat()
    return row.get("rename_identity") == [info.st_dev, info.st_ino]


def restore(source, destination, expected, original_mode):
    source.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".curator-restore-", dir=source.parent) as folder:
        staged = Path(folder) / "file"
        stage_copy(destination, staged, expected)
        if original_mode:
            staged.chmod(int(original_mode, 8))
        publish(staged, source)


def verify_writable_parent(path):
    parent = path.parent
    while not parent.exists():
        parent = parent.parent
    mode = parent.stat().st_mode
    if not stat.S_ISDIR(mode) or not os.access(parent, os.W_OK | os.X_OK) or (os.name != "nt" and not mode & 0o222):
        raise PermissionError(f"target directory is not writable: {parent}")


def rollback(output, dry_run):
    journal_path = safe(output, "_index/transactions.json")
    journal = load(journal_path)
    if str(output) != journal["output_root"]:
        raise ValueError("rollback output root differs from journal")
    root = Path(journal["input_root"])
    mode = journal["mode"]
    ready, issues = [], []
    for row in reversed(list(journal["operations"].values())):
        if row["state"] not in {"applied", "pending", "restoring"}:
            continue
        try:
            source = safe(root, row["source"])
            destination = safe(output, row["destination"])
            staged = destination.with_name(".curator-" + row["id"] + ".part")
            if staged.is_symlink():
                raise ValueError("staging path is a symlink")
            expected = row["sha256"]
            written = row["state"] in {"applied", "restoring"} or already_published(row, staged, destination)
            if source.exists() and digest(source) != expected:
                raise ValueError("source has changed")
            if not source.exists() and (mode == "copy" or not written):
                raise ValueError("source is missing")
            if written and destination.exists() and digest(destination) != expected:
                raise ValueError("destination hash differs")
            if written and not destination.exists() and not (row["state"] == "restoring" and source.exists()):
                raise ValueError("managed destination is missing")
            if written and destination.exists():
                verify_writable_parent(destination)
            if mode == "move" and not source.exists():
                verify_writable_parent(source)
            ready.append((row, source, destination, staged, written))
        except (OSError, ValueError) as exc:
            issues.append({"source": row["source"], "reason": str(exc)})
    if not dry_run and not issues:
        for row, source, destination, staged, written in ready:
            try:
                if written:
                    row["state"] = "restoring"
                    save(journal_path, journal)
                    if mode == "move" and not source.exists():
                        restore(source, destination, row["sha256"], row.get("original_mode"))
                    if digest(source) != row["sha256"]:
                        raise ValueError("restored source failed SHA-256 verification")
                    destination.unlink(missing_ok=True)
                    sync_folder(destination.parent)
                staged.unlink(missing_ok=True)
                row["state"] = "rolled_back"
                save(journal_path, journal)
            except (OSError, ValueError) as exc:
                issues.append({"source": row["source"], "reason": str(exc)})
                break
    status = "blocked" if issues else "verified" if dry_run else "rolled_back"
    return {"status": status, "dry_run": dry_run, "mode": mode, "checked_operations": len(ready), "issues": issues}


def rollback_main():
    parser = argparse.ArgumentParser(description="Verify or reverse library operations using the adjacent journal.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", action="store_true", help="verify hashes without applying rollback")
    parser.add_argument("--max-chars", type=int, default=3500, help="stdout JSON budget, 0 disables the cap")
    parser.add_argument("--summary", action="store_true", help="show at most the first 10 issues")
    args = parser.parse_args()
    output = Path(__file__).resolve().parent
    dry_run = args.dry_run or args.verify
    try:
        with locked(output):
            result = rollback(output, dry_run)
            if not dry_run:
                save(safe(output, "_index/rollback_receipt.json"), result)
        if args.summary:
            result = _cap_rollback_summary(result)
        print(_cap_rollback_json(result, args.max_chars))
        return 1 if result["issues"] else 0
    except (OSError, ValueError, KeyError) as exc:
        print(_cap_rollback_json({"status": "blocked", "error": str(exc)}, args.max_chars))
        return 1


def _cap_rollback_summary(result):
    issues = result.get("issues", [])
    if len(issues) <= 10:
        return result
    capped = dict(result)
    capped["issues"] = issues[:10]
    capped["issues_truncated"] = len(issues) - 10
    capped["total_issues"] = len(issues)
    return capped


def _cap_rollback_json(result, max_chars):
    """Bound rollback stdout to valid JSON without ever slicing serialized text."""
    text = json.dumps(result, ensure_ascii=False, sort_keys=True)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    capped = dict(result)
    issues = list(capped.get("issues", []))
    total = len(issues)
    while issues:
        issues.pop()
        capped["issues"] = issues
        capped["issues_truncated"] = total - len(issues)
        capped["total_issues"] = total
        text = json.dumps(capped, ensure_ascii=False, sort_keys=True)
        if len(text) <= max_chars:
            return text
    if "error" in capped:
        capped["error"] = str(capped["error"])[:max(0, max_chars - 120)]
    return json.dumps(capped, ensure_ascii=False, sort_keys=True)


# END STANDALONE ROLLBACK DEFINITIONS
import subprocess
import sys

from lib_common import json_text, read_json, write_json, write_text


def write_rollback(output):
    script = Path(__file__).read_text(encoding="utf-8")
    standalone = script.split("# END STANDALONE ROLLBACK DEFINITIONS", 1)[0]
    target = safe(output, "rollback.py")
    write_text(target, standalone + '\nif __name__ == "__main__":\n    raise SystemExit(rollback_main())\n')
    target.chmod(0o755)


def apply_operation(row, source, destination, expected, mode, journal, path):
    staged = destination.with_name(".curator-" + row["id"] + ".part")
    if staged.is_symlink():
        raise ValueError("staging path is a symlink")
    if row["state"] == "applied":
        if digest(destination) != expected:
            raise ValueError("existing managed destination hash differs")
        if mode == "copy" and digest(source) != expected:
            raise ValueError("copy source hash differs")
        if mode == "move" and source.exists():
            raise ValueError("source unexpectedly exists after move")
        staged.unlink(missing_ok=True)
        return
    resumed = row["state"] == "pending"
    linked = resumed and already_published(row, staged, destination)
    if destination.exists() and not linked:
        raise FileExistsError(f"unmanaged destination exists: {destination}")
    if not linked or source.exists():
        if digest(source) != expected:
            raise ValueError("source changed since inventory")
    if not resumed and staged.exists():
        raise FileExistsError(f"unmanaged staging path exists: {staged}")
    row["state"] = "pending"
    save(path, journal)
    if not linked:
        staged.unlink(missing_ok=True)
        stage_copy(source, staged, expected)
        def remember(info):
            row["rename_identity"] = [info.st_dev, info.st_ino]
            save(path, journal)
        publish(staged, destination, remember)
    if digest(destination) != expected:
        raise ValueError("destination SHA-256 verification failed")
    if mode == "move" and source.exists():
        if digest(source) != expected:
            raise ValueError("source changed before move")
        source.unlink()
        sync_folder(source.parent)
    row["state"] = "applied"
    save(path, journal)
    staged.unlink(missing_ok=True)


def run_pass(plan, output, journal, path):
    root = Path(plan["input_root"])
    output_rows = []
    for entry in plan["entries"]:
        row = journal["operations"][entry["id"]]
        label = "skipped"
        error = None
        if entry["destination"]:
            try:
                if row["state"] in {"restoring", "rolled_back"}:
                    raise ValueError("journal has entered rollback")
                apply_operation(row, safe(root, entry["source"]), safe(output, entry["destination"]),
                                entry["sha256"], journal["mode"], journal, path)
                label = "applied"
            except (OSError, ValueError) as exc:
                label, error = "failed", str(exc)
        output_rows.append({"id": entry["id"], "source": entry["source"], "destination": entry["destination"],
                            "sha256_before": entry["sha256"], "sha256_after": entry["sha256"] if label == "applied" else None,
                            "original_mode": row.get("original_mode"),
                            "operation": journal["mode"] if entry["destination"] else "none",
                            "status": label, "journal_state": row["state"], "error": error})
    return output_rows


def export_indexes(output, plan, operations, mode, verification):
    index = safe(output, "_index")
    catalog = {"input_root": plan["input_root"], "entries": plan["entries"],
               "scan_events": plan["scan_events"], "lineage": plan["lineage"],
               "identity_conflicts": plan["identity_conflicts"], "mode": mode,
               "excluded_controls": plan.get("excluded_controls", [])}
    write_json(safe(index, "catalog.json"), catalog)
    write_json(safe(index, "operation_log.json"), operations)
    write_json(safe(index, "lineage.json"), plan["lineage"])
    write_json(safe(index, "exceptions.json"), {
        "entries": [{"id": e["id"], "source": e["source"], "disposition": e["disposition"],
                     "reason": e["parse_status"], "warnings": e["warnings"], "destination": e["destination"],
                     "operation_status": op["status"], "error": op["error"]}
                    for e, op in zip(plan["entries"], operations)
                    if e["disposition"] != "organized" or e["warnings"] or op["status"] == "failed"] +
                   [{**event, "source": event["path"], "reason": event["status"], "operation_status": "skipped"}
                    for event in plan["scan_events"]],
        "scan_events": plan["scan_events"], "identity_conflicts": plan["identity_conflicts"]})
    write_json(safe(index, "before_after.json"), [
        {"id": e["id"], "before": e["source"], "after": op["destination"] if op["status"] == "applied" else None,
         "disposition": e["disposition"], "status": op["status"]}
        for e, op in zip(plan["entries"], operations)])
    write_json(safe(index, "verification.json"), verification)


def main():
    parser = argparse.ArgumentParser(description="Apply a frozen curation plan.")
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=("copy", "move"), default="copy")
    parser.add_argument("--max-chars", type=int, default=3500, help="stdout JSON budget, 0 disables the cap")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    plan = read_json(args.work / "plan.json")
    root = Path(plan["input_root"])
    if plan["output_root"] != str(output) or root == output or root in output.parents or output in root.parents:
        parser.error("output must match the plan and be separate from source materials")
    if args.mode == "move" and (root == Path("/input") or Path("/input") in root.parents):
        parser.error("copy is required for official /input materials")
    with locked(output):
        path = safe(output, "_index/transactions.json")
        plan_hash = hashlib.sha256(json_text(plan).encode("utf-8")).hexdigest()
        if path.exists():
            journal = load(path)
            if journal["plan_sha256"] != plan_hash or journal["mode"] != args.mode:
                parser.error("existing transactions belong to another plan or mode")
            if any(row["state"] in {"rolled_back", "restoring"} for row in journal["operations"].values()):
                parser.error("the journal is in rollback; use a new output/work pair")
        else:
            journal = {"output_root": str(output), "input_root": str(root), "plan_sha256": plan_hash,
                       "mode": args.mode, "operations": {e["id"]: {key: e[key] for key in
                       ("id", "source", "destination", "sha256")} | {"state": "planned",
                       "original_mode": (e["permissions"] or {}).get("mode")} for e in plan["entries"]}}
            save(path, journal)
        write_rollback(output)
        first = run_pass(plan, output, journal, path)
        journal_hash = digest(path)
        second = run_pass(plan, output, journal, path)
        invariant = first == second and digest(path) == journal_hash
    completed = subprocess.run([sys.executable, str(output / "rollback.py"), "--dry-run", "--verify", "--max-chars", "0"],
                               capture_output=True, text=True, encoding="utf-8", check=False)
    try:
        rollback_result = json.loads(completed.stdout)
    except ValueError:
        rollback_result = {"status": "blocked", "issues": [{"reason": completed.stderr.strip()}]}
    verification = {"idempotency_passed": invariant, "rollback_exit_code": completed.returncode,
                    "rollback_dry_run": rollback_result}
    with locked(output):
        if digest(path) != journal_hash:
            verification["idempotency_passed"] = False
            verification["concurrent_change"] = True
            return 2
        export_indexes(output, plan, second, args.mode, verification)
    payload = {"operations": len(second), "verification": verification}
    if args.summary:
        payload["verification"] = {"idempotency_passed": verification["idempotency_passed"],
                                   "rollback_exit_code": verification["rollback_exit_code"],
                                   "rollback_status": verification["rollback_dry_run"].get("status"),
                                   "full_verification": "_index/verification.json"}
    text = json.dumps(payload, ensure_ascii=False)
    if args.max_chars > 0 and len(text) > args.max_chars:
        dry = dict(verification["rollback_dry_run"])
        issues = list(dry.get("issues", []))
        total = len(issues)
        while issues and len(text) > args.max_chars:
            issues.pop()
            dry["issues"] = issues
            dry["issues_truncated"] = total - len(issues)
            dry["total_issues"] = total
            payload["verification"] = {**verification, "rollback_dry_run": dry}
            payload["full_verification"] = "_index/verification.json"
            text = json.dumps(payload, ensure_ascii=False)
        if len(text) > args.max_chars:
            payload["verification"] = {"idempotency_passed": verification["idempotency_passed"],
                                       "rollback_exit_code": verification["rollback_exit_code"],
                                       "full_verification": "_index/verification.json"}
            payload["full_verification"] = "_index/verification.json"
            text = json.dumps(payload, ensure_ascii=False)
    print(text)
    return 0 if invariant and completed.returncode == 0 and all(op["status"] != "failed" for op in second) else 2


if __name__ == "__main__":
    raise SystemExit(main())
