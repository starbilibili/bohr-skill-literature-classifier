#!/usr/bin/env python3
"""Plan evidence-linked curation without mutating any source material."""
import argparse
import collections
import itertools
import re
from collections import defaultdict
from pathlib import Path

from lib_common import (KEY_FIELDS, arxiv_family, bounded_json, canonical, clean_component, field_value,
                        has_placeholder, identity, front_matter, label_map, portable, read_json, write_json)

ROLE_RULES = (
    ("supplementary_material", "supplementary_material", r"supplement(?:ary|al)?(?: materials?| information| data)?|supporting information|补充材料|补充数据"),
    ("erratum", "erratum", r"erratum|errata|corrigendum|correction notice|勘误"),
    ("journal_article", "published_revision", r"published revision|revised version of record|修订正式版"),
    ("journal_article", "version_of_record", r"version of record|\bvor\b|publisher version|journal article|正式发表版|正式版"),
    ("conference_paper", "conference", r"conference paper|conference version|proceedings|会议论文|会议版"),
    ("revision", "revision", r"revised version|\brevision\b|修订版"),
    ("preprint", "preprint", r"\bpreprint\b|\barxiv\b|预印本"),
    ("thesis", "unknown", r"\bthesis\b|\bdissertation\b|学位论文"),
    ("dataset", "unknown", r"\bdataset\b|数据集"),
)
COMPANIONS = {"supplementary_material", "erratum"}
CATALOG_TYPES = {"bib", "ris", "enw", "nbib", "tsv"}
LINK_WORDS = re.compile(r"alias|same file|duplicate|别名|副本|同一文件", re.I)
VERSION_LINK = re.compile(r"version|supersed|preprint|revision|companion|版本|修订|补充|勘误", re.I)
ROLE_LINE = re.compile(r"(?im)^\s*(?:[#*-]+\s*)?(?:version(?:\s+type)?|document type|type|status|版本|文献类型)\s*[:：]\s*(.+)")


def add_index(index, key, entry):
    if key:
        index[key].append(entry)


def unique_path(token, entries):
    token = token.strip().strip('`\'" ').replace("\\", "/")
    token = token[2:] if token.startswith("./") else token
    exact = [e for e in entries if canonical(e["source"]) == canonical(token)]
    matches = exact or [e for e in entries if canonical(Path(e["source"]).name) == canonical(token)]
    return matches[0] if len(matches) == 1 else None


def named_paths(line, entries):
    found = {}
    for token in re.findall(r'`([^`]+)`|"([^"]+)"|\[([^\]]+)\]\([^)]*\)', line):
        entry = unique_path(next(v for v in token if v), entries)
        if entry:
            found[entry["id"]] = entry
    names = defaultdict(list)
    for entry in entries:
        names[Path(entry["source"]).name].append(entry)
    for name, candidates in sorted(names.items(), key=lambda pair: (-len(pair[0]), pair[0])):
        if len(candidates) == 1 and re.search(r"(?<![\w./-])" + re.escape(name) + r"(?![\w./-])", line, re.I):
            entry = candidates[0]
            found[entry["id"]] = entry
    return list(found.values())


FILE_KEYS = ("file", "filename", "path", "source", "canonical", "target", "file_path", "filepath",
             "document", "pdf", "attachment", "文件", "文件名", "路径")
ALIAS_KEYS = ("aliases", "alias", "legacy_name", "old_name", "citekey", "zotero_key", "doc_id", "别名", "旧名")
ROLE_KEYS = ("version", "status", "type", "版本", "类型", "状态")


def cells(line):
    return [cell.strip().strip("~*") for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def note_index(entries):
    roles, aliases, relationships = defaultdict(list), defaultdict(list), []
    for note in entries:
        if not note["administrative"] or note["parse_status"] != "ok":
            continue
        header = []
        for number, line in enumerate(note["text_excerpt"].splitlines(), 1):
            evidence = {"source": note["source"], "locator": f"line {number}", "excerpt": line[:420]}
            if "|" in line:
                values = cells(line)
                keys = [canonical(v).replace(" ", "_") for v in values]
                if set(keys) & set(FILE_KEYS) and set(keys) & set(ALIAS_KEYS + ROLE_KEYS):
                    header = keys
                    continue
                if header and len(values) == len(header):
                    record = dict(zip(header, values))
                    name = next((record[k] for k in FILE_KEYS if record.get(k)), "")
                    source = re.sub(r"^\[.*?\]\((.*?)\)$", r"\1", name)
                    row = unique_path(source, entries)
                    if row:
                        for key in ROLE_KEYS:
                            if record.get(key):
                                roles[row["id"]].append({**evidence, "role_value": record[key]})
                        for key in ALIAS_KEYS:
                            for token in re.split(r"[,;；，]|<br\s*/?>", record.get(key, "")):
                                value = token.strip().strip("\"'`")
                                if value and value not in {"-", "—"}:
                                    aliases[row["id"]].append({"value": value, "kind": key, **evidence})
                    continue
            else:
                header = []
            selected = named_paths(line, entries)
            if len(selected) == 1:
                row = selected[0]
                roles[row["id"]].append(evidence)
                if LINK_WORDS.search(line):
                    for token in re.findall(r'`([^`]+)`|"([^"]+)"', line):
                        alias = next(v for v in token if v).strip()
                        if alias and unique_path(alias, entries) is None:
                            aliases[row["id"]].append({"value": alias, **evidence})
            elif len(selected) == 2 and (LINK_WORDS.search(line) or VERSION_LINK.search(line)):
                relationships.append((selected[0]["id"], selected[1]["id"], evidence))
    return roles, aliases, relationships


def catalog_fields(record):
    metadata = {}
    for key, value in record.items():
        normalized = KEY_FIELDS.get(canonical(key).replace("_", " "))
        if normalized:
            candidate = field_value(normalized, value)
            if candidate is not None:
                metadata.setdefault(normalized, candidate)
    return metadata


def attachment(value, entries):
    # Zotero and JabRef encode label:path:mime, sometimes with an absolute storage prefix.
    candidates = {}
    for part in str(value).split(";"):
        direct = unique_path(part, entries)
        if direct:
            candidates[direct["id"]] = direct
            continue
        parts = part.replace("\\:", ":").split(":")
        for token in parts:
            token = token.strip().replace("\\", "/")
            if not token or not Path(token).suffix:
                continue
            match = unique_path(token, entries)
            if not match and token.startswith("/"):
                suffixes = [e for e in entries if canonical(token).endswith("/" + canonical(e["source"]))]
                match = suffixes[0] if len(suffixes) == 1 else unique_path(Path(token).name, entries)
            if match:
                candidates[match["id"]] = match
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def attach_catalogs(entries):
    notes, aliases, links = note_index(entries)
    by_id, by_title = defaultdict(list), defaultdict(list)
    attachable = [e for e in entries if not e["records"] and not e["administrative"] and e["parse_status"] == "ok"]
    inferred = {e["id"]: category(e, notes[e["id"]])[1] for e in attachable}
    for entry in attachable:
        if inferred[entry["id"]] in COMPANIONS:
            continue
        meta = entry["metadata"]
        add_index(by_id, meta["doi"], entry)
        add_index(by_id, meta["arxiv"], entry)
        add_index(by_title, identity(meta["title"] or ""), entry)
    for source in entries:
        for key, record in source["records"]:
            meta = catalog_fields(record)
            references = {canonical(k).strip().replace(" ", "_"): v for k, v in record.items()}
            if source["file_type"] == "bib":
                references["citekey"] = key
            filenames = [references[k] for k in FILE_KEYS if references.get(k)]
            candidates = {}
            for filename in filenames:
                explicit = attachment(filename, attachable)
                if explicit:
                    candidates[explicit["id"]] = explicit
            if len(candidates) > 1:
                source["warnings"].append(f"conflicting_attachments: {key}")
                continue
            if not candidates and filenames:
                source["warnings"].append(f"unresolved_attachment: {key}")
                continue
            if not candidates:
                for identifier in (meta.get("doi"), meta.get("arxiv")):
                    for match in by_id.get(identifier, []):
                        candidates[match["id"]] = match
                if not candidates and meta.get("title") and meta.get("authors") and meta.get("year"):
                    for entry in by_title.get(identity(meta["title"]), []):
                        if author_key(entry["metadata"]) == author_key(meta) and entry["metadata"]["year"] == meta["year"]:
                            candidates[entry["id"]] = entry
            for entry in candidates.values():
                evidence = {"source": source["source"], "locator": f"record {key}"}
                for field, value in meta.items():
                    if entry["metadata"][field] is None:
                        entry["metadata"][field] = value
                        entry["field_evidence"][field] = {**evidence, "excerpt": str(value)[:300]}
                    elif entry["metadata"][field] != value:
                        entry.setdefault("metadata_conflicts", []).append(
                            {"field": field, "candidate": value, **evidence})
                for name in ALIAS_KEYS:
                    raw = references.get(name)
                    for value in raw if isinstance(raw, list) else [raw]:
                        if isinstance(value, (str, int)) and str(value).strip():
                            aliases[entry["id"]].append({"value": str(value).strip(), "kind": name, **evidence})
                for name in ROLE_KEYS:
                    if references.get(name):
                        notes[entry["id"]].append({**evidence, "excerpt": str(references[name]), "field": name})
                for name in ("keywords", "keyword", "关键词"):
                    if references.get(name):
                        entry.setdefault("catalog_keywords", []).append({**evidence, "excerpt": str(references[name])})
    for entry in entries:
        for evidence in entry["field_evidence"].values():
            evidence.setdefault("source", entry["source"])
    return notes, aliases, links


def category(entry, notes):
    path, meta = entry["source"], entry["metadata"]
    if entry["administrative"]:
        return "administrative", "unknown", {"source": path, "locator": "inventory path", "excerpt": path}
    if entry["file_type"] in CATALOG_TYPES or entry["records"]:
        return "reference_catalog", "unknown", {"source": path, "locator": "record parser", "excerpt": entry["file_type"]}
    evidence = list(notes)
    for match in ROLE_LINE.finditer(entry["text_excerpt"]):
        line = entry["text_excerpt"].count("\n", 0, match.start()) + 1
        evidence.append({"source": path, "locator": f"extracted text line {line}", "excerpt": match[1]})
    if meta["title"]:
        evidence.append({**entry["field_evidence"]["title"], "excerpt": meta["title"]})
    evidence.append({"source": path, "locator": "inventory path", "excerpt": Path(path).stem.replace("_", " ")})
    for item in evidence:
        value = item.get("role_value", item["excerpt"]).replace("_", " ").strip()
        if ("role_value" in item or "field" in item) and canonical(value) in {"published", "published version", "正式发表"}:
            return "journal_article", "version_of_record", item
        for name, version, pattern in ROLE_RULES:
            if re.search(pattern, value, re.I) or (version != "unknown" and canonical(value) == version.replace("_", " ")):
                return name, version, item
    if meta["arxiv"]:
        return "preprint", "preprint", entry["field_evidence"]["arxiv"]
    if meta["venue"] and meta["doi"]:
        return "journal_article", "unknown", entry["field_evidence"]["venue"]
    return "unclassified", "unknown", None


def annotation_rows(review):
    """Accept a raw review list or a classifications container, skipping untouched skeleton rows."""
    if isinstance(review, dict):
        rows = review.get("entries", [])
        if not isinstance(rows, list):
            raise ValueError("classifications container requires an entries list")
        return [row for row in rows if isinstance(row, dict)
                and any(row.get(key) for key in ("excerpt", "category", "version", "metadata", "aliases"))]
    return list(review)


def reject_placeholders(annotation):
    for field in ("excerpt", "category", "version"):
        value = annotation.get(field)
        if isinstance(value, str) and value.strip() and has_placeholder(value):
            raise ValueError(f"placeholder text rejected in {field}")
    for value in annotation.get("aliases") or []:
        if isinstance(value, str) and value.strip() and has_placeholder(value):
            raise ValueError("placeholder text rejected in aliases")
    for key, value in (annotation.get("metadata") or {}).items():
        if has_placeholder(value):
            raise ValueError(f"placeholder text rejected in metadata.{key}")


def review_entries(entries, review):
    """Bind runtime agent judgments to verbatim excerpts from the inventoried corpus."""
    categories = label_map()["category_directories"]
    valid_roles = {version: name for name, version, _ in ROLE_RULES if version != "unknown"}
    roles = {}
    for annotation in annotation_rows(review):
        reject_placeholders(annotation)
        target = unique_path(annotation.get("target") or "", entries)
        source = unique_path(annotation.get("source") or "", entries)
        if not target or not source:
            raise ValueError("missing or ambiguous review target/source, supply unique relative paths")
        excerpt = (annotation.get("excerpt") or "").strip()
        normalize = lambda value: " ".join(canonical(value).split())
        needle = normalize(excerpt)
        haystack = normalize(source["text_excerpt"])
        position = haystack.find(needle)
        if not needle or position < 0 or target["parse_status"] != "ok" or source["parse_status"] != "ok":
            raise ValueError(f"review requires verified extracted text: {annotation['target']}")
        evidence = {"source": source["source"], "locator": f"normalized extract character {position}",
                    "excerpt": excerpt, "method": "agent_review"}
        for key, raw in (annotation.get("metadata") or {}).items():
            if key not in target["metadata"]:
                raise ValueError(f"unknown metadata field: {key}")
            value = field_value(key, raw)
            components = value if isinstance(value, list) else [value]
            if value is None or not all(normalize(v) in needle for v in components):
                raise ValueError(f"review value must appear in its excerpt: {key}")
            if target["metadata"][key] not in (None, value):
                target.setdefault("metadata_conflicts", []).append({"field": key, "candidate": value, **evidence})
            elif target["metadata"][key] is None:
                target["metadata"][key] = value
                target["field_evidence"][key] = evidence
        cat = annotation.get("category")
        if cat not in (None, ""):
            if cat not in categories:
                raise ValueError("unknown review category")
            target["review_category"] = {"value": cat, **evidence}
        if "aliases" in annotation and annotation["aliases"] not in (None, []):
            values = annotation["aliases"]
            if not isinstance(values, list) or not all(
                    isinstance(v, str) and v.strip() and normalize(v) in needle for v in values):
                raise ValueError("review aliases require matching excerpt")
            target["review_aliases"] = [{"value": v.strip(), **evidence} for v in values]
        role = annotation.get("version")
        if role:
            if role not in valid_roles:
                raise ValueError(f"unknown version role: {role}")
            roles[target["id"]] = (valid_roles[role], role, evidence)
    return roles


def tag_matches(entry, rules):
    matches = []
    meta_sources = [(entry["metadata"][field] or "", entry["field_evidence"].get(field, {}))
                    for field in ("title", "venue")]
    text_sources = [(line, {"source": entry["source"], "locator": f"extracted text line {n}"})
                    for n, line in enumerate(front_matter(entry["text_excerpt"]).splitlines(), 1)]
    keywords = [(x["excerpt"], x) for x in entry.get("catalog_keywords", [])]
    inspection = entry.get("inspection", {})
    for name, value in [("Info Keywords", inspection.get("info", {}).get("Keywords")),
                        ("XMP keywords", inspection.get("xmp", {}).get("keywords")),
                        ("XMP subject", inspection.get("xmp", {}).get("subject"))]:
        if value:
            keywords.append((str(value), {"source": entry["source"], "locator": "PDF " + name}))
    keywords += [(line, loc) for line, loc in text_sources if re.match(r"^\s*(?:keywords?|关键词)\s*[:：]", line, re.I)]
    seen = set()
    for sources in (keywords, meta_sources, text_sources):
        for line, location in sources:
            normalized = canonical(line)
            for tag, spellings in sorted(rules["tags"].items()):
                if len(matches) >= rules["tag_limit"]:
                    return matches
                if tag in seen:
                    continue
                for spelling in spellings:
                    term = canonical(spelling)
                    if term in normalized and (not spelling.isascii() or re.search(
                            r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", normalized)):
                        matches.append({"tag": tag, **location, "excerpt": line[:300], "matched_alias": spelling,
                                        "broader_terms": rules.get("broader_terms", {}).get(tag, [])})
                        seen.add(tag)
                        break
    return matches


def surname(meta):
    authors = meta.get("authors") or []
    if not authors:
        return ""
    name = authors[0]
    return (name.split(",")[0] if "," in name else name.split()[-1]).strip()


def author_key(meta):
    return identity(surname(meta))


def companion_title(value):
    value = re.sub(r"(?i)^\s*(?:supplement(?:ary)?(?: materials?| information)?|supporting information|erratum|corrigendum|补充材料|勘误)\s*(?:for|to|of)?[\s:：—-]*", "", value)
    return identity(value)


def version_number(entry):
    value = entry["metadata"]["arxiv"] or ""
    match = re.search(r"v(\d+)$", value)
    return int(match[1]) if match else 0


def lineage(entries, links, rules):
    priority = rules["version_priority"]
    usable = {e["id"]: e for e in entries if e["parse_status"] == "ok" and
              e["category"] not in {"administrative", "reference_catalog"} and not e["duplicate_of"]}
    blocks, titles = defaultdict(list), defaultdict(list)
    for entry in usable.values():
        meta = entry["metadata"]
        add_index(blocks, ("doi", meta["doi"]) if meta["doi"] else None, entry)
        arxiv = arxiv_family(meta["arxiv"])
        add_index(blocks, ("arxiv", arxiv) if arxiv else None, entry)
        title = companion_title(meta["title"] or "")
        if title:
            add_index(titles, title, entry)
            author = author_key(meta)
            if len(title) >= 8 and author and meta["year"]:
                add_index(blocks, ("title_author_year", title, author), entry)
        for alias in entry["aliases"]:
            add_index(blocks, ("indexed_alias", canonical(alias["value"])), entry)
    edges, conflicts = {}, {}

    def connect(left, right, tier, source=None):
        if left["id"] == right["id"]:
            return
        a, b = left["metadata"], right["metadata"]
        versions = left["version"], right["version"]
        companions = [entry for entry in (left, right) if entry["version"] in COMPANIONS]
        if len(companions) == 2:
            return
        if companions:
            companion = companions[0]
            parent = right if companion is left else left
            kind = "has_" + companion["version"]
            earlier, later = parent, companion
        else:
            same_year = a["year"] == b["year"]
            allowed_gap = a["year"] and b["year"] and abs(a["year"] - b["year"]) <= 2
            distinct_versions = all(v != "unknown" for v in versions) and versions[0] != versions[1]
            if tier == "title_author_year" and not (same_year or (allowed_gap and distinct_versions)):
                return
            competing_ids = (a["doi"] and b["doi"] and a["doi"] != b["doi"]) or (
                a["arxiv"] and b["arxiv"] and arxiv_family(a["arxiv"]) != arxiv_family(b["arxiv"]))
            key = tuple(sorted((left["id"], right["id"])))
            def order(row):
                return priority[row["version"]], version_number(row)
            if tier == "title_companion":
                return
            if ((competing_ids and not distinct_versions and tier != "administrative_note")
                    or order(left) == order(right)
                    or ("unknown" in versions and tier != "administrative_note")):
                conflicts.setdefault(key, {"files": [left["source"], right["source"]], "basis": tier,
                                           "reason": "direction_or_identity_unconfirmed"})
                return
            earlier, later = sorted((left, right), key=order)
            kind = "version_successor"
        key = earlier["id"], later["id"], kind
        anchors = ([source] if source else
                   [e["field_evidence"].get(tier, e["field_evidence"].get("title")) or
                    e["category_evidence"] or {"source": e["source"], "locator": "inventory path"}
                    for e in (earlier, later)])
        if tier == "indexed_alias":
            common = {canonical(a["value"]) for a in earlier["aliases"]} & {canonical(a["value"]) for a in later["aliases"]}
            anchors = [a for e in (earlier, later) for a in e["aliases"] if canonical(a["value"]) in common]
        edges.setdefault(key, {"from": earlier["id"], "to": later["id"], "relation": kind,
                               "basis": tier, "evidence": anchors})

    for left, right, evidence in links:
        if left in usable and right in usable:
            connect(usable[left], usable[right], "administrative_note", evidence)
    for (tier, *_), group in blocks.items():
        for left, right in itertools.combinations(group, 2):
            connect(left, right, tier)
    for group in titles.values():
        for left, right in itertools.combinations(group, 2):
            if left["version"] in COMPANIONS or right["version"] in COMPANIONS:
                connect(left, right, "title_companion")
    preferred = defaultdict(list)
    publication_rank = {"administrative_note": 5, "doi": 4, "arxiv": 3,
                        "title_author_year": 2, "indexed_alias": 1, "title_companion": 0}
    for edge in edges.values():
        if edge["relation"].startswith("has_"):
            preferred[edge["to"]].append(edge)
    selected = [edge for edge in edges.values() if edge["relation"] == "version_successor"]
    for group in preferred.values():
        def parent_rank(edge):
            return publication_rank[edge["basis"]], priority[usable[edge["from"]]["version"]]
        strongest = max(map(parent_rank, group))
        choices = [edge for edge in group if parent_rank(edge) == strongest]
        if len(choices) == 1:
            selected.extend(choices)
        else:
            companion = choices[0]["to"]
            for edge in choices:
                parent = edge["from"]
                conflicts[tuple(sorted((parent, companion)))] = {
                    "files": [usable[parent]["source"], usable[companion]["source"]],
                    "basis": edge["basis"], "reason": "companion_parent_ambiguous"}
    linked = {tuple(sorted((edge["from"], edge["to"]))) for edge in selected}
    return (sorted(selected, key=lambda edge: (edge["from"], edge["to"], edge["relation"])),
            [conflicts[key] for key in sorted(conflicts.keys() - linked)])


def destination(entry, rules, occupied):
    meta, version = entry["metadata"], entry["version"]
    source = Path(entry["source"])
    ext = ".pdf" if entry["file_type"] == "pdf" else source.suffix.lower()
    ext = clean_component(ext.lstrip("."), 16) if ext else ""
    ext = "." + ext if ext else ""
    if entry["disposition"] == "quarantine":
        folder = f"library/_quarantine/{entry['parse_status']}"
        stem = source.stem
    elif entry["disposition"] == "duplicate":
        folder = "library/_duplicates"
        stem = source.stem
    else:
        name = rules["category_directories"][entry["category"]]
        dimensions = {"category": name, "year": meta["year"] or "unknown-year",
                      "topic": entry["tags"][0] if entry["tags"] else "unknown-topic",
                      "project": rules.get("project", "unknown-project")}
        layout = rules.get("directory_layout", ["category", "year"])
        folder = "library/" + "/".join(clean_component(dimensions[key], 64) for key in layout)
        stem = " - ".join(filter(None, [surname(meta), str(meta["year"]) if meta["year"] else "",
                                         meta["title"] or source.stem, version if version != "unknown" else ""]))
    safe = clean_component(stem)
    candidate = f"{folder}/{safe}{ext}"
    collisions = []
    suffix = (entry["sha256"] or entry["id"])[:12]
    n = 0
    while portable(candidate) in occupied:
        collisions.append(candidate)
        n += 1
        extra = f"--{suffix}" + (f"-{n}" if n > 1 else "")
        candidate = f"{folder}/{safe}{extra}{ext}"
    occupied.add(portable(candidate))
    return candidate, collisions


def make_plan(snapshot, output, rules, review=()):
    entries = snapshot["entries"]
    reviewed_roles = review_entries(entries, review)
    notes, aliases, links = attach_catalogs(entries)
    hashed = defaultdict(list)
    for entry in entries:
        name, version, evidence = reviewed_roles.get(entry["id"]) or category(entry, notes[entry["id"]])
        if "review_category" in entry:
            evidence = entry["review_category"]
            name = evidence["value"]
        entry.update(category=name, version=version, category_evidence=evidence,
                     aliases=entry.get("review_aliases", aliases[entry["id"]]),
                     duplicate_of=None, tag_evidence=[])
        if entry["parse_status"] == "ok" and name not in {"administrative", "reference_catalog"}:
            entry["tag_evidence"] = tag_matches(entry, rules)
        entry["tags"] = [x["tag"] for x in entry["tag_evidence"]]
        if entry["sha256"]:
            hashed[entry["sha256"]].append(entry)
    for group in hashed.values():
        if len(group) < 2:
            continue
        def preference(row):
            return (row["parse_status"] != "ok", not bool(notes[row["id"]]),
                    -rules["version_priority"].get(row["version"], 0), row["source"])
        primary = min(group, key=preference)
        primary["aliases"].extend({"value": row["source"], "source": row["source"], "locator": "identical SHA-256"}
                                  for row in group if row is not primary)
        for row in group:
            if row is not primary:
                row["duplicate_of"] = primary["id"]
    edges, conflicts = lineage(entries, links, rules)
    occupied = {portable(path.relative_to(output).as_posix()) for path in output.rglob("*")} if output.exists() else set()
    for entry in entries:
        entry["disposition"] = ("unavailable" if not entry["sha256"] else
                                "quarantine" if entry["parse_status"] != "ok" else
                                "duplicate" if entry["duplicate_of"] else "organized")
        entry["destination"], entry["name_conflicts"] = (None, []) if not entry["sha256"] else destination(entry, rules, occupied)
        entry["missing_fields"] = [key for key, value in entry["metadata"].items() if value is None]
    return {"input_root": snapshot["input_root"], "output_root": str(output), "entries": entries,
            "scan_events": snapshot["scan_events"], "lineage": edges, "identity_conflicts": conflicts,
            "excluded_controls": snapshot.get("excluded_controls", [])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--layout", nargs="+", help="ordered category,year,topic,project dimensions")
    parser.add_argument("--project")
    parser.add_argument("--taxonomy", type=Path)
    parser.add_argument("--review", type=Path, help="verified excerpt annotations from this inventory")
    parser.add_argument("--classifications", type=Path,
                        help="skeleton-derived classifications container with an entries list")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-chars", type=int, default=3500, help="stdout JSON budget, 0 disables the cap")
    args = parser.parse_args()
    snapshot = read_json(args.work / "inventory.json")
    output, source = args.output.resolve(), Path(snapshot["input_root"])
    if output == source or source in output.parents or output in source.parents:
        parser.error("output and materials must be separate trees")
    target = args.work / "plan.json"
    if target.exists() and (output / "_index/transactions.json").exists():
        parser.error("retain the frozen plan for apply retries or choose a new work/output pair")
    rules = read_json(args.taxonomy) if args.taxonomy else label_map()
    if args.layout:
        layout = re.split(r"[,/\s]+", " ".join(args.layout).strip())
        if len(set(layout)) != len(layout) or set(layout) - {"category", "year", "topic", "project"}:
            parser.error("use distinct category, year, topic or project dimensions")
        rules["directory_layout"] = layout
    if args.project:
        rules["project"] = args.project
    try:
        annotations = []
        if args.classifications:
            annotations.extend(annotation_rows(read_json(args.classifications)))
        if args.review:
            annotations.extend(annotation_rows(read_json(args.review)))
        plan = make_plan(snapshot, output, rules, annotations)
    except ValueError as exc:
        print(bounded_json({"error": str(exc), "plan_file": None,
                            "hint": "excerpt 必须逐字来自 source 提取文本；占位符与未核实覆写被拒绝"}, args.max_chars))
        return 2
    write_json(target, plan)
    if args.summary or args.json:
        rows = plan["entries"]
        print(bounded_json({
            "entries_total": len(rows),
            "disposition_counts": dict(sorted(collections.Counter(r["disposition"] for r in rows).items())),
            "category_counts": dict(sorted(collections.Counter(r["category"] for r in rows).items())),
            "duplicates_count": sum(bool(r["duplicate_of"]) for r in rows),
            "lineage_edges_count": len(plan["lineage"]),
            "identity_conflicts_count": len(plan["identity_conflicts"]),
            "name_collisions_count": sum(bool(r["name_conflicts"]) for r in rows),
            "plan_file": "plan.json"}, args.max_chars))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
