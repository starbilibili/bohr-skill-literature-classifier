#!/usr/bin/env python3
"""Deterministically query a materialized catalog and its operation evidence."""
import argparse
import json
import re
from pathlib import Path

from lib_common import (ARXIV, DOI, arxiv_family, bounded_json, canonical, has_placeholder,
                        normalized_arxiv, normalized_doi, read_json, write_json)

QUESTION_KEYS = ("questions", "queries", "search_questions", "audit_questions", "retrieval_questions",
                 "search_tasks", "audit_tasks", "search_queries", "audit_queries")
AUDIT_PATTERNS = {
    "quarantine": r"quarantin|scan(?:ned)?|corrupt|encrypt|unreadable|skipped|permission|failed|隔离|扫描|损坏|加密|权限|失败|跳过",
    "duplicates": r"duplicat|alias|重复|别名",
    "lineage": r"version|preprint|companion|erratum|supplement|lineage|版本|预印本|补充|勘误|谱系",
    "operations": r"rollback|idempoten|overwrite|conservation|operation log|audit all|回滚|幂等|覆盖|守恒|操作记录",
}


def case_questions(case):
    questions = []
    seen = set()

    def visit(node, allowed=False):
        if isinstance(node, list):
            for child in node:
                visit(child, allowed)
        elif isinstance(node, dict):
            fields = ("question", "query", "text", "prompt", "request") if allowed else ("question", "query")
            direct = any(isinstance(node.get(k), str) for k in fields)
            if direct:
                add(node)
            for key, child in node.items():
                if key in {"output_contract", "examples", "schema", "json_schema"}:
                    continue
                group = key in QUESTION_KEYS or key.endswith(("_questions", "_queries"))
                if isinstance(child, (dict, list)) or group or (allowed and not direct and key not in
                        {"id", "question_id", "type", "kind", "description", "name", "title"}):
                    visit(child, group or (allowed and not direct and key != "filters"))
        elif allowed and isinstance(node, str):
            add({"question": node})

    def add(question):
        value = next((question[k] for k in ("question", "query", "text", "prompt", "request") if question.get(k)), "")
        if not isinstance(value, str):
            return
        question = {key: item for key, item in question.items() if not str(key).startswith("_")}
        key = (str(question.get("id", question.get("question_id", ""))), value)
        if key not in seen:
            seen.add(key)
            questions.append({**question, "question": value})

    visit(case)
    return questions


def collect_questions(case, additional=None):
    combined = case_questions(case)
    if additional is not None:
        seen = {q["question"] for q in combined}
        for question in case_questions({"questions": additional}):
            if question["question"] not in seen:
                combined.append(question)
                seen.add(question["question"])
    return combined


QUESTION_SCHEMA_HINT = {"type": "array", "items": {"id": "string", "question": "string (required, non-empty)",
                                                  "kind": "search|quarantine|duplicates|lineage|operations (optional)",
                                                  "filters": "object with known facet keys (optional)"}}


def validate_additional_questions(rows):
    if not isinstance(rows, list):
        raise ValueError("--questions requires a JSON array of {id, question, kind?, filters?} objects")
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            value = next((row[k] for k in ("question", "query", "text", "prompt", "request")
                          if isinstance(row.get(k), str)), "")
        elif isinstance(row, str):
            value = row
        else:
            raise ValueError(f"question entry {index} must be an object or string")
        if not value.strip():
            raise ValueError(f"question entry {index} is empty; transcribe the real work-order question text")
        if has_placeholder(value):
            raise ValueError(f"placeholder text rejected in question entry {index}")
    return rows


def shrink_answers(answers, max_chars):
    """Keep stdout a valid JSON list within budget by dropping bulky evidence in stages."""
    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    text = compact(answers)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    rows = json.loads(text)

    def fits():
        return len(compact(rows)) <= max_chars

    def each_match(drop):
        for answer in rows:
            for match in answer.get("matches", []):
                for key in drop:
                    match.pop(key, None)
    for answer in rows:
        if isinstance(answer.get("verification"), dict):
            answer["verification"] = {"idempotency_passed": answer["verification"].get("idempotency_passed"),
                                      "full": "_index/verification.json"}
    each_match(("matched_excerpts", "text_excerpt"))
    if fits():
        return compact(rows)
    each_match(("field_evidence", "tag_evidence"))
    if fits():
        return compact(rows)
    each_match(("aliases", "permissions", "metadata"))
    for answer in rows:
        for edge in answer.get("lineage", []):
            edge.pop("evidence", None)
    if fits():
        return compact(rows)
    for answer in rows:
        if len(answer.get("question", "")) > 120:
            answer["question"] = answer["question"][:120]
        matches = answer.get("matches", [])
        for keep in (8, 4, 2, 1):
            if len(matches) > keep:
                answer["matches"] = matches[:keep]
                answer["matches_truncated"] = True
                break
    if fits():
        return compact(rows)
    for answer in rows:
        answer["matches"] = [{"id": m.get("id"), "source": m.get("source")} for m in answer.get("matches", [])[:2]]
        answer["matches_truncated"] = True
        answer["question"] = answer.get("question", "")[:60]
    if not fits():
        for answer in rows:
            answer.pop("lineage", None)
            answer.pop("scan_events", None)
    while not fits() and any(a.get("matches") for a in rows):
        for answer in rows:
            if answer.get("matches"):
                answer["matches"] = answer["matches"][:-1]
                answer["matches_truncated"] = True
                break
    return compact(rows)


def answers_summary(answers, args):
    offset = max(0, args.offset)
    page = answers[offset:offset + args.limit] if args.limit else answers[offset:]
    rows = [{"id": a.get("id"), "kind": a["kind"], "status": a["status"],
             "matches": len(a.get("matches", [])),
             "first_source": a["matches"][0]["source"] if a.get("matches") else None} for a in page]
    payload = {"answers_file": "_index/answers.json", "total": len(answers), "offset": offset,
               "summary": rows, "truncated": offset + len(rows) < len(answers)}
    def serialize():
        if payload["truncated"] and payload["summary"]:
            payload["next_offset"] = offset + len(payload["summary"])
        else:
            payload.pop("next_offset", None)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    text = serialize()
    while args.max_chars > 0 and len(text) > args.max_chars and payload["summary"]:
        payload["summary"].pop()
        payload["truncated"] = True
        text = serialize()
    return text if args.max_chars <= 0 or len(text) <= args.max_chars else bounded_json(payload, args.max_chars)


STOP = set("""the and for are can was how which who what where when show list locate find about
with from that this does whose have has any all give please papers paper file files work works study
article articles document documents author authors title year venue journal published research written
name named called text keyword keywords tag tags query search index lookup library record records
version versions preprint companion links recorded duplicate duplicates audit quarantine quarantined
unreadable scanned rollback operation operations path pdf doi arxiv alias aliases matches match
查找 查询 哪些 哪个 作者 论文 文献 文件 包含 相关 标题 发表 研究 关于 是否 什么 资料 版本 别名""".split())


def tokens(value):
    words = set(re.findall(r"[a-z0-9]{3,}", value))
    for run in re.findall(r"[\u3400-\u9fff]{2,}", value):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return words - STOP


def phrase(term, text):
    return bool(term and (re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
                          if term.isascii() else len(term) >= 2 and term in text))


def search_index(catalog, operations, question):
    op_by_id = {op["id"]: op for op in operations}
    text = canonical(question["question"])
    filters = question.get("filters", {})
    if not isinstance(filters, dict):
        filters = {}
    kind = question.get("kind") or question.get("type")
    if kind not in {*AUDIT_PATTERNS, "search"}:
        kind = next((key for key, regex in AUDIT_PATTERNS.items() if re.search(regex, text, re.I)), "search")
    doi_tokens = {normalized_doi(match[0]) for match in DOI.finditer(text)}
    hash_tokens = re.findall(r"(?<![\da-f])[\da-f]{12,64}(?![\da-f])", text)
    arxiv_tokens = [normalized_arxiv(match[0]) for match in ARXIV.finditer(DOI.sub(" ", text))]
    arxiv_tokens = [value for value in arxiv_tokens if value]
    quoted = [canonical(next(v for v in pair if v)) for pair in re.findall(r'["“]([^"”]+)["”]|`([^`]+)`', text)]
    words = tokens(text)
    matched = []
    facets = ("doi", "arxiv", "sha256", "tag", "alias", "title", "path", "status", "category",
              "year", "version", "author", "authors", "venue", "destination", "citekey", "id")
    recognized = {key: str(filters[key]) for key in facets if key in filters}
    unknown_filters = sorted(filters.keys() - set(facets))
    for entry in catalog["entries"]:
        meta = entry["metadata"]
        alias_values = [alias["value"] for alias in entry["aliases"]]
        op = op_by_id.get(entry["id"], {})
        dest = op.get("destination", entry.get("destination")) if op.get("status", "applied") == "applied" else None
        authors = meta["authors"] or []
        identifiers = [entry["id"], entry["source"], Path(entry["source"]).name, dest, *alias_values]
        bibliographic = [meta["title"], meta["venue"], meta["year"], *authors]
        body = entry.get("text_excerpt", "")
        haystack = [canonical(v) for v in identifiers + bibliographic + entry["tags"] +
                    [body, meta["doi"], meta["arxiv"], entry["sha256"]] if v]
        searchable = {"doi": [meta["doi"] or ""], "arxiv": [meta["arxiv"] or "", arxiv_family(meta["arxiv"]) or ""],
                      "sha256": [entry["sha256"] or ""], "tag": entry["tags"], "alias": alias_values,
                      "title": [meta["title"] or ""], "path": [entry["source"], dest or ""],
                      "author": authors, "authors": authors, "venue": [meta["venue"] or ""],
                      "id": [entry["id"]], "destination": [dest or ""],
                      "citekey": [a["value"] for a in entry["aliases"] if a.get("kind") == "citekey"],
                      "status": [entry["parse_status"], entry["disposition"], op.get("status", "")],
                      "category": [entry["category"]], "year": [str(meta["year"] or "")], "version": [entry["version"]]}
        if unknown_filters or not all(any((canonical(v).startswith(canonical(val)) if key == "sha256"
                                          else canonical(val) == canonical(v))
                                         for v in searchable[key]) for key, val in recognized.items()):
            continue
        if doi_tokens and meta["doi"] not in doi_tokens:
            continue
        if hash_tokens and entry["id"] not in hash_tokens and not any((entry["sha256"] or "").startswith(prefix) for prefix in hash_tokens):
            continue
        if arxiv_tokens and not any(value in searchable["arxiv"] for value in arxiv_tokens):
            continue
        if quoted and not all(any(value in candidate for candidate in haystack) for value in quoted):
            continue
        exact = {canonical(v) for v in identifiers if v and phrase(canonical(v), text)}
        fields = {canonical(v) for v in bibliographic if v and phrase(canonical(v), text)}
        strong = words & tokens(canonical(" ".join(str(v) for v in bibliographic if v)))
        tags = words & tokens(canonical(" ".join(entry["tags"])))
        weak = words & tokens(canonical(body))
        terms = sorted(exact | fields | strong | tags | weak | set(quoted) | doi_tokens |
                       set(hash_tokens) | set(arxiv_tokens))
        score = (bool(exact or doi_tokens or hash_tokens or arxiv_tokens), len(fields) + len(strong),
                 len(tags - strong), len(weak - strong - tags), entry["version"] in {"version_of_record", "published_revision"})
        if kind == "search" and not (recognized or terms):
            continue
        if kind == "quarantine" and not (entry["disposition"] in {"quarantine", "unavailable"} or op.get("status") == "failed"):
            continue
        if kind == "duplicates" and not (entry["duplicate_of"] or entry["aliases"]):
            continue
        matched.append((entry, op, terms, score))
    matched.sort(key=lambda item: item[3], reverse=True)
    targeted = bool(recognized or unknown_filters or quoted or doi_tokens or hash_tokens or arxiv_tokens or
                    any(score[0] or score[1] for _, _, _, score in matched))
    matched = [(e, op, terms) for e, op, terms, score in matched
               if kind == "search" or not targeted or recognized or quoted or score[0] or score[1]]
    matched_ids = {entry["id"] for entry, _, _ in matched}
    edges = [edge for edge in catalog["lineage"] if
             (not targeted or edge["from"] in matched_ids or edge["to"] in matched_ids)] if kind == "lineage" else []
    if kind == "lineage":
        edge_ids = {edge[key] for edge in edges for key in ("from", "to")}
        matched = [m for m in matched if targeted or m[0]["id"] in edge_ids]
        matched.extend((e, op_by_id.get(e["id"], {}), []) for e in catalog["entries"]
                       if e["id"] in edge_ids - matched_ids)

    def excerpts(row, terms):
        results = []
        if terms:
            for n, line in enumerate(row.get("text_excerpt", "").splitlines(), 1):
                normalized = canonical(line)
                start = min((normalized.find(term) for term in terms if term in normalized), default=-1)
                if start >= 0:
                    left = max(0, start - 90)
                    results.append({"locator": f"extract line {n}", "excerpt": line[left:left+300]})
                    if len(results) == 3:
                        break
        return results

    hits = [{"id": entry["id"], "source": entry["source"],
             "destination": op.get("destination") if op.get("status") == "applied" else None,
             "sha256": entry["sha256"], "title": entry["metadata"]["title"], "metadata": entry["metadata"],
             "field_evidence": entry["field_evidence"], "tags": entry["tags"], "aliases": entry["aliases"],
             "tag_evidence": entry["tag_evidence"], "version": entry["version"], "disposition": entry["disposition"],
             "category": entry["category"], "parse_status": entry["parse_status"], "permissions": entry["permissions"], "duplicate_of": entry["duplicate_of"],
             "operation_status": op.get("status"), "operation_error": op.get("error"), "matched_terms": terms,
             "matched_excerpts": excerpts(entry, terms)}
            for entry, op, terms in matched]
    gaps = catalog.get("scan_events", []) if kind == "quarantine" and not targeted else []
    status = "indexed_evidence_found" if hits or edges or gaps else "unresolved"
    return {"question": question["question"], "id": question.get("id", question.get("question_id")),
            "kind": kind, "status": status, "matches": hits, "lineage": edges, "scan_events": gaps,
            "uncertainty": (["unsupported_filters: " + ", ".join(unknown_filters)] if unknown_filters else
                            ["no_matching_index_evidence"] if status == "unresolved" else [])}


def answer_questions(output, questions):
    catalog = read_json(output / "_index/catalog.json")
    operations = read_json(output / "_index/operation_log.json")
    answers = []
    for question in questions:
        answer = search_index(catalog, operations, question)
        if answer["kind"] == "operations":
            answer["verification"] = read_json(output / "_index/verification.json")
            answer["operation_counts"] = {state: sum(op["status"] == state for op in operations)
                                          for state in ("applied", "skipped", "failed")}
        answers.append(answer)
    return answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--questions", type=Path, help="additional questions transcribed from the work order")
    parser.add_argument("--query")
    parser.add_argument("--kind", choices=tuple(AUDIT_PATTERNS) + ("search",))
    parser.add_argument("--filter", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--max-chars", type=int, default=3500, help="stdout JSON budget, 0 disables the cap")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    if not args.case and not args.questions and not args.query and not args.filter and args.kind not in AUDIT_PATTERNS:
        parser.error("pass --case, --questions, --query, an audit --kind or --filter")
    filters = {}
    for value in args.filter:
        key, sep, term = value.partition("=")
        if not sep or not term:
            parser.error("--filter requires KEY=VALUE")
        filters[key] = term
    try:
        additional = validate_additional_questions(read_json(args.questions)) if args.questions else None
        questions = collect_questions(read_json(args.case) if args.case else {}, additional)
    except (OSError, ValueError) as exc:
        print(bounded_json({"error": str(exc), "expected_questions_schema": QUESTION_SCHEMA_HINT}, args.max_chars))
        return 2
    if args.query or filters or args.kind:
        questions.append({"question": args.query or "Index lookup", "kind": args.kind, "filters": filters})
    try:
        answers = answer_questions(args.output, questions)
    except (OSError, ValueError, KeyError) as exc:
        print(bounded_json({"error": f"catalog unavailable: {type(exc).__name__}: {exc}",
                            "hint": "先运行 apply_library.py 生成 _index/catalog.json"}, args.max_chars))
        return 2
    if args.case or args.questions:
        write_json(args.output / "_index/answers.json", answers)
    if args.summary:
        print(answers_summary(answers, args))
    else:
        print(shrink_answers(answers, args.max_chars))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
