#!/usr/bin/env python3
# ILLUSTRATIVE_EXAMPLE_ONLY — synthetic minimal demo, not an official test case.
"""Run the full pipeline on a tiny synthetic case and compare with sample_result.json."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE / "scripts"
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


def run(script, *args):
    proc = subprocess.run([sys.executable, "-B", str(script), *map(str, args)], env=ENV,
                          capture_output=True, encoding="utf-8", timeout=120)
    if proc.returncode != 0:
        raise SystemExit(f"{Path(script).name} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def core_projection(result):
    return {"case_id": result.get("case_id"), "status": result.get("status"),
            "file_inventory": [{"source": e["source"], "destination": e["destination"],
                                "disposition": e["disposition"], "operation_status": e["operation_status"],
                                "metadata": e["metadata"]} for e in result.get("file_inventory", [])],
            "search_answers": [{"id": a.get("id"), "kind": a["kind"], "status": a["status"]}
                               for a in result.get("search_answers", [])],
            "version_lineage": result.get("version_lineage", []),
            "rollback_script": result.get("rollback_script")}


def verify(base):
    materials, work, out = base / "materials", base / "work", base / "output"
    materials.mkdir(parents=True)
    (materials / "field-note.md").write_text("# 田野记录\n\n合成观察笔记，仅用于接口演示。\n", encoding="utf-8")
    case = json.loads((PACKAGE / "examples" / "sample_case.json").read_text(encoding="utf-8"))
    case_path = base / "case.json"
    case_path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    run(SCRIPTS / "scan_inventory.py", "--input", materials, "--work", work, "--stdlib-only")
    run(SCRIPTS / "plan_curation.py", "--work", work, "--output", out)
    run(SCRIPTS / "apply_library.py", "--work", work, "--output", out, "--mode", "copy", "--max-chars", "3500")
    run(SCRIPTS / "query_library.py", "--output", out, "--case", case_path, "--summary", "--max-chars", "3500")
    run(SCRIPTS / "validate_and_pack.py", "--case", case_path, "--work", work, "--output", out,
        "--summary", "--max-chars", "3500")
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    sample = json.loads((PACKAGE / "examples" / "sample_result.json").read_text(encoding="utf-8"))
    core = core_projection(result)
    expected = core_projection(sample)
    for key in ("case_id", "status", "version_lineage", "rollback_script"):
        if core[key] != expected[key]:
            raise SystemExit(f"core mismatch in {key}: {core[key]!r} != {expected[key]!r}")
    for key in ("file_inventory", "search_answers"):
        if len(core[key]) != len(expected[key]):
            raise SystemExit(f"core mismatch in {key} length")
    for actual, wanted in zip(core["file_inventory"], expected["file_inventory"]):
        for field in ("source", "destination", "disposition", "operation_status"):
            if actual[field] != wanted[field]:
                raise SystemExit(f"core mismatch in file_inventory.{field}: {actual[field]!r}")
        if actual["metadata"]["title"] != wanted["metadata"]["title"]:
            raise SystemExit("core mismatch in metadata.title")
    for actual, wanted in zip(core["search_answers"], expected["search_answers"]):
        if (actual["id"], actual["kind"], actual["status"]) != (wanted["id"], wanted["kind"], wanted["status"]):
            raise SystemExit("core mismatch in search_answers")
    digest = hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    brief = (out / "final_reply_brief.md").read_text(encoding="utf-8")
    print("+" + "-" * 58 + "+")
    print("| ILLUSTRATIVE_EXAMPLE_ONLY · verify summary" + " " * 16 + "|")
    print("+" + "-" * 58 + "+")
    print(f"| case: {core['case_id']}  status: {core['status']}")
    print(f"| files: {len(core['file_inventory'])}  answers: {len(core['search_answers'])}  brief: {len(brief)} chars")
    print(f"| artifacts: {out}")
    print(f"| core_sha256: {digest}")
    print("+" + "-" * 58 + "+")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep-out", type=Path, help="keep artifacts in this directory instead of a temp dir")
    parser.add_argument("--stdlib-only", action="store_true", help="also disable optional PDF extractors via environment")
    args = parser.parse_args()
    if args.stdlib_only:
        ENV["LITERATURE_STDLIB_ONLY"] = "1"
    if args.keep_out:
        base = args.keep_out.resolve()
        base.mkdir(parents=True, exist_ok=True)
        verify(base)
    else:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="curator-verify-") as temp:
            verify(Path(temp))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
