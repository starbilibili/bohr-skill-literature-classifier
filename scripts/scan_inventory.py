#!/usr/bin/env python3
"""Inventory every directory entry without following symlinks."""
import argparse
import hashlib
import os
import re
import stat
from pathlib import Path

from lib_common import blank_metadata, inspect_file, parse_file, sha256, write_json, write_text


def administrative(path):
    return bool(re.search(r"admin|version.?notes|alias|crosswalk|版本注释|版本说明|别名|"
                          r"^(?:readme|notes|manifest|changelog|version.?history|repair.?notes|file.?map)$", path.stem, re.I))


def inventory(root, optional_tools=True, exclude=()):
    rows, events = [], []

    def visit(folder):
        relative_dir = folder.relative_to(root).as_posix()
        try:
            if not folder.stat().st_mode & 0o444 or not folder.stat().st_mode & 0o111:
                raise PermissionError("mode denies directory enumeration")
            children = sorted(folder.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            events.append({"path": relative_dir, "status": "directory_unreadable", "detail": type(exc).__name__})
            return
        for path in children:
            relative = path.relative_to(root).as_posix()
            if relative in exclude:
                continue
            entry = {"id": hashlib.sha256(relative.encode("utf-8")).hexdigest(),
                     "source": relative, "extension": path.suffix.lower(), "sha256": None,
                     "permissions": None, "file_type": "unknown", "metadata": blank_metadata(),
                     "field_evidence": {}, "records": [], "text_excerpt": "", "inspection": {},
                     "warnings": [], "parse_status": "unreadable", "administrative": administrative(path)}
            try:
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    visit(path)
                    continue
                entry["permissions"] = inspect_file(path)
                if stat.S_ISLNK(mode):
                    entry["parse_status"] = "symlink_skipped"
                elif not stat.S_ISREG(mode):
                    entry["parse_status"] = "special_file_skipped"
                elif mode & 0o444:
                    entry["sha256"] = sha256(path)
                    entry.update(parse_file(path, entry["permissions"]["size"], optional_tools))
                    if sha256(path) != entry["sha256"]:
                        entry["sha256"] = None
                        entry["parse_status"] = "source_changed_during_scan"
            except OSError as exc:
                entry["warnings"].append(type(exc).__name__)
                entry["parse_status"] = "unreadable"
                entry["sha256"] = None
            rows.append(entry)
    visit(root)
    names = {}
    for row in rows:
        for name in {row["source"], Path(row["source"]).name}:
            names.setdefault(name.casefold(), set()).add(row["id"])
    for row in rows:
        if row["extension"] in {".md", ".txt", ".markdown"} and not row["administrative"]:
            text = row["text_excerpt"].casefold()
            refs = set()
            for name, ids in names.items():
                if len(ids) == 1 and row["id"] not in ids and name in text and re.search(
                        r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-]|\.\w)", text):
                    refs.update(ids)
                    if len(refs) >= 2:
                        row["administrative"] = True
                        break
    rows.sort(key=lambda row: row["source"])
    return {"input_root": str(root), "entries": rows, "scan_events": events, "excluded_controls": sorted(exclude)}


def digest(snapshot):
    lines = ["# 盘点摘要", "", f"发现 {len(snapshot['entries'])} 个文件条目。",
             "", "|路径|类型|状态|SHA-256 前 12 位|摘录定位|", "|---|---|---|---|---|"]
    for entry in snapshot["entries"]:
        path = entry["source"].replace("|", "\\|").replace("\n", "\\n")
        locators = ", ".join(v["locator"] for v in entry["field_evidence"].values())
        lines.append(f"|{path}|{entry['file_type']}|{entry['parse_status']}|{(entry['sha256'] or '')[:12]}|{locators}|")
    for event in snapshot["scan_events"]:
        lines.append(f"- {event['status']} {event['path']!r}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    tools = parser.add_mutually_exclusive_group()
    tools.add_argument("--optional-tools", dest="enhanced", action="store_true", default=True)
    tools.add_argument("--stdlib-only", dest="enhanced", action="store_false")
    parser.add_argument("--exclude", action="append", default=[],
                        help="exclude a relative harness control path from the material scope")
    args = parser.parse_args()
    root, work = args.input.resolve(strict=True), args.work.resolve()
    if not root.is_dir() or root == work or root in work.parents:
        parser.error("use a directory input and place work outside it")
    if any(Path(p).is_absolute() or ".." in Path(p).parts or not Path(p).parts for p in args.exclude):
        parser.error("--exclude requires a relative control path")
    snapshot = inventory(root, args.enhanced, [Path(p).as_posix() for p in args.exclude])
    write_json(work / "inventory.json", snapshot)
    write_text(work / "scan_digest.md", digest(snapshot))


if __name__ == "__main__":
    main()
