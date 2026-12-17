#!/usr/bin/env python3
"""Inventory every directory entry without following symlinks."""
import argparse
import collections
import hashlib
import os
import re
import stat
from pathlib import Path

from lib_common import (FIELDS, blank_metadata, bounded_json, inspect_file, parse_file, read_json,
                        resolve_materials_root, sha256, write_json, write_partial_diagnostics, write_text)

ALLOWED_KINDS = ("search", "quarantine", "duplicates", "lineage", "operations")
ALLOWED_FILTER_KEYS = ("doi", "arxiv", "sha256", "tag", "alias", "title", "path", "status", "category",
                       "year", "version", "author", "authors", "venue", "destination", "citekey", "id")
QUESTION_GUIDE = ("仅当 task.md 存在 case.json 未收录的补充问题时，复制为 questions.json 并填写真实 id 与原问题文字；"
                  "空问题或 TODO/TBD/placeholder/待填 占位符会被拒绝（exit 2）。kind 与 filters 可省略。")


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


def questions_skeleton(case):
    from query_library import case_questions
    questions = case_questions(case) if isinstance(case, dict) else []
    if questions:
        rows = [{key: value for key, value in question.items()
                 if key in ("id", "question", "kind", "filters") and value not in (None, "")}
                for question in questions]
        rows[0]["_guide"] = QUESTION_GUIDE
        return rows
    return [{"id": "", "question": "", "_guide": QUESTION_GUIDE,
             "_allowed_kinds": list(ALLOWED_KINDS), "_allowed_filter_keys": list(ALLOWED_FILTER_KEYS)}]


def classifications_guide():
    from plan_curation import ROLE_RULES
    from lib_common import label_map
    return {"allowed_categories": sorted(label_map()["category_directories"]),
            "allowed_versions": sorted({version for _, version, _ in ROLE_RULES if version != "unknown"}),
            "allowed_metadata_fields": list(FIELDS),
            "warning": ("excerpt/category/version/metadata/aliases 全部留空表示不覆写该条目；"
                        "填写任一覆写字段必须提供可在 source 提取文本中逐字核对的 excerpt；"
                        "TODO/TBD/placeholder/待填 会被硬拦截（exit 2）。")}


def classifications_skeleton(snapshot):
    entries = [{"id": row["id"], "target": row["source"], "source": row["source"],
                "parse_status": row["parse_status"], "editable": row["parse_status"] == "ok",
                "missing_fields": [key for key, value in row["metadata"].items() if value is None],
                "excerpt": "", "category": "", "version": "", "metadata": {}, "aliases": []}
               for row in (snapshot["entries"] if snapshot else [])]
    return {"_guide": classifications_guide(), "entries": entries}


def entry_row(row):
    return {"source": row["source"], "file_type": row["file_type"], "parse_status": row["parse_status"],
            "sha256_12": (row["sha256"] or "")[:12],
            "locators": ", ".join(v["locator"] for v in row["field_evidence"].values())}


def inventory_summary(snapshot, args):
    rows = snapshot["entries"]
    offset, limit = max(0, args.offset), max(1, args.limit)
    page = rows[offset:offset + limit]
    kept = [entry_row(row) for row in page]
    def build(slice_rows):
        payload = {"materials_root": snapshot["input_root"],
                   "excluded_controls": snapshot.get("excluded_controls", []),
                   "total_entries": len(rows),
                   "parse_status_counts": dict(sorted(collections.Counter(r["parse_status"] for r in rows).items())),
                   "scan_events": snapshot["scan_events"],
                   "offset": offset, "digest_slice": slice_rows}
        next_off = offset + len(slice_rows)
        if next_off < len(rows):
            payload["next_command"] = (f"python3 -B \"$SKILL_ROOT/scripts/scan_inventory.py\" --work \"$WORK\" "
                                       f"--summary --offset {next_off} --limit {limit} --max-chars {args.max_chars or 3500}")
        return payload
    if args.max_chars and args.max_chars > 0:
        while len(kept) > 1 and len(bounded_json(build(kept), 0)) > args.max_chars:
            kept.pop()
    return bounded_json(build(kept), args.max_chars)


def run_bootstrap(args):
    info = resolve_materials_root(args.case, args.input_base)
    root = Path(args.input).resolve() if args.input else info["materials_root"]
    problems = []
    if info["case_error"]:
        problems.append(f"case.json unavailable: {info['case_error']}")
    if not root.is_dir():
        problems.append(f"materials root is not a directory: {root}")
    work = args.work.resolve() if args.work else None
    output = args.output.resolve() if args.output else None
    if work:
        write_json(work / "scope.json", {
            "case_id": (info["case"] or {}).get("case_id"), "input_base": str(info["input_base"]),
            "materials_root": str(root), "auto_excludes": info["auto_excludes"],
            "timestamp_stage": "bootstrap"})
        write_json(work / "questions_skeleton.json", questions_skeleton(info["case"]))
        write_json(work / "classifications_skeleton.json", classifications_skeleton(None))
    reasons = problems or ["bootstrap checkpoint: 尚未盘点与物化，产物为启动保底 partial"]
    if output:
        from validate_and_pack import emit_bootstrap_or_fallback
        emit_bootstrap_or_fallback(info["case"] or {}, work, output, reasons, stage="bootstrap")
    elif work:
        write_partial_diagnostics(work, {"case_id": (info["case"] or {}).get("case_id"), "stage": "bootstrap",
                                         "internal_status": "partial", "unrecoverable_reasons": reasons,
                                         "next_actions": ["运行 Step 2 全量盘点后继续 plan/apply/validate"]})
    print(bounded_json({"stage": "bootstrap", "materials_root": str(root),
                        "auto_excludes": info["auto_excludes"], "problems": problems,
                        "questions_skeleton": "questions_skeleton.json",
                        "classifications_skeleton": "classifications_skeleton.json",
                        "status": "blocked" if problems else "ready"}, args.max_chars))
    return 2 if problems else 0


def run_read_mode(args):
    work = args.work.resolve()
    try:
        snapshot = read_json(work / "inventory.json")
    except (OSError, ValueError) as exc:
        print(bounded_json({"error": f"inventory unavailable: {type(exc).__name__}: {exc}",
                            "next_command": "先运行带 --input 的全量盘点"}, args.max_chars))
        return 2
    if args.entry:
        row = next((r for r in snapshot["entries"]
                    if r["source"] == args.entry or r["id"] == args.entry
                    or Path(r["source"]).name == args.entry), None)
        if row is None:
            print(bounded_json({"error": f"entry not found: {args.entry}"}, args.max_chars))
            return 2
        if args.offset > 0:
            excerpt = row.get("text_excerpt", "")
            budget = args.max_chars if args.max_chars and args.max_chars > 0 else len(excerpt)
            hi = min(len(excerpt) - args.offset, max(1, budget - 160))
            out = {"id": row["id"], "source": row["source"], "offset": args.offset,
                   "total_excerpt_chars": len(excerpt), "text_excerpt_slice": excerpt[args.offset:args.offset + hi]}
            if args.offset + hi < len(excerpt):
                out["next_offset"] = args.offset + hi
            while budget > 0 and hi > 1 and len(bounded_json(out, 0)) > budget:
                hi = max(1, (hi * 3) // 4)
                out["text_excerpt_slice"] = excerpt[args.offset:args.offset + hi]
                if args.offset + hi < len(excerpt):
                    out["next_offset"] = args.offset + hi
                else:
                    out.pop("next_offset", None)
            print(bounded_json(out, args.max_chars))
            return 0
        print(bounded_json(row, args.max_chars))
        return 0
    print(inventory_summary(snapshot, args))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--work", type=Path)
    tools = parser.add_mutually_exclusive_group()
    tools.add_argument("--optional-tools", dest="enhanced", action="store_true", default=True)
    tools.add_argument("--stdlib-only", dest="enhanced", action="store_false")
    parser.add_argument("--exclude", action="append", default=[],
                        help="exclude a relative harness control path from the material scope")
    parser.add_argument("--resolve-materials", action="store_true",
                        help="print the derived materials directory and exit")
    parser.add_argument("--input-base", type=Path, default=Path("/input"))
    parser.add_argument("--bootstrap", action="store_true",
                        help="write scope, work-order skeletons and a contract-safe partial checkpoint")
    parser.add_argument("--case", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--emit-skeleton", action="store_true")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--max-chars", type=int, default=3500, help="stdout JSON budget, 0 disables the cap")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--entry", help="inspect one inventory record by relative path, name or id")
    args = parser.parse_args()
    if args.resolve_materials:
        print(str(resolve_materials_root(args.case, args.input_base)["materials_root"]))
        return 0
    if args.bootstrap:
        if not args.work and not args.output:
            parser.error("--bootstrap requires --work or --output")
        return run_bootstrap(args)
    if not args.input:
        if args.work and (args.summary or args.entry):
            return run_read_mode(args)
        parser.error("pass --input for a full scan, or --work with --summary/--entry to page an existing inventory")
    work = args.work.resolve() if args.work else None
    if work is None:
        parser.error("a full scan requires --work")
    try:
        root = args.input.resolve(strict=True)
    except OSError as exc:
        if args.output:
            from validate_and_pack import emit_bootstrap_or_fallback
            case = resolve_materials_root(args.case, args.input_base)["case"] or {}
            emit_bootstrap_or_fallback(case, work, args.output.resolve(),
                                       [f"materials root unavailable: {exc}"], stage="partial_fallback")
        print(bounded_json({"error": f"materials root unavailable: {exc}"}, args.max_chars))
        return 2
    exclude = [Path(p).as_posix() for p in args.exclude]
    if args.case:
        exclude = sorted(set(exclude) | set(resolve_materials_root(args.case, args.input_base)["auto_excludes"]))
    if not root.is_dir() or root == work or root in work.parents:
        parser.error("use a directory input and place work outside it")
    if any(Path(p).is_absolute() or ".." in Path(p).parts or not Path(p).parts for p in args.exclude):
        parser.error("--exclude requires a relative control path")
    snapshot = inventory(root, args.enhanced, exclude)
    write_json(work / "inventory.json", snapshot)
    write_text(work / "scan_digest.md", digest(snapshot))
    write_json(work / "classifications_skeleton.json", classifications_skeleton(snapshot))
    if args.case:
        info = resolve_materials_root(args.case, args.input_base)
        write_json(work / "questions_skeleton.json", questions_skeleton(info["case"]))
        if args.output and not (args.output / "_index/transactions.json").exists():
            from validate_and_pack import emit_bootstrap_or_fallback
            emit_bootstrap_or_fallback(info["case"] or {}, work, args.output.resolve(),
                                       ["inventory refreshed: 尚未规划与物化，产物为检查点 partial"],
                                       stage="bootstrap")
    if args.summary:
        print(inventory_summary(snapshot, args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
