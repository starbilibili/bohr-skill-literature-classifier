#!/usr/bin/env python3
"""Generate synthetic fixtures in /tmp and exercise the submitted CLI end to end."""
from contextlib import nullcontext
from types import SimpleNamespace
import argparse
import csv
import errno
from unittest.mock import patch
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
import apply_library
import lib_common

SCRIPTS = Path(__file__).resolve().parent
PACKAGE = SCRIPTS.parent
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
CORE = {}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run(script, *args, code=0):
    args = list(map(str, args))
    if ENV.get("LITERATURE_STDLIB_ONLY") == "1" and Path(script).name == "scan_inventory.py":
        args = ["--stdlib-only" if arg == "--optional-tools" else arg for arg in args]
        if "--stdlib-only" not in args:
            args.append("--stdlib-only")
    proc = subprocess.run([sys.executable, str(script), *map(str, args)], env=ENV, capture_output=True,
                          encoding="utf-8", timeout=90)
    require(proc.returncode == code, f"{script.name}: expected exit {code}, got {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_core(value):
    if isinstance(value, dict):
        return {key: normalize_core(item) for key, item in value.items()
                if key not in ("inspection", "extractor", "rename_identity", "input_root", "output_root")}
    if isinstance(value, list):
        return [normalize_core(item) for item in value]
    if isinstance(value, str):
        return re.sub(r"/tmp/curator-check-[\w-]+", "<TMP>", value)
    return value


def record_core(tag, output, result):
    CORE[tag + "_result"] = normalize_core(result)
    CORE[tag + "_manifest"] = (output / "_index/manifest.csv").read_text(encoding="utf-8")
    CORE[tag + "_bib"] = (output / "_index/library.bib").read_text(encoding="utf-8")


def pdf_literal(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1")


def rc4(key, data):
    state = list(range(256))
    position = 0
    for i in range(256):
        position = (position + state[i] + key[i % len(key)]) % 256
        state[i], state[position] = state[position], state[i]
    i = j = 0
    result = bytearray()
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        result.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(result)


def pdf(path, lines=(), image=False, encrypted=False, compressed=False, metadata=False):
    stream = (b"q 16 0 0 16 20 20 cm /Im0 Do Q" if image else
              b"BT /F1 12 Tf 20 500 Td\n" +
              b"\n".join(b"(" + pdf_literal(line) + b") Tj 0 -15 Td" for line in lines) + b"\nET")
    extra, trailer = [], b""
    attributes = b""
    if compressed:
        stream = zlib.compress(stream)
        attributes = b" /Filter /FlateDecode"
    if encrypted:
        pad = bytes.fromhex("28bf4e5e4e758a4164004e56fffa01082e2e00b6d0683e802f0ca9fe6453697a")
        owner_key = hashlib.md5((b"fixture-owner" + pad)[:32]).digest()[:5]
        user_pad = (b"fixture-user" + pad)[:32]
        owner = rc4(owner_key, user_pad)
        file_id = hashlib.md5(b"local PDF fixture").digest()
        file_key = hashlib.md5(user_pad + owner + struct.pack("<i", -4) + file_id).digest()[:5]
        user = rc4(file_key, pad)
        object_key = hashlib.md5(file_key + b"\x04\0\0\0\0").digest()[:10]
        stream = rc4(object_key, stream)
        extra.append(b"<< /Filter /Standard /V 1 /R 2 /O <%s> /U <%s> /P -4 >>" %
                     (owner.hex().encode(), user.hex().encode()))
        trailer = b" /Encrypt 6 0 R /ID [<%s><%s>]" % (file_id.hex().encode(), file_id.hex().encode())
    if image:
        extra.append(b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
                     b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length 4 >>\nstream\n\x20\x80\xb0\xee\nendstream")
    resource = b" /XObject << /Im0 6 0 R >>" if image else b""
    if metadata:
        packet = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
                  b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                  b'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/">'
                  b'<dc:title><rdf:Alt><rdf:li>Delta Estuary Dynamics</rdf:li></rdf:Alt></dc:title>'
                  b'<dc:creator><rdf:Seq><rdf:li>Ada McKay</rdf:li></rdf:Seq></dc:creator>'
                  b'</rdf:Description></rdf:RDF></x:xmpmeta>')
        extra.extend([b"<< /CreationDate (D:20180101) /Subject (Tides) /Keywords (DFT) >>",
                      b"<< /Type /Metadata /Subtype /XML /Length %d >>\nstream\n" % len(packet)
                      + packet + b"\nendstream"])
        trailer = b" /Info 6 0 R"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R" + (b" /Metadata 7 0 R" if metadata else b"") + b" >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >>" + resource + b" >> >>",
        b"<< /Length %d%s >>\nstream\n" % (len(stream), attributes) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *extra,
    ]
    data = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        data.extend(b"%010d 00000 n \n" % offset)
    data.extend(b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" %
                (len(objects) + 1, trailer, xref))
    path.write_bytes(data)


def pipeline(root, case, mode="copy"):
    materials, work, output = root / "materials", root / "work", root / "output"
    case_path = root / "case.json"
    save(case_path, case)
    run(SCRIPTS / "scan_inventory.py", "--input", materials, "--work", work, "--stdlib-only")
    run(SCRIPTS / "plan_curation.py", "--work", work, "--output", output)
    apply_args = ("--work", work, "--output", output, "--mode", mode)
    run(SCRIPTS / "apply_library.py", *apply_args)
    run(SCRIPTS / "query_library.py", "--output", output, "--case", case_path)
    run(SCRIPTS / "validate_and_pack.py", "--case", case_path, "--work", work, "--output", output)
    result = read(output / "result.json")
    require(result["case_id"] == case["case_id"], "original case ID")
    require(len(result["validation"]) == 5 and all(v["passed"] for v in result["validation"].values()),
            "the runtime five gates must pass")
    return output, result, apply_args


def scenario_a(root):
    materials = root / "materials"
    materials.mkdir(parents=True)
    title = "River Mapping With Graph Neural Networks"
    common = [f"Title: {title}", "Authors: Alma Chen", "Year: 2024"]
    pdf(materials / "river-journal.pdf", common + ["Version: Version of Record", "DOI: 10.5555/river.2024"], compressed=True)
    pdf(materials / "river-preprint.pdf", common + ["Version: preprint", "arXiv: 2401.01234v2"])
    shutil.copyfile(materials / "river-journal.pdf", materials / "%% final download (2) #.pdf")
    pdf(materials / "river-supp.pdf", ["Title: Supplementary Material for " + title,
                                       "Type: supplementary material", "DOI: 10.5555/river.2024"])
    pdf(materials / "river-erratum.pdf", ["Title: Erratum for " + title, "Type: erratum"])
    (materials / "ADMIN_VERSION_NOTES.md").write_text(
        "# Administrative version records\n- `river-journal.pdf` is the version of record.\n"
        "- `river-preprint.pdf` is the preprint preceding `river-journal.pdf`.\n"
        "- Alias `ARCHIVE-DELTA` refers to `river-journal.pdf`.\n", encoding="utf-8")
    (materials / "refs.bib").write_text('@article{river, title={River Mapping With {Graph} Neural Networks}, '
                                       'author={Alma Chen}, year={2024}, journal={River Studies}, '
                                       'doi={10.5555/river.2024}}\n', encoding="utf-8")
    pdf(materials / "scan.pdf", image=True)
    (materials / "truncated.pdf").write_bytes((materials / "river-journal.pdf").read_bytes()[:150])
    pdf(materials / "encrypted.pdf", ["Title: Protected material"], encrypted=True)
    blocked = materials / "blocked.txt"
    blocked.write_text("Title: permission denied fixture", encoding="utf-8")
    blocked.chmod(0)
    try:
        output, result, _ = pipeline(root, {"case_id": "local-a",
            "questions": [
                {"id": "A1", "kind": "search", "question": "Locate ARCHIVE-DELTA", "filters": {"alias": "ARCHIVE-DELTA"}},
                {"id": "A2", "kind": "lineage", "question": "What version and companion links are recorded?"},
                {"id": "A3", "kind": "quarantine", "question": "Audit quarantined and unreadable files"}],
            "output_contract": {"required_fields": ["file_inventory", "version_lineage", "search_answers", "rollback_script"],
                                "properties": {"audit": {"type": "object", "properties": {
                                    "before_after": {"type": "array"}, "source_files": {"type": "array"}}}}}})
        rows = {e["source"]: e for e in result["file_inventory"]}
        require(len(rows) == 11 and len(result["audit"]["source_files"]) == 11, "all 11 files conserved")
        require(result["status"] == "partial", "exceptions must produce partial status")
        require(rows["river-journal.pdf"]["metadata"]["venue"] == "River Studies", "evidence-backed BibTeX enrichment")
        require(rows["river-preprint.pdf"]["metadata"]["doi"] is None, "no DOI inferred for arXiv preprint")
        require(rows["river-preprint.pdf"]["metadata"]["arxiv"] == "2401.01234v2", "arXiv revision extracted")
        require(rows["%% final download (2) #.pdf"]["duplicate_of"] == rows["river-journal.pdf"]["id"], "alias dedup")
        require(result["rollback_script"] == "rollback.py", "dynamic contract rollback field")
        review = [(e["from"], e["to"], e["relation"]) for e in result["version_lineage"]]
        for parent, child, kind in (("river-preprint.pdf", "river-journal.pdf", "version_successor"),
                                    ("river-journal.pdf", "river-supp.pdf", "has_supplementary_material"),
                                    ("river-journal.pdf", "river-erratum.pdf", "has_erratum")):
            require((rows[parent]["id"], rows[child]["id"], kind) in review, f"missing directed {kind} edge")
        for name, reason in (("scan.pdf", "scanned_no_text"), ("encrypted.pdf", "encrypted_pdf"),
                             ("truncated.pdf", "corrupt_pdf"), ("blocked.txt", "unreadable")):
            row = rows[name]
            require(row["parse_status"] == reason and all(v is None for v in row["metadata"].values()), reason)
            if reason != "unreadable":
                require(sha(output / row["destination"]) == row["sha256"], f"{name} quarantine copy")
            else:
                require(row["destination"] is None and row["sha256"] is None and row["permissions"]["mode"] == "0o0",
                        "unreadable file must have a record without fabricated bytes")
        answers = result["search_answers"]
        require(len(answers) == 3 and all(a["status"] == "indexed_evidence_found" for a in answers), "3 query answers")
        require([e["source"] for e in answers[0]["matches"]] == ["river-journal.pdf"], "alias query target")
        require(len(answers[1]["lineage"]) >= 3, "lineage answer evidence")
        require({e["source"] for e in answers[2]["matches"]} == {"scan.pdf", "encrypted.pdf", "truncated.pdf", "blocked.txt"},
                "quarantine answer coverage")
        record_core("a", output, result)
        return {"input_entries": len(rows), "materialized": result["main_result"]["counts"]["applied"],
                "exact_duplicates": 1, "exception_entries": 4, "answers_verified": len(answers),
                "directed_links": len(review), "runtime_gates": 5}
    finally:
        blocked.chmod(0o644)


def scenario_b(root):
    materials = root / "materials"
    for folder in ("left", "right"):
        (materials / folder).mkdir(parents=True)
    shared = ["Title: Shared Survey", "Year: 2025", "Authors: Rene Wang", "Keywords: GNN, graph neural networks"]
    for folder in ("left", "right"):
        pdf(materials / folder / "paper.pdf", shared + [f"Different content from {folder}."])
    long = "材料" * 100 + '/研究:<结果>|?"*'
    (materials / "gb18030.txt").write_bytes(f"标题：{long}\n关键词：图神经网络 GNN graph neural networks".encode("gb18030"))
    (materials / "mojibake.md").write_text("Title: Café Graph Mapping".encode().decode("latin-1"), encoding="utf-8")
    with zipfile.ZipFile(materials / "small.docx", "w") as docx:
        docx.writestr(zipfile.ZipInfo("word/document.xml", date_time=(2020, 1, 1, 0, 0, 0)),
                      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                      '<w:body><w:p><w:r><w:t>Title: XML Research Note</w:t></w:r></w:p></w:body></w:document>')
    (materials / "refs.ris").write_text("TY  - JOUR\nTI  - Shared Survey\nAU  - Wang, Rene\nPY  - 2025\n"
                                       "JO  - Shared Journal\nER  - \n", encoding="utf-8")
    (materials / "aliases.csv").write_text("path,alias\nleft/paper.pdf,LEFT RESEARCH\n", encoding="utf-8")
    save(materials / "aliases.json", {"aliases": [{"path": "right/paper.pdf", "alias": "RIGHT RESEARCH"}]})
    output, result, _ = pipeline(root, {"case_id": "local-b", "output_contract": ["manifest"]})
    rows = {e["source"]: e for e in result["manifest"]}
    require(len(rows) == 8, "Scenario B inventory")
    r1, r2 = rows["left/paper.pdf"], rows["right/paper.pdf"]
    require(r1["sha256"] != r2["sha256"] and r1["destination"] != r2["destination"], "same-name collision")
    require(sum(bool(r["name_conflicts"]) for r in (r1, r2)) == 1, "collision suffix recorded")
    for row in (r1, r2):
        require(sha(output / row["destination"]) == row["sha256"], "zero-overwrite contents verified")
        require(row["duplicate_of"] is None and row["tags"] == ["graph neural network"], "distinct bytes and canonical tag")
    gb = rows["gb18030.txt"]
    require(gb["inspection"]["encoding"] == "gb18030" and gb["metadata"]["title"] == long, "GB18030 exact metadata")
    require(gb["tags"] == ["graph neural network"], "Chinese and English tags collapse")
    name = Path(gb["destination"]).name
    require(len(name.encode()) <= 164 and not re.search(r'[<>:"/\\|?*]', name), "safe UTF-8 byte-limited basename")
    require("mojibake_repaired_on_read" in rows["mojibake.md"]["warnings"] and
            rows["mojibake.md"]["metadata"]["title"] == "Café Graph Mapping", "mojibake recovered")
    require(rows["small.docx"]["metadata"]["title"] == "XML Research Note", "DOCX text parser")
    require(r1["metadata"]["venue"] == "Shared Journal", "RIS parser and title-author-year join")
    for name, row in (("LEFT RESEARCH", r1), ("RIGHT RESEARCH", r2)):
        hits = json.loads(run(SCRIPTS / "query_library.py", "--output", output, "--filter", f"alias={name}"))
        require([e["id"] for e in hits[0]["matches"]] == [row["id"]], "CSV/JSON alias lookup")
    record_core("b", output, result)
    return {"input_entries": len(rows), "overwrites": 0, "recorded_collisions": 1,
            "encoding_cases_verified": 2, "tag_synonyms_collapsed_to": 1}


def snapshot(root):
    return {file.relative_to(root).as_posix(): (sha(file), stat.S_IMODE(file.stat().st_mode))
            for file in root.rglob("*") if file.is_file()}


def scenario_c(root):
    metrics = {}
    for mode in ("copy", "move"):
        base = root / mode
        source = base / "materials"
        (source / "nested").mkdir(parents=True)
        (source / "a.txt").write_text("Title: Restore One\nYear: 2020", encoding="utf-8")
        (source / "nested/b.txt").write_text("Title: Restore Two\nYear: 2021", encoding="utf-8")
        (source / "nested/b.txt").chmod(0o640)
        before = snapshot(source)
        output, result, apply_args = pipeline(base, {"case_id": f"local-c-{mode}"}, mode)
        library_before = snapshot(output / "library")
        journal_before = sha(output / "_index/transactions.json")
        for _ in range(2):
            run(SCRIPTS / "apply_library.py", *apply_args)
            require(snapshot(output / "library") == library_before, f"{mode}: file drift on repeat")
            require(sha(output / "_index/transactions.json") == journal_before, f"{mode}: journal drift on repeat")
        require(snapshot(source) == (before if mode == "copy" else {}), f"{mode}: source semantics")
        dry = json.loads(run(output / "rollback.py", "--dry-run", "--verify"))
        require(dry["status"] == "verified" and dry["checked_operations"] == 2, f"{mode}: real dry-run verification")
        require(snapshot(output / "library") == library_before, "dry-run made changes")
        # Prove the preflight refuses to discard an altered managed artifact.
        victim = output / "library" / next(iter(library_before))
        old = victim.read_bytes()
        victim.write_bytes(old + b"tamper")
        require(json.loads(run(output / "rollback.py", "--dry-run", "--verify", code=1))["status"] == "blocked",
                f"{mode}: tamper detect")
        victim.write_bytes(old)
        rollback = json.loads(run(output / "rollback.py"))
        require(rollback["status"] == "rolled_back" and rollback["checked_operations"] == 2, f"{mode}: actual rollback")
        require(not snapshot(output / "library") and snapshot(source) == before, f"{mode}: rollback round trip")
        require(json.loads(run(output / "rollback.py"))["checked_operations"] == 0, "repeat rollback is harmless")
        require(result["evidence"]["verification"]["idempotency_passed"], "built-in idempotency check")
        metrics[mode] = {"files_restored_or_preserved": len(before), "stable_reapplications": 2,
                         "dry_run_exit": 0, "rollback_exit": 0, "tamper_check_exit": 1}
    return metrics


def scenario_d(root):
    source, work, out = root / "materials", root / "work", root / "output"
    (source / "papers").mkdir(parents=True)
    paper = source / "papers/coast.pdf"
    pdf(paper, ["Available via https://doi.org/10.5555/coast.77, online", "Keywords: GNN",
                "References", "Other article arXiv: 2001.00555"], compressed=True, metadata=True)
    paper.write_bytes(paper.read_bytes() + b"trailing bytes")
    paper.chmod(0o444)
    pdf(source / "draft.pdf", ["Title: Delta Estuary Dynamics", "Authors: Ada McKay",
                               "Year: 2022", "Earlier draft arXiv: 2211.01234v1", "References",
                               "doi:10.5555/unrelated"])
    (source / "README.md").write_text("| alias | version | file |\n|---|---|---|\n"
        "| COAST-V | version_of_record | papers/coast.pdf |\n| COAST-P | preprint | draft.pdf |\n",
        encoding="utf-8")
    (source / "sources.bib").write_text(
        "@article{TideKey, file={Full Text PDF:papers/coast.pdf:application/pdf}, "
        "year={2023}, journal={Tidal Review}, keywords={GNN, 图神经网络, 遥感, GIS}}\n", encoding="utf-8")
    (source / "data.txt").write_text("Dataset DS-42\n关键词：遥感、图神经网络\n潮汐\nMcKay", encoding="utf-8")
    (source / "control.tmp").write_text("excluded", encoding="utf-8")
    (source / "private").mkdir(mode=0o700)
    (source / "private").chmod(0)
    source.chmod(0o555)
    args = ("--work", work, "--output", out)
    try:
        run(SCRIPTS / "scan_inventory.py", "--input", source, "--work", work, "--stdlib-only",
            "--exclude", "control.tmp")
        require(read(work / "inventory.json")["excluded_controls"] == ["control.tmp"], "custom control")
        review = root / "review.json"
        save(review, [{"target": "./DATA.txt", "source": "data.txt", "excerpt": "Dataset DS-42",
                       "category": "dataset", "aliases": ["DS-42"]}])
        run(SCRIPTS / "plan_curation.py", *args, "--review", review, "--layout", "project,category,year",
            "--project", "Shore")
        run(SCRIPTS / "apply_library.py", *args)
        questions = ["Find McKay in 2023", "Which paper discusses Estuary?", "潮汐", "TideKey",
                     "Find the Tidal Review article", "show duplicates", "Find unlistedxyz"]
        case = {"case_id": "synthetic-d", "workorder": {"work_order": {"payload": {"spec": {
            "subtasks": [{"evaluation": {"queries": questions}}]}}}}}
        for skip in ("examples", "schema", "json_schema"):
            case[skip] = {"questions": ["ignore"]}
        props = {"case_id": "string", "summary": {"type": "string"}, "count": "integer",
                 "exceptions": "array", "uncertainty": "array", "status": "string",
                 "files": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                      "properties": {"source": "string"}}}}
        case["output_contract"] = {"result_file": "result.json", "output_path": "here", "required_files": [],
            "rules": [], "notes": "instructions", "questions": ["ignore"], "deliverables": [],
            "properties": props, "required": list(props), "optional_fields": ["absent"],
            "additionalProperties": False}
        case_path = root / "case.json"
        save(case_path, case)
        routes = {"count": "main_result.counts.applied"}
        pack = (SCRIPTS / "validate_and_pack.py", *args, "--case", case_path, "--projection")
        run(*pack, json.dumps(routes))
        result = read(out / "result.json")
        require(set(result) == set(props) and all(set(e) == {"source"} for e in result["files"]),
                "strict contract at root and in array")
        require(result["count"] == 5 and result["status"] == "partial" and isinstance(result["summary"], str),
                "projection and typed summary")
        record_core("d", out, result)
        for key in ("exceptions", "uncertainty"):
            require(any(e.get("status") == "directory_unreadable" for e in result[key]), "scan gap in " + key)
        require(all(v["passed"] for v in read(out / "_index/validation.json").values()), "partial with five gates")
        rows = {e["source"]: e for e in read(out / "_index/catalog.json")["entries"]}
        coast, draft, data = rows["papers/coast.pdf"], rows["draft.pdf"], rows["data.txt"]
        require(coast["metadata"] == dict(title="Delta Estuary Dynamics", authors=["Ada McKay"], year=2023,
                doi="10.5555/coast.77", venue="Tidal Review", arxiv=None), "XMP, Zotero, DOI and references")
        require(coast["inspection"]["info"] == {"CreationDate": "D:20180101", "Subject": "Tides", "Keywords": "DFT"}
                and "line 1" in coast["field_evidence"]["doi"]["locator"], "PDF Info and anchored DOI")
        require(draft["metadata"]["doi"] is None and draft["metadata"]["arxiv"] == "2211.01234v1", "inline arXiv")
        require(coast["destination"].startswith("library/Shore/journal_article/2023/McKay - "), "layout and surname")
        require({"COAST-V", "TideKey"} <= {a["value"] for a in coast["aliases"]} and
                coast["version"] == "version_of_record" and draft["version"] == "preprint", "table role and aliases")
        require(data["category"] == "dataset" and data["aliases"][0]["value"] == "DS-42", "review binding")
        require({"density functional theory", "remote sensing", "graph neural network"} <= set(coast["tags"])
                and coast["tags"].count("graph neural network") == 1, "keyword normalization")
        answers = read(out / "_index/answers.json")
        require(len(answers) == len(questions), "recursive questions with skipped schemas")
        for answer, expected in zip(answers[:5], [coast, coast, data, coast, coast]):
            require(answer["matches"] and answer["matches"][0]["id"] == expected["id"], answer["question"])
        require(answers[5]["kind"] == "duplicates" and answers[6]["status"] == "unresolved", "audit and no hit")
        query = (SCRIPTS / "query_library.py", "--output", out)
        for kind in ("quarantine", "duplicates", "lineage", "operations"):
            answer = json.loads(run(*query, "--kind", kind))[0]
            require(answer["kind"] == kind, "standalone " + kind)
            if kind == "quarantine":
                require(answer["scan_events"][0]["path"] == "private", "directory audit")
            if kind == "lineage":
                require(len(answer["lineage"]) == 1, "standalone lineage edge")
        require(json.loads(run(*query, "--query", "check rollback"))[0]["kind"] == "operations", "audit CLI")
        for term in (coast["destination"], "TideKey", "10.5555/coast.77"):
            require(json.loads(run(*query, "--query", term, "--kind", "search"))[0]["matches"][0]["id"]
                    == coast["id"], "identifier search")
        path = root / "routes.json"
        save(path, routes)
        # Isolate the directory gap from unresolved questions as a cause of partial status.
        case.pop("workorder")
        props["summary"] = "object"
        save(case_path, case)
        run(*pack, path)
        result = read(out / "result.json")
        require(result["summary"]["indexed"] == 5 and result["status"] == "partial",
                "object summary, projection file and independent directory gap")
        require(len(re.findall("^## ", (out / "curation_report.md").read_text(encoding="utf-8"), re.M)) == 6,
                "six report sections")
        with (out / "_index/manifest.csv").open(encoding="utf-8", newline="") as stream:
            manifest = list(csv.DictReader(stream))
        require(len(manifest) == 5 and all(sha(out / e["destination"]) == e["sha256"] for e in manifest),
                "CSV actual copies")
        bib = dict(lib_common.bib_records((out / "_index/library.bib").read_text(encoding="utf-8")))
        require(bib["TideKey"]["author"] == "Ada McKay" and "doi" not in next(
            v for v in bib.values() if v.get("eprint")), "no invented DOI in export")
        case["output_contract"] = {"properties": {"summary": "string"}, "additionalProperties": False}
        save(case_path, case)
        run(*pack, "{}")
        require(set(read(out / "result.json")) == {"summary"}, "no undeclared status or case_id")
        case["output_contract"] = {"required_fields": ["unknown_required"], "optional_fields": ["unused"]}
        save(case_path, case)
        run(*pack, "{}", code=2)
        require(read(out / "result.json")["validation"]["case_contract"]["issues"] ==
                ["no verified value for unknown_required"], "only missing required fields block")
        return {"audit_modes": 4, "questions": len(answers), "files": len(rows), "report_sections": 6,
                "projection_modes": 2, "manifest_rows": len(manifest), "bibliography_entries": len(bib)}
    finally:
        source.chmod(0o755)
        (source / "private").chmod(0o700)
        paper.chmod(0o644)


def scenario_e(root):
    source, work = root / "materials", root / "work"
    source.mkdir(parents=True)
    samples = {"tsv": "file_path\tlegacy_name\tstatus\tkeywords\nstudy.tex\tOldKey\tpreprint\t遥感",
               "tex": r"\title{Ocean Transport}\author{Sam Green}",
               "html": '<meta name="citation_title" content="Rain"><p>torrential</p>',
               "htm": "<html><title>Clouds</title></html>",
               "enw": "%0 Journal Article\n%T Fire\n%A Liam Smith\n%D 2022",
               "nbib": "PMID- 100\nTI  - Wind\nAU  - Sun Y\nDP  - 2024",
               "yaml": "title: River\nauthors: [Sam, Ada]", "yml": "title: Soil",
               "xml": "<article><title>Waves</title></article>"}
    for ext, sample in samples.items():
        (source / ("study." + ext)).write_text(sample, encoding="utf-8")
    (source / "details.txt").write_text("study.htm is a thesis\nstudy.yml is a dataset", encoding="utf-8")
    pdf(source / "short.pdf", ["Short"])
    run(SCRIPTS / "scan_inventory.py", "--input", source, "--work", work, "--optional-tools")
    run(SCRIPTS / "plan_curation.py", "--work", work, "--output", root / "output")
    rows = {e["source"]: e for e in read(work / "plan.json")["entries"]}
    require(all(row["parse_status"] == "ok" for row in rows.values()), "format coverage")
    for ext, title in zip(samples, [None, "Ocean Transport", "Rain", "Clouds", "Fire", "Wind", "River", "Soil", "Waves"]):
        row = rows["study." + ext]
        if ext in ("tsv", "nbib", "enw"):
            require(row["records"] and row["records"][0][1].get("title") == title, "catalog " + ext)
        else:
            require(row["metadata"]["title"] == title, "title " + ext)
    tex = rows["study.tex"]
    require(tex["version"] == "preprint" and tex["tags"] == ["remote sensing"]
            and tex["aliases"][0]["value"] == "OldKey", "TSV role, keyword and alias")
    require(rows["details.txt"]["administrative"] and rows["study.yml"]["category"] == "dataset",
            "detect notes by multiple references")
    short = source / "short.pdf"
    page = SimpleNamespace(extract_text=lambda: "Title: Python Reader", get_text=lambda: "Title: Fitz Reader")
    readers = {"pypdf": SimpleNamespace(PdfReader=lambda _: SimpleNamespace(pages=[page])),
               "fitz": SimpleNamespace(open=lambda _: nullcontext([page]))}
    completed = SimpleNamespace(stdout=b"Title: Poppler Reader")
    with patch.dict(sys.modules, readers), patch.object(shutil, "which", return_value="pdftotext"), \
            patch.object(subprocess, "run", return_value=completed) as tool, \
            patch.dict(os.environ, {"LITERATURE_STDLIB_ONLY": "0"}):
        require([name for name, _ in lib_common.enhanced_pages(short)] == ["pdftotext", "pypdf", "fitz"],
                "optional adapter interfaces")
        require(lib_common.parse_file(short, short.stat().st_size)["metadata"]["title"] == "Poppler Reader",
                "automatic enhancement when short")
        require(lib_common.parse_file(short, short.stat().st_size, False)["inspection"]["extractor"] == "stdlib"
                and tool.call_count == 2, "stdlib opt-out")
        with patch.object(lib_common, "pdf_stream_text", return_value="\ufffd" * 120):
            require(lib_common.parse_file(short, short.stat().st_size)["inspection"]["extractor"] == "pdftotext",
                    "automatic enhancement when garbled")
    with patch.object(lib_common, "enhanced_pages", return_value=[
            ("fitz", "First page doi:10.5555/test\n参考文献\narXiv:2201.01234\fdoi:10.5555/other")]), \
            patch.dict(os.environ, {"LITERATURE_STDLIB_ONLY": "0"}):
        meta = lib_common.parse_file(short, short.stat().st_size)["metadata"]
        require(meta["doi"] == "10.5555/test" and meta["arxiv"] is None, "Chinese reference cutoff")
    import plan_curation
    from scan_inventory import administrative
    rules = lib_common.label_map()
    require(45 <= len(rules["tags"]) <= 60 and rules["broader_terms"]["deep learning"] == ["machine learning"],
            "controlled hierarchy")
    tex["text_excerpt"] = "Keywords: GNN, GIS, DFT, AI"
    require(len(plan_curation.tag_matches(tex, dict(rules, tag_limit=2))) == 2, "limit")
    for stem in ("README", "NOTES", "manifest", "changelog", "version_history", "repair_notes", "file_map"):
        require(administrative(Path(stem + ".md")), "administrative " + stem)
    for bad in ("missing.tex", "study.tex"):
        try:
            plan_curation.review_entries(list(rows.values()), [{"target": bad, "source": "study.tex",
                                          "excerpt": "Ocean Transport", "aliases": ["invented"]}])
        except ValueError:
            continue
        raise AssertionError("unverified review accepted")
    return {"new_formats": len(samples), "controlled_terms": len(rules["tags"])}


def scenario_f(root):
    for number in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV):
        base = root / str(number)
        source, work, out = base / "materials", base / "work", base / "output"
        source.mkdir(parents=True)
        paper = source / "readonly.txt"
        paper.write_text("Title: Immutable Source", encoding="utf-8")
        paper.chmod(0o444)
        before = snapshot(source)
        run(SCRIPTS / "scan_inventory.py", "--input", source, "--work", work)
        run(SCRIPTS / "plan_curation.py", "--work", work, "--output", out)
        argv = ["apply_library.py", "--work", str(work), "--output", str(out), "--mode", "move"]
        with patch.object(os, "link", side_effect=OSError(number, "synthetic failure")) as link, \
                patch.object(sys, "argv", argv), patch("builtins.print"):
            require(apply_library.main() == 0 and link.called, "hard link fallback")
            op = read(out / "_index/operation_log.json")[0]
            require(op["original_mode"] == "0o444" and (out / op["destination"]).stat().st_mode & stat.S_IWUSR,
                    "copied output writable with recorded mode")
            with apply_library.locked(out.resolve()):
                require(apply_library.rollback(out.resolve(), False)["status"] == "rolled_back", "fallback restore")
                try:
                    apply_library.publish(out / "rollback.py", paper)
                except FileExistsError:
                    pass
                else:
                    raise AssertionError("clobbered existing target")
            require(before == snapshot(source), "original mode restored")
    return {"fallback_errors": 3, "verified_move_round_trips": 3}


def compliance():
    """Static package and documentation red lines, mirroring the private benchmark."""
    secret_patterns = [
        r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----",
        r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{25,}|AKIA[A-Z0-9]{16})\b",
        r"(?im)^\s*(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]",
        r"(?i)https?://[^/\s:@]+:[^/\s@]+@",
    ]
    host_path = re.compile(r"(?:/" + "Users/" + r"|/" + "home/" + r"|[A-Za-z]:\\\\)")
    files, total, maximum = [], 0, 0
    for file in sorted(PACKAGE.rglob("*")):
        relative = file.relative_to(PACKAGE).as_posix()
        require(not file.is_symlink(), f"symlink: {relative}")
        require("__pycache__" not in file.parts and file.suffix != ".pyc", f"cache artifact: {relative}")
        if file.is_dir():
            continue
        require(file.is_file(), f"non-regular package entry: {relative}")
        raw = file.read_bytes()
        text = raw.decode("utf-8", "strict")
        require(0 < len(raw) <= 500_000 and b"\x00" not in raw, f"size or null bytes: {relative}")
        require(not any((ord(c) < 32 and c not in "\r\n\t") for c in text), f"binary controls: {relative}")
        require(not any(re.search(pattern, text) for pattern in secret_patterns), f"potential credential: {relative}")
        require(not host_path.search(text), f"host path literal: {relative}")
        if file.suffix in (".json", ".yaml", ".yml"):
            json.loads(text)
        if relative.startswith("examples/"):
            require("ILLUSTRATIVE_EXAMPLE_ONLY" in text, f"example label: {relative}")
        if relative == "SKILL.md":
            front = re.match(r'\A---\nname: literature-auto-curator\ndescription: "([^"\r\n]+)"\n---\n', text)
            require(front and ": " not in front[1], "two-key frontmatter without colon-space")
            require(175 <= len(text.splitlines()) <= 215, "SKILL.md line budget")
            require(not re.search(r"(?m)^\s*cd\s", text) and "set -e" not in text, "no cd or set -e")
            require(not re.search(r"(?m)^\s*cat\b", text) and "`cat " not in text, "no bare cat")
            require("16384" not in text, "no oversized read budget")
            for block in re.findall(r"```sh\n(.*?)```", text, re.S):
                require(block.startswith("export PYTHONDONTWRITEBYTECODE=1\n"), "block bootstrap header")
                require('SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"' in block
                        and '[ -d "$SKILL_ROOT/scripts" ]' in block, "block SKILL_ROOT hard check")
                if "$MATERIALS" in block:
                    require(re.search(r'MATERIALS="\$\{MATERIALS_DIR:-\$\(', block), "block derives MATERIALS")
        if relative == "SUBMISSION.md":
            lines = text.splitlines()
            require(55 <= len(lines) <= 68, "SUBMISSION.md line budget")
            require(re.findall(r"^#{1,6}\s+(.+)$", text, re.M) == ["好任务", "好作品", "好效果"], "exact three sections")
            effect = text.split("## 好效果", 1)[1].lstrip("\n").splitlines()[0]
            require(effect == "**声明：以下全部为本地合成材料与离线自检脚本验证结果，无官方测试集分数或白板对照，平台正式得分以官方 Harness 为准。**",
                    "non-official-score declaration first")
            require("local_tests/" not in text, "no private test references")
        if relative == "GITHUB_URL.txt":
            require(re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\n", text), "single-line repo URL")
        files.append(relative)
        total += len(raw)
        maximum = max(maximum, len(raw))
    require(len(files) <= 50 and total <= 2_000_000, "package limits")
    return {"files": len(files), "total_bytes": total, "largest_bytes": maximum,
            "utf8_files": len(files), "binaries": 0, "symlinks": 0, "secret_pattern_hits": 0}


def scenario_g(root):
    """Cover every v2 surgical fix: bootstrap, skeletons, placeholders, strict contracts, fallback, budgets."""
    scan, plan = SCRIPTS / "scan_inventory.py", SCRIPTS / "plan_curation.py"
    apply_cli, query = SCRIPTS / "apply_library.py", SCRIPTS / "query_library.py"
    pack_cli = SCRIPTS / "validate_and_pack.py"
    nested = root / "g1nested"
    inp = nested / "input"
    (inp / "materials").mkdir(parents=True)
    (inp / "materials" / "note.md").write_text("# 田野记录\n\n观察笔记。\n", encoding="utf-8")
    locked = inp / "materials" / "locked.txt"
    locked.write_text("Title: Permission Fixture", encoding="utf-8")
    locked.chmod(0)
    (inp / "task.md").write_text("工作单：整理资料。\n", encoding="utf-8")
    case = {"case_id": "synthetic-g", "materials_root": "materials",
            "questions": [{"id": "G-Q1", "kind": "search", "question": "查找田野记录"}]}
    case_path = inp / "case.json"
    save(case_path, case)
    work, out = nested / "work", nested / "output"
    try:
        resolved = run(scan, "--resolve-materials", "--case", case_path, "--input-base", inp).strip()
        require(resolved == str((inp / "materials").resolve()), "G1 resolve nested materials")
        boot = json.loads(run(scan, "--bootstrap", "--case", case_path, "--input-base", inp,
                              "--work", work, "--output", out, "--summary", "--max-chars", "3500"))
        require(boot["status"] == "ready", "G1 bootstrap ready")
        for name in ("result.json", "final_reply_brief.md", "curation_report.md", "_index/validation.json"):
            require((out / name).exists(), "G1 bootstrap artifact " + name)
        require(read(work / "partial_diagnostics.json")["stage"] == "bootstrap", "G1 bootstrap diagnostics")
        questions = read(work / "questions_skeleton.json")
        require(questions[0]["id"] == "G-Q1" and questions[0]["question"] == "查找田野记录", "G1 questions transcribed")
        skeleton = read(work / "classifications_skeleton.json")
        require(skeleton["entries"] == [] and "_guide" in skeleton, "G1 empty classifications skeleton")
        require(read(out / "result.json").get("status") == "partial", "G1 bootstrap partial result")
        flat = root / "g1flat"
        finp = flat / "input"
        finp.mkdir(parents=True)
        (finp / "a.txt").write_text("Title: Flat Paper\nYear: 2024", encoding="utf-8")
        (finp / "task.md").write_text("工作单\n", encoding="utf-8")
        fcase_path = finp / "case.json"
        save(fcase_path, {"case_id": "synthetic-g-flat"})
        fwork = flat / "work"
        resolved = run(scan, "--resolve-materials", "--case", fcase_path, "--input-base", finp).strip()
        require(resolved == str(finp.resolve()), "G1 resolve flat input")
        run(scan, "--bootstrap", "--case", fcase_path, "--input-base", finp, "--work", fwork,
            "--output", flat / "output", "--summary")
        require(read(fwork / "scope.json")["auto_excludes"] == ["case.json", "task.md"], "G1 flat auto excludes")
        run(scan, "--input", resolved, "--case", fcase_path, "--input-base", finp, "--work", fwork,
            "--stdlib-only", "--summary")
        inventory = read(fwork / "inventory.json")
        require(inventory["excluded_controls"] == ["case.json", "task.md"]
                and [e["source"] for e in inventory["entries"]] == ["a.txt"], "G1 controls excluded")
        run(scan, "--input", inp / "materials", "--case", case_path, "--input-base", inp,
            "--work", work, "--output", out, "--emit-skeleton", "--stdlib-only", "--summary")
        skeleton = read(work / "classifications_skeleton.json")
        require(len(skeleton["entries"]) == 2 and all(row["excerpt"] == "" and row["category"] == ""
                                                     for row in skeleton["entries"]), "G2 blank skeleton rows")
        shutil.copyfile(work / "classifications_skeleton.json", work / "classifications.json")
        run(plan, "--work", work, "--output", out, "--classifications", work / "classifications.json", "--summary")
        partial_meta = json.loads(json.dumps(skeleton))
        n_row = next(r for r in partial_meta["entries"] if r["source"].endswith("note.md"))
        n_row["excerpt"] = "观察笔记"
        n_row["metadata"] = {"venue": "观察笔记"}
        save(work / "partial_meta.json", partial_meta)
        run(plan, "--work", work, "--output", out, "--classifications", work / "partial_meta.json", "--summary")
        require(any(r["metadata"]["venue"] == "观察笔记" for r in read(work / "plan.json")["entries"]
                    if r["source"].endswith("note.md")), "G2 partial metadata applied")
        partial_cat = json.loads(json.dumps(skeleton))
        n_row2 = next(r for r in partial_cat["entries"] if r["source"].endswith("note.md"))
        n_row2["excerpt"] = "田野记录"
        n_row2["category"] = "dataset"
        save(work / "partial_cat.json", partial_cat)
        run(plan, "--work", work, "--output", out, "--classifications", work / "partial_cat.json", "--summary")
        require(any(r["review_category"]["value"] == "dataset" for r in read(work / "plan.json")["entries"]
                    if r["source"].endswith("note.md")), "G2 partial review category applied")
        require(not lib_common.has_placeholder("El estudio analiza todo el experimento y sus datos"),
                "G2 Spanish lowercase todo must not false-positive")
        rejections = 0
        for bad in ("TODO", "TBD", "待填", "这段文字不在原文中"):
            rows = json.loads(json.dumps(skeleton))
            rows["entries"][0]["excerpt"] = bad
            rows["entries"][0]["category"] = "dataset"
            save(work / "bad_classifications.json", rows)
            run(plan, "--work", work, "--output", out, "--classifications", work / "bad_classifications.json", code=2)
            rejections += 1
        for bad in ("", "TODO"):
            save(work / "bad_questions.json", [{"id": "x", "question": bad}])
            run(query, "--output", out, "--questions", work / "bad_questions.json", code=2)
            rejections += 1
        run(apply_cli, "--work", work, "--output", out, "--mode", "copy", "--max-chars", "3500")
        contract = {"additionalProperties": False,
                    "$defs": {"stats": {"type": "object", "additionalProperties": False,
                                        "properties": {"indexed": {"type": "integer", "minimum": 0},
                                                       "note": {"type": "string", "nullable": True, "minLength": None}}},
                              "label": {"type": "string", "minLength": 1}},
                    "properties": {"summary": {"allOf": [{"$ref": "#/$defs/label"}]},
                                   "stats": {"$ref": "#/$defs/stats"},
                                   "status": {"type": "string", "enum": ["ok", "incomplete"]}},
                    "required": ["summary", "stats", "status"]}
        case["output_contract"] = contract
        save(case_path, case)
        run(pack_cli, "--case", case_path, "--work", work, "--output", out,
            "--projection", json.dumps({"stats.indexed": "main_result.counts.indexed"}),
            "--summary", "--max-chars", "3500")
        result = read(out / "result.json")
        require(set(result) == {"summary", "stats", "status"}, "G3 strict projected keys")
        require(result["status"] == "incomplete" and result["stats"]["indexed"] == 2
                and result["stats"]["note"] is None, "G3 alias, ref, allOf and nullable")
        case["output_contract"] = {"additionalProperties": False, "properties": {"summary": "string"}}
        save(case_path, case)
        run(pack_cli, "--case", case_path, "--work", work, "--output", out)
        result = read(out / "result.json")
        require(set(result) == {"summary"} and "status" not in result and "case_id" not in result,
                "G3 no undeclared status or case_id")
        g4 = root / "g4"
        (g4 / "materials").mkdir(parents=True)
        (g4 / "materials" / "x.txt").write_text("Title: Gap Case", encoding="utf-8")
        save(g4 / "case.json", {"case_id": "synthetic-g4"})
        run(scan, "--input", g4 / "materials", "--work", g4 / "work", "--stdlib-only")
        sentinel = g4 / "output" / "library" / "keep.txt"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_text("materialized evidence", encoding="utf-8")
        run(pack_cli, "--case", g4 / "case.json", "--work", g4 / "work", "--output", g4 / "output", code=2)
        for name in ("result.json", "_index/validation.json", "curation_report.md", "final_reply_brief.md"):
            require((g4 / "output" / name).exists(), "G4 fallback artifact " + name)
        require(sentinel.exists(), "G4 materialized library preserved")
        diagnostics = read(g4 / "work" / "partial_diagnostics.json")
        require(diagnostics["stage"] == "partial_fallback" and diagnostics["internal_status"] == "partial",
                "G4 fallback diagnostics")
        g5 = root / "g5"
        materials = g5 / "materials"
        materials.mkdir(parents=True)
        for number in range(60):
            (materials / f"paper-{number:03d}.txt").write_text(
                f"Title: Survey Number {number}\nAuthors: Ada Chen\nYear: 2024\nKeywords: GNN\n", encoding="utf-8")
        shutil.copyfile(materials / "paper-000.txt", materials / "dup.txt")
        private = materials / "private"
        private.mkdir()
        private.chmod(0)
        g5case = {"case_id": "synthetic-g5",
                  "questions": [{"id": f"Q{n}", "question": f"Find Survey Number {n}"} for n in range(10)]
                  + [{"id": "Qx", "question": "Find unlistedxyz"},
                     {"id": "Qa", "kind": "quarantine", "question": "Audit quarantined files"},
                     {"id": "Qd", "kind": "duplicates", "question": "show duplicates"}]}
        g5case_path = g5 / "case.json"
        save(g5case_path, g5case)
        g5work, g5out = g5 / "work", g5 / "output"
        try:
            outputs = [run(scan, "--input", materials, "--case", g5case_path, "--work", g5work,
                           "--stdlib-only", "--summary", "--max-chars", "3500"),
                       run(plan, "--work", g5work, "--output", g5out, "--summary", "--max-chars", "3500"),
                       run(apply_cli, "--work", g5work, "--output", g5out, "--mode", "copy", "--max-chars", "3500"),
                       run(query, "--output", g5out, "--case", g5case_path, "--summary", "--max-chars", "3500"),
                       run(query, "--output", g5out, "--case", g5case_path, "--max-chars", "3500"),
                       run(pack_cli, "--case", g5case_path, "--work", g5work, "--output", g5out,
                           "--summary", "--max-chars", "3500"),
                       run(g5out / "rollback.py", "--dry-run", "--verify", "--max-chars", "3500")]
            for stdout in outputs:
                json.loads(stdout)
                require(len(stdout) <= 3500, "G5 bounded stdout")
            require(len(read(g5out / "_index/answers.json")) == 13, "G5 full answers on disk")
            brief = (g5out / "final_reply_brief.md").read_text(encoding="utf-8")
            require(len(brief) <= 1100, "G6 brief budget")
            for needle in ("分类", "精确重复", "有向版本/伴随边", "冲突", "回滚预检", "门禁",
                           "result.json", "_index/manifest.csv"):
                require(needle in brief, "G6 brief content " + needle)
        finally:
            private.chmod(0o700)
        return {"g1_resolve_modes": 2, "g2_rejections": rejections, "g3_contract_modes": 2,
                "g4_fallback_artifacts": 5, "g5_bounded_outputs": len(outputs), "g6_brief_chars": len(brief)}
    finally:
        locked.chmod(0o644)


def github_check():
    import urllib.request
    report = {"passed": False}
    url_file = PACKAGE / "GITHUB_URL.txt"
    if not url_file.is_file():
        report["error"] = "GITHUB_URL.txt missing"
        return report
    url = url_file.read_text(encoding="utf-8").splitlines()[0].strip()
    report["repo_url"] = url
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", url):
        report["error"] = "GITHUB_URL.txt first line is not a clean repository URL"
        return report
    owner, repo = url.rsplit("/", 2)[-2:]
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/main/SKILL.md"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            report["repo_http_status"] = response.status
        with urllib.request.urlopen(raw_url, timeout=30) as response:
            report["skill_http_status"] = response.status
            body = response.read().decode("utf-8", "replace")
        report["passed"] = (report["repo_http_status"] == 200 and report["skill_http_status"] == 200
                            and "name: literature-auto-curator" in body)
    except OSError as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdlib-only", action="store_true",
                        help="disable optional PDF extractors everywhere; core_sha256 stays identical")
    parser.add_argument("--strict-github", action="store_true",
                        help="verify the public repository and raw main/SKILL.md both return HTTP 200")
    parser.add_argument("--skip-scenarios", action="store_true", help="static compliance only")
    args = parser.parse_args()
    if args.strict_github:
        report = github_check()
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 0 if report["passed"] else 2
    if args.stdlib_only:
        ENV["LITERATURE_STDLIB_ONLY"] = "1"
        os.environ["LITERATURE_STDLIB_ONLY"] = "1"
    summary = {"static_compliance": compliance()}
    print("PASS static_compliance", flush=True)
    if not args.skip_scenarios:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="curator-check-") as temp:
            for scenario in (scenario_a, scenario_b, scenario_c, scenario_d, scenario_e, scenario_f, scenario_g):
                summary[scenario.__name__] = scenario(Path(temp) / scenario.__name__)
                print("PASS", scenario.__name__, flush=True)
        summary["core_sha256"] = hashlib.sha256(
            json.dumps(CORE, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
