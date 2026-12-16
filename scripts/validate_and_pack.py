#!/usr/bin/env python3
"""Check conservation, evidence, disk state, rollback and contract before packing."""
import argparse
import collections
import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from lib_common import CONFIG, FIELDS, file_matches, read_json, secure_path, write_json, write_text
from query_library import answer_questions, collect_questions

ARTIFACTS = {"validation": "_index/validation.json", "bibliography": "_index/library.bib", "manifest_csv": "_index/manifest.csv",
             "library": "library/", "catalog": "_index/catalog.json", "lineage": "_index/lineage.json",
             "operations": "_index/operation_log.json", "before_after": "_index/before_after.json",
             "exceptions": "_index/exceptions.json", "verification": "_index/verification.json",
             "answers": "_index/answers.json", "rollback": "rollback.py", "report": "curation_report.md"}
ALIASES = {
    "file_inventory": "main_result.files", "inventory": "main_result.files", "file_manifest": "main_result.files",
    "manifest": "main_result.files", "files": "main_result.files", "library_inventory": "main_result.files",
    "catalog": "main_result.files", "metadata": "main_result.files", "classification": "main_result.files",
    "organized_files": "main_result.organized_files", "version_relationships": "main_result.lineage",
    "version_lineage": "main_result.lineage", "version_graph": "main_result.version_graph",
    "lineage": "main_result.lineage", "deduplication": "main_result.duplicates",
    "duplicates": "main_result.duplicates", "duplicate_groups": "main_result.duplicate_groups",
    "exceptions": "main_result.exceptions", "quarantine": "main_result.quarantine",
    "quarantined_files": "main_result.quarantine", "skipped_files": "main_result.skipped_files",
    "failures": "main_result.failures", "summary": "main_result.counts", "search_results": "answers",
    "search_answers": "answers", "query_answers": "answers", "audit_answers": "answers",
    "questions": "answers", "operation_log": "change_records", "operations": "change_records",
    "change_log": "change_records", "rollback": "evidence.rollback",
    "rollback_script": "artifacts.rollback", "before_after": "main_result.before_after",
    "index_path": "artifacts.catalog", "report_path": "artifacts.report", "library_path": "artifacts.library",
    "source_files": "sources", "limitations": "uncertainty", "conflicts": "main_result.conflicts",
}
TYPES = {"array": list, "object": dict, "string": str, "number": (int, float), "integer": int,
         "boolean": bool, "null": type(None)}


def lookup(pack, route):
    for key in route.split("."):
        if isinstance(pack, list) and key.isdecimal() and int(key) < len(pack):
            pack = pack[int(key)]
        elif isinstance(pack, dict) and key in pack:
            pack = pack[key]
        else:
            return None
    return pack


def normalized_key(value):
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    return re.sub(r"[\s-]+", "_", value).lower()


def listed_fields(value):
    fields = {}
    for item in value:
        if isinstance(item, str):
            fields[item] = None
        elif isinstance(item, dict):
            name = item.get("name") or item.get("key") or item.get("field")
            if isinstance(name, str):
                fields[name] = item
    return fields


GROUPS = ("properties", "fields", "required_fields", "optional_fields", "required")
RESERVED = set("""type required required_fields fields properties optional_fields $schema description title
additionalProperties examples $id $defs strict schema_version output_format format version result_file
output_path required_files deliverables notes rules constraints filename path file_name output_file
result_path output_dir artifacts_path instructions example schema json_schema metadata_description
paths files_required root directory encoding file_format $ref definitions items enum default const""".split())


def schema_of(contract):
    if not isinstance(contract, dict):
        return {}
    schema = contract.get("schema", contract.get("json_schema", contract))
    return schema if isinstance(schema, dict) else {}


def group_fields(value):
    return listed_fields(value) if isinstance(value, list) else value if isinstance(value, dict) else {}


def declarations(contract):
    if isinstance(contract, list):
        return listed_fields(contract)
    schema = schema_of(contract)
    structured = any(key in schema for key in ("properties", "fields", "required_fields"))
    fields = {} if structured else {key: value for key, value in schema.items()
                                    if key not in RESERVED and normalized_key(key) not in RESERVED}
    for group in GROUPS:
        for key, spec in group_fields(schema.get(group)).items():
            if fields.get(key) is None:
                fields[key] = spec
    if structured:
        for key in fields:
            if fields[key] is None and key not in RESERVED:
                fields[key] = schema.get(key)
    return fields


def optional(schema, key, spec):
    if any(key in group_fields(schema.get(g)) for g in ("required", "required_fields")):
        return False
    if isinstance(spec, dict) and isinstance(spec.get("required"), bool):
        return not spec["required"]
    return key in group_fields(schema.get("optional_fields")) or key in group_fields(schema.get("properties"))


def expected_type(spec):
    if isinstance(spec, str) and spec in TYPES:
        return spec
    return spec.get("type") if isinstance(spec, dict) else None


def conform(value, kind):
    if isinstance(kind, list):
        return any(conform(value, item) for item in kind)
    return kind not in TYPES or (isinstance(value, TYPES[kind]) and
                                (kind not in {"integer", "number"} or type(value) is not bool))


def merge_contract(pack, contract, routes):
    unresolved = []

    def project(schema, fields, previous, prefix):
        strict = schema.get("additionalProperties") is False
        base = {} if strict else dict(previous)
        for key, spec in fields.items():
            path = prefix + key
            if strict and "properties" in schema and key not in group_fields(schema["properties"]):
                if not optional(schema, key, spec):
                    unresolved.append(path)
                continue
            start = len(unresolved)
            value = render(key, spec, previous.get(key), path)
            if optional(schema, key, spec) and len(unresolved) > start and path not in routes:
                del unresolved[start:]
                base.pop(key, None)
            else:
                base[key] = value
        return base

    def render(key, spec, value, path):
        kind = expected_type(spec)
        name = normalized_key(key)
        if path in routes:
            value = lookup(pack, routes[path])
        elif value is None:
            route = ALIASES.get(name)
            if name == "summary" and (kind == "string" or isinstance(kind, list) and "string" in kind):
                route = "main_result.summary_text"
            value = lookup(pack, route) if route else pack.get(name)
        if isinstance(spec, dict):
            if value is None:
                value = spec.get("const", spec.get("default"))
            if any(k in spec for k in GROUPS[:-1]) or spec.get("additionalProperties") is False:
                nested = declarations(spec)
                if nested or isinstance(value, dict):
                    value = project(spec, nested, value if isinstance(value, dict) else {}, path + ".")
            elif spec and not spec.keys() & (RESERVED | {"name", "key", "field", "minimum", "maximum"}):
                value = project({}, spec, value if isinstance(value, dict) else {}, path + ".")
            if isinstance(value, list) and isinstance(spec.get("items"), dict):
                value = [render(str(i), spec["items"], item, f"{path}.{i}") for i, item in enumerate(value)]
            if ("const" in spec and spec["const"] != value) or ("enum" in spec and value not in spec["enum"]):
                unresolved.append(path)
        if value is None or not conform(value, kind):
            if value is not None or not (isinstance(kind, list) and "null" in kind or kind == "null"):
                unresolved.append(path)
            value = [] if kind == "array" else {} if kind == "object" else None
        return value

    result = project(schema_of(contract), declarations(contract), pack, "")
    return result, sorted(set(unresolved))


def validate(output, snapshot, catalog, operations, verification):
    entries = catalog["entries"]
    scanned = {row["id"]: row for row in snapshot["entries"]}
    indexed = {row["id"]: row for row in entries}
    actions = {op["id"]: op for op in operations}
    source_paths = {e["source"] for e in scanned.values()}
    gates = {key: [] for key in ("file_conservation", "six_elements", "evidence_honesty", "disk_and_recovery", "case_contract")}
    conserve, six, honesty, disk, _ = gates.values()
    if not (len(scanned) == len(snapshot["entries"]) == len(indexed) == len(entries) == len(actions) == len(operations)
            and scanned.keys() == indexed.keys() == actions.keys()):
        conserve.append("inventory, catalog and operation IDs differ")
    if any(event["status"] != "directory_unreadable" for event in snapshot["scan_events"]):
        conserve.append("directory scan gaps make full input coverage unverifiable")
    if not scanned and not snapshot["scan_events"]:
        conserve.append("no input file entries")
    root = Path(snapshot["input_root"])
    destinations = set()
    for ident, row in indexed.items():
        before, action = scanned.get(ident, {}), actions.get(ident, {})
        label = row["source"]
        if before.get("sha256") != row["sha256"] or before.get("source") != label:
            conserve.append(f"{label}: source/hash changed in the catalog")
        if action.get("source") != label or action.get("sha256_before") != row["sha256"] or action.get("destination") != row["destination"]:
            conserve.append(f"{label}: operation does not reconcile with catalog")
        if not (row.get("file_type") and set(FIELDS) == set(row.get("metadata", {})) and row.get("category")
                and "destination" in row and "duplicate_of" in row and row.get("version")
                and "permissions" in row and row.get("source")):
            six.append(f"{label}: missing type, metadata, layout, duplication, version, permission or provenance")
        for alias in row.get("aliases", []):
            if alias.get("source") not in source_paths or not alias.get("locator") or not alias.get("value"):
                honesty.append(f"{label}: alias lacks evidence")
        for key, value in row["metadata"].items():
            item = row["field_evidence"].get(key, {})
            if value is not None and (not item.get("locator") or item.get("source") not in source_paths):
                honesty.append(f"{label}: unanchored {key}")
        basis = row.get("category_evidence")
        if row["category"] != "unclassified" and not (basis and basis.get("source") in source_paths and basis.get("locator")):
            honesty.append(f"{label}: category lacks evidence")
        if row.get("duplicate_of"):
            primary = indexed.get(row["duplicate_of"], {})
            if not row["sha256"] or row["sha256"] != primary.get("sha256") or primary.get("duplicate_of"):
                honesty.append(f"{label}: duplicate lacks an exact hash anchor")
        if row["tags"] != [item["tag"] for item in row["tag_evidence"]] or any(
                item.get("source") not in source_paths or not item.get("locator") for item in row["tag_evidence"]):
            honesty.append(f"{label}: tag evidence incomplete")
        if row["parse_status"] != "ok" and row["disposition"] not in {"quarantine", "unavailable"}:
            honesty.append(f"{label}: exception marked organized")
        if action.get("status") == "failed":
            disk.append(f"{label}: materialization failed")
        elif action.get("status") == "applied":
            try:
                relative = action["destination"]
                target = secure_path(output, relative)
                if relative.casefold() in destinations or not relative.startswith("library/"):
                    raise ValueError("duplicate destination or outside library")
                destinations.add(relative.casefold())
                source = secure_path(root, label)
                if not file_matches(target, row["sha256"]) or action["sha256_after"] != row["sha256"]:
                    raise ValueError("destination hash mismatch")
                if catalog["mode"] == "copy" and not file_matches(source, row["sha256"]):
                    raise ValueError("copy no longer has verified source")
                if catalog["mode"] == "move" and source.exists():
                    raise ValueError("managed move still has a source file")
            except (OSError, ValueError, KeyError) as exc:
                disk.append(f"{label}: {exc}")
        elif action.get("status") != "skipped" or row["destination"] or row["sha256"]:
            conserve.append(f"{label}: unexplained absence from disk")
    for edge in catalog["lineage"]:
        if (edge["from"] == edge["to"] or not {edge["from"], edge["to"]} <= indexed.keys() or not edge["evidence"]
                or any(item.get("source") not in source_paths or not item.get("locator") for item in edge["evidence"])):
            honesty.append("lineage edge lacks valid endpoints or evidence")
    if not verification.get("idempotency_passed"):
        disk.append("built-in idempotency check failed")
    rollback_status = {"status": "blocked"}
    try:
        script = secure_path(output, "rollback.py")
        proc = subprocess.run([sys.executable, str(script), "--dry-run", "--verify"], capture_output=True, timeout=60)
        rollback_status = json.loads(proc.stdout)
        if (proc.returncode or rollback_status.get("status") != "verified" or
                rollback_status.get("checked_operations") != len(destinations)):
            disk.append("independent rollback verification failed or did not cover applied files")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        disk.append(f"rollback verification unavailable: {exc}")
    return gates, rollback_status


def export_records(output, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    columns = ("id", "source", "destination", "sha256", "category", "version", "duplicate_of",
               "parse_status", "operation_status")
    writer.writerow([*columns, "original_mode", *FIELDS, "tags", "aliases", "bib_key"])
    bibliography, used = [], set()
    escapes = {"\\": r"\textbackslash{}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    escapes.update({c: "\\" + c for c in "{}%&#_$"})
    for row in rows:
        meta = dict(row["metadata"])
        meta["authors"] = " and ".join(meta["authors"] or [])
        key = ""
        if (meta["title"] and not row["duplicate_of"] and row["parse_status"] == "ok"
                and row["category"] not in {"reference_catalog", "administrative"}):
            key = next((a["value"] for a in row["aliases"] if a.get("kind") == "citekey"
                        and re.fullmatch(r"[\w:./+-]+", a["value"])), "")
            if not key or key.casefold() in used:
                key = "doc-" + row["id"][:16]
                while key.casefold() in used:
                    key += "x"
            used.add(key.casefold())
            bibliography.append("@misc{" + key + ",")
            names = {"authors": "author", "arxiv": "eprint", "venue": "howpublished"}
            for field, value in meta.items():
                if value:
                    escaped = "".join(escapes.get(c, c) for c in str(value))
                    bibliography.append("  %s = {%s}," % (names.get(field, field), escaped))
            bibliography.append("}\n")
        writer.writerow([*(row[k] for k in columns), (row["permissions"] or {}).get("mode"),
                         *(meta[k] for k in FIELDS), "; ".join(row["tags"]),
                         "; ".join(a["value"] for a in row["aliases"]), key])
    write_text(output / "_index/manifest.csv", buffer.getvalue())
    write_text(output / "_index/library.bib", "\n".join(bibliography))


def audit_report(pack):
    data = pack["main_result"]
    rows = data["files"]
    paths = {e["id"]: e["source"] for e in rows}
    lines = ["# 文献资料整理报告", "", "## 1. 概览与门禁", "",
             f"案例 {pack['case_id']} · {pack['status']} · {data['summary_text']}", ""]

    def table(header, items):
        def cell(value):
            return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ").replace("\r", " ")
        lines.extend(["", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)])
        start = len(lines)
        for item in items:
            lines.append("| " + " | ".join(map(cell, item)) + " |")
        if len(lines) == start:
            lines.append("| 无记录 |" + " — |" * (len(header)-1))
        lines.append("")

    table(["门禁", "结论", "待处理"], ((k, "通过" if v["passed"] else "失败", " / ".join(v["issues"]))
                                     for k, v in pack["validation"].items()))
    lines += [f"精确重复 {len(data['duplicates'])} 件，隔离 {len(data['quarantine'])} 件，"
              f"命名冲突 {data['counts']['name_collisions']} 件，有向关系 {len(data['lineage'])} 条，"
              f"回滚预检结果 {pack['evidence']['rollback'].get('status', 'unknown')}。", ""]
    lines.append("## 2. 路径、分类、标签和内容校验")
    table(["原路径", "实际路径", "分类", "标签", "SHA-256", "操作"], (
        (e["source"], e["destination"], e["category"], ", ".join(e["tags"]), e["sha256"], e["operation_status"])
        for e in rows))
    lines.append("## 3. 元数据覆盖与缺失")
    table(["字段", "有值 / 全部文件", "缺失来源"], (
        (k, f"{sum(e['metadata'][k] is not None for e in rows)} / {len(rows)}",
         ", ".join(e["source"] for e in rows if k in e["missing_fields"])) for k in FIELDS))
    lines.append("字段出处与候选冲突见 _index/catalog.json 的 field_evidence 和 metadata_conflicts。")
    lines.extend(["", "## 4. 版本与伴随材料有向谱系"])
    table(["起点", "关系 →", "终点", "依据", "定位"], (
        (paths.get(edge["from"]), edge["relation"], paths.get(edge["to"]), edge["basis"],
         ", ".join(a["source"] + " " + a["locator"] for a in edge["evidence"])) for edge in data["lineage"]))
    for conflict in data["conflicts"]:
        lines.append(f"- 待核 {' / '.join(conflict['files'])} · {conflict['reason']}")
    lines.extend(["", "## 5. 精确重复与别名"])
    table(["文件", "同哈希代表件", "别名及出处"], (
        (e["source"], paths.get(e["duplicate_of"]),
         ", ".join(f"{a['value']} ({a['source']} {a['locator']})" for a in e["aliases"]))
        for e in rows if e["duplicate_of"] or e["aliases"]))
    lines.append("## 6. 检索问答、例外与恢复")
    table(["问题", "结论", "来源", "证据缺口"], (
        (a["question"], a["status"], ", ".join([m["source"] for m in a["matches"]] +
                                              [gap["path"] for gap in a.get("scan_events", [])]),
         ", ".join(a["uncertainty"]))
        for a in pack["answers"]))
    table(["异常来源", "原因或警告", "操作", "错误"], (
        (e["source"], ", ".join([e["reason"], *e.get("warnings", [])]), e["operation_status"],
         e.get("error") or e.get("detail")) for e in data["exceptions"]))
    lines += ["问题证据见 _index/answers.json。先核对 _index/operation_log.json 中失败原因与源哈希。",
              "权限恢复后用新工作区重新盘点遗漏目录。对未回滚的原计划可重跑 apply_library.py。",
              "在输出目录运行 python3 rollback.py --dry-run --verify。核验通过且获准后运行 python3 rollback.py。",
              "复制模式撤销受管副本，移动模式先恢复原件。哈希变化时保留现场，人工核对。"]
    return "\n".join(lines) + "\n"


def pack_results(case, output, snapshot, routes, additional_questions=None):
    catalog = read_json(output / "_index/catalog.json")
    operations = read_json(output / "_index/operation_log.json")
    verification = read_json(output / "_index/verification.json")
    exceptions = read_json(output / "_index/exceptions.json")
    before_after = read_json(output / "_index/before_after.json")
    answers = answer_questions(output, collect_questions(case, additional_questions))
    write_json(output / "_index/answers.json", answers)
    gates, rollback = validate(output, snapshot, catalog, operations, verification)
    pack = read_json(CONFIG / "output_contract_defaults.json")
    op_index = {op["id"]: op for op in operations}
    entries = [{**{key: value for key, value in row.items() if key not in ("text_excerpt", "records")},
                "planned_destination": row["destination"],
                "destination": row["destination"] if op_index.get(row["id"], {}).get("status") == "applied" else None,
                "operation_status": op_index.get(row["id"], {}).get("status")} for row in catalog["entries"]]
    counts = dict(collections.Counter(row["disposition"] for row in entries))
    counts.update(discovered=len(snapshot["entries"]), indexed=len(entries),
                  applied=sum(op["status"] == "applied" for op in operations),
                  skipped=sum(op["status"] == "skipped" for op in operations),
                  failed=sum(op["status"] == "failed" for op in operations),
                  name_collisions=sum(bool(e["name_conflicts"]) for e in entries))
    groups = collections.defaultdict(list)
    for row in entries:
        if row["duplicate_of"]:
            groups[row["duplicate_of"]].append(row["id"])
    gaps = snapshot["scan_events"]
    issues = list(exceptions["entries"])
    for event in gaps:
        if not any(e.get("path") == event["path"] and e.get("status") == event["status"] for e in issues):
            issues.append({**event, "source": event["path"], "reason": event["status"], "operation_status": "skipped"})
    summary = (f"发现 {counts['discovered']} 件，索引 {counts['indexed']} 件，落盘 {counts['applied']} 件，"
               f"跳过 {counts['skipped']} 件，失败 {counts['failed']} 件，目录枚举缺口 {len(gaps)} 处。")
    logical = {"files": entries, "counts": counts, "summary_text": summary,
               "lineage": catalog["lineage"], "exceptions": issues,
               "version_graph": {"nodes": [{"id": e["id"], "source": e["source"], "version": e["version"]} for e in entries],
                                 "edges": catalog["lineage"]},
               "duplicates": [e for e in entries if e["duplicate_of"]],
               "duplicate_groups": [{"primary": k, "duplicates": v} for k, v in sorted(groups.items())],
               "organized_files": [e for e in entries if e["disposition"] == "organized" and e["destination"]],
               "quarantine": [e for e in entries if e["disposition"] == "quarantine"],
               "skipped_files": [e for e in entries if e["operation_status"] == "skipped"],
               "failures": [op for op in operations if op["status"] == "failed"],
               "before_after": before_after, "conflicts": catalog["identity_conflicts"]}
    export_records(output, entries)
    artifact_map = {key: path for key, path in ARTIFACTS.items()
                    if key in {"report", "validation"} or (output / path).exists()}
    uncertainty = [{"source": row["source"], "missing_fields": row["missing_fields"], "reason": row["parse_status"],
                    "warnings": row["warnings"], "metadata_conflicts": row.get("metadata_conflicts", [])}
                   for row in entries if row["missing_fields"] or row["parse_status"] != "ok"
                   or row["warnings"] or row.get("metadata_conflicts")]
    uncertainty.extend({"question": answer["question"], "reason": answer["uncertainty"]}
                       for answer in answers if answer["status"] == "unresolved")
    uncertainty.extend(snapshot["scan_events"])
    uncertainty.extend(logical["conflicts"])
    if "case_id" not in case or case["case_id"] is None or case["case_id"] == "":
        gates["case_contract"].append("original case_id is missing")
    incomplete = (bool(gaps) or any(gates.values()) or any(e["disposition"] in ("quarantine", "unavailable") for e in entries)
                  or any(a["status"] == "unresolved" for a in answers))
    pack.update(case_id=case.get("case_id"), status="partial" if incomplete else "complete", main_result=logical,
                evidence={"counts": counts, "rollback": rollback, "verification": verification,
                          "scan_events": snapshot["scan_events"], "excluded_controls": snapshot.get("excluded_controls", [])},
                sources=[{"source": e["source"], "id": e["id"], "sha256": e["sha256"], "permissions": e["permissions"]}
                         for e in entries], uncertainty=uncertainty, change_records=operations, answers=answers,
                artifacts=artifact_map)
    for field, route in routes.items():
        if lookup(pack, route) is None:
            gates["case_contract"].append(f"projection {field} points to unavailable evidence")
    contract = case.get("output_contract", {})
    pack["validation"] = {key: {"passed": not issues, "issues": issues} for key, issues in gates.items()}
    _, unresolved = merge_contract(pack, contract, routes)
    gates["case_contract"].extend(f"no verified value for {field}" for field in unresolved)
    status = "partial" if incomplete or any(gates.values()) else "complete"
    validation = {key: {"passed": not issues, "issues": issues} for key, issues in gates.items()}
    uncertainty.extend({"contract_field": field, "reason": "verified_value_unavailable"} for field in unresolved)
    pack.update(status=status, validation=validation)
    result, _ = merge_contract(pack, contract, routes)
    write_json(output / "_index/validation.json", validation)
    write_text(output / "curation_report.md", audit_report(pack))
    write_json(output / "result.json", result)
    return 0 if all(check["passed"] for check in validation.values()) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--projection", help="Inline JSON object or file mapping from custom field names to verified result paths")
    parser.add_argument("--questions", type=Path, help="additional questions transcribed from the work order")
    args = parser.parse_args()
    case = read_json(args.case)
    try:
        arg = (args.projection or "{}").strip()
        routes = json.loads(arg) if arg.startswith("{") else read_json(Path(arg))
    except (ValueError, OSError) as exc:
        parser.error(f"invalid projection: {exc}")
    if not isinstance(routes, dict) or not all(isinstance(v, str) for v in routes.values()):
        parser.error("projection must map field names to existing result paths")
    return pack_results(case, args.output.resolve(), read_json(args.work / "inventory.json"), routes,
                        read_json(args.questions) if args.questions else None)


if __name__ == "__main__":
    raise SystemExit(main())
