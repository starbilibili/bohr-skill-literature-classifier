"""Shared, offline parsers and filesystem primitives (Python 3.9+)."""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from html.parser import HTMLParser

CONFIG = Path(__file__).resolve().parent.parent / "config"
FIELDS = ("title", "authors", "year", "venue", "doi", "arxiv")
TEXT_LIMIT = 4 * 1024 * 1024
PDF_LIMIT = 32 * 1024 * 1024
DOI = re.compile(r"10\.\d{4,9}/[^\s<>\[\]\"{}]+", re.I)
ARXIV = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][\w.-]*/\d{7})(?:v\d+)?", re.I)
PLACEHOLDER_RE = re.compile(
    r"^\s*(?i:todo|tbd|placeholder|pending|example|n/?a|none|待填|待补充|待完善|占位符|样例|示例)\s*$"
    r"|\b(?:TODO|TBD|(?i:placeholder))\b|待填|这里填写|实际提取文本中的|请填写|请替换")
MATERIALS_KEYS = ("materials_root", "materials_dir", "input_dir", "library_root", "library_dir",
                  "corpus_dir", "source_dir", "data_dir")


def has_placeholder(value):
    if isinstance(value, str):
        return bool(value.strip()) and bool(PLACEHOLDER_RE.search(value))
    if isinstance(value, dict):
        return any(has_placeholder(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_placeholder(item) for item in value)
    return False


def make_writable(path, executable=False):
    os.chmod(path, 0o755 if executable else 0o644)


def _clip_json(value, limit):
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {key: _clip_json(item, limit) for key, item in value.items()}
    if isinstance(value, list):
        return [_clip_json(item, limit) for item in value[:max(1, limit // 40)]]
    return value


def bounded_json(obj, max_chars=3500):
    """Serialize to valid JSON within max_chars by clipping payloads, never slicing text."""
    def compact(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    text = compact(obj)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    for limit in (1600, 1000, 600, 350, 200, 120, 80, 40, 20):
        clipped = _clip_json(obj, limit)
        if isinstance(clipped, dict):
            clipped["_truncated"] = True
        text = compact(clipped)
        if len(text) <= max_chars:
            return text
    keys = sorted(obj)[:8] if isinstance(obj, dict) else []
    envelope = compact({"_truncated": True, "keys": keys})
    return envelope if len(envelope) <= max_chars else '{"_truncated":true}'


def resolve_materials_root(case_path=None, input_base=Path("/input")):
    """Deterministically derive the materials directory and harness control exclusions."""
    input_base = Path(input_base).resolve()
    case_path = Path(case_path).resolve() if case_path else None
    case, case_error = None, None
    if case_path is not None:
        try:
            case = read_json(case_path)
            if not isinstance(case, dict):
                case, case_error = None, "case.json is not a JSON object"
        except (OSError, ValueError) as exc:
            case_error = f"{type(exc).__name__}: {exc}"
    resolved = None
    if case:
        for key in MATERIALS_KEYS:
            value = case.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            candidate = Path(value)
            options = [candidate] if candidate.is_absolute() else [
                (case_path.parent / candidate) if case_path else None, input_base / candidate]
            resolved = next((option.resolve() for option in options
                             if option is not None and option.is_dir()), None)
            if resolved:
                break
    if resolved is None:
        resolved = (input_base / "materials") if (input_base / "materials").is_dir() else input_base
    named_materials = set()
    if case:
        for key in ("materials", "input_files", "files", "source_files"):
            value = case.get(key)
            if isinstance(value, list):
                named_materials.update(item for item in value if isinstance(item, str))
    auto_excludes = []
    if case_path and case_path.parent == resolved and case_path.name not in named_materials:
        auto_excludes.append(case_path.name)
    if resolved == input_base and (resolved / "task.md").is_file() and "task.md" not in named_materials:
        auto_excludes.append("task.md")
    return {"materials_root": resolved, "auto_excludes": sorted(set(auto_excludes)),
            "case": case, "case_error": case_error, "input_base": input_base}


def write_partial_diagnostics(work, payload):
    write_json(Path(work) / "partial_diagnostics.json", payload)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def write_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
        try:
            temp.write(value.encode("utf-8"))
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            make_writable(staged)
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def write_json(path, value):
    write_text(path, json_text(value))


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _hash(stream)


def _hash(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def secure_path(root, relative):
    """Reject absolute paths, traversal and existing symlink components."""
    root = Path(root)
    path = Path(relative)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError(f"unsafe relative path: {relative!r}")
    result = root
    for part in path.parts:
        result = result / part
        if result.is_symlink():
            raise ValueError(f"symlink in path: {relative!r}")
    return result


def file_matches(path, digest):
    return stat.S_ISREG(path.lstat().st_mode) and sha256(path) == digest if path.exists() else False


def inspect_file(path):
    info = path.lstat()
    return {"mode": oct(stat.S_IMODE(info.st_mode)), "size": info.st_size,
            "readable_mode": bool(info.st_mode & 0o444)}


def canonical(value):
    return unicodedata.normalize("NFKC", str(value)).casefold()


def identity(value):
    return re.sub(r"[^\w]+|_", "", canonical(value), flags=re.UNICODE)


def portable(value):
    return unicodedata.normalize("NFKC", value).casefold().rstrip(". ")


def clean_component(value, limit=144):
    value = unicodedata.normalize("NFC", str(value))
    value = "".join("_" if c in '<>:"/\\|?*' or unicodedata.category(c).startswith("C") else c for c in value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    value = value.encode("utf-8")[:limit].decode("utf-8", "ignore").rstrip(" .")
    value = value or "untitled"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", value.split(".")[0], re.I):
        value = "_" + value
    return value


def normalized_doi(value):
    match = DOI.search(str(value))
    if not match:
        return None
    doi = match[0].rstrip(".,;:。，；：）").lower()
    while doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1]
    return doi or None


def normalized_arxiv(value):
    match = ARXIV.search(str(value))
    return match[0].lower() if match else None


def arxiv_family(value):
    return re.sub(r"v\d+$", "", value) if value else None


def label_map():
    # JSON is a valid YAML 1.2 subset, so a standard-library reader suffices.
    return read_json(CONFIG / "taxonomy_rules.yaml")


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16", []
    try:
        value = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        for encoding in ("gb18030", "cp1252", "latin-1"):
            try:
                return data.decode(encoding), encoding, ["encoding_inferred"]
            except UnicodeDecodeError:
                continue
    marker = re.compile(r"[ÃÂâðæåç]|[\x80-\x9f]")
    if len(marker.findall(value)) >= 2 or re.search(r"[ÃÂ][\u0080-\u00bf]", value):
        for encoding in ("cp1252", "latin-1"):
            try:
                corrected = value.encode(encoding).decode("utf-8")
            except (UnicodeError, LookupError):
                continue
            if corrected != value and len(marker.findall(corrected)) < len(marker.findall(value)):
                return corrected, "utf-8", ["mojibake_repaired_on_read"]
        if re.search(r"Ã.|Â.|â[€\x80-\x9f]|[\x80-\x9f]", value):
            return value, "utf-8", ["possible_mojibake"]
    return value, "utf-8", []


def blank_metadata():
    return dict.fromkeys(FIELDS)


def field_value(key, value):
    if not value:
        return None
    if key == "authors":
        values = value if isinstance(value, list) else re.split(r"\s+and\s+|[;；]", str(value))
        names = [v.strip() for v in values if isinstance(v, str) and v.strip()]
        return names or None
    if key == "doi":
        return normalized_doi(value)
    if key == "arxiv":
        return normalized_arxiv(value)
    if key == "year":
        match = re.search(r"(?<!\d)(?:18|19|20|21)\d{2}(?!\d)", str(value))
        return int(match[0]) if match else None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value if value and canonical(value) not in {"untitled", "unknown", "n/a", "null", "未知"} else None


FIELD_ALIASES = {
    "title": ("title", "标题", "题名"),
    "authors": ("authors", "author", "creator", "作者"),
    "year": ("year", "date", "publication year", "年份"),
    "venue": ("venue", "journal", "booktitle", "期刊", "会议"),
    "doi": ("doi",),
    "arxiv": ("arxiv", "arxiv id", "eprint"),
}
KEY_FIELDS = {canonical(alias): key for key, aliases in FIELD_ALIASES.items() for alias in aliases}


def set_field(meta, evidence, key, raw, locator):
    value = field_value(key, raw)
    if value is not None and meta[key] is None:
        meta[key] = value
        evidence[key] = {"locator": locator, "excerpt": str(raw)[:300]}


def text_fields(text, meta, evidence, locator, allow_heading=True):
    for number, line in enumerate(text.splitlines()[:100], 1):
        clean = line.strip().lstrip("# ").strip()
        match = re.match(r"([^:：]{1,25})\s*[:：]\s*(.+)", clean)
        if match:
            key = KEY_FIELDS.get(canonical(match[1].strip()))
            if key:
                set_field(meta, evidence, key, match[2], f"{locator}:line {number}")
        elif allow_heading and number == 1 and line.startswith("# "):
            set_field(meta, evidence, "title", clean, f"{locator}:line {number}")
        if number <= 25 and re.fullmatch(r"https?://(?:dx\.)?doi\.org/\S+", clean, re.I):
            set_field(meta, evidence, "doi", clean, f"{locator}:line {number}")


PDF_LITERAL = rb"\((?:\\.|[^()\\]|\((?:\\.|[^()\\])*\))*\)"
PDF_STRING = PDF_LITERAL + rb"|<[0-9a-fA-F\s]+>"


def pdf_string(token):
    if token.startswith(b"<"):
        digits = re.sub(rb"\s", b"", token[1:-1])
        raw = bytes.fromhex((digits + (b"0" if len(digits) % 2 else b"")).decode("ascii"))
    else:
        mapping = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                   b"\r": b"", b"\n": b"", b"\r\n": b""}

        def unescape(match):
            value = match[1]
            if re.fullmatch(rb"[0-7]{1,3}", value):
                return bytes([int(value, 8) % 256])
            return mapping.get(value, value)

        raw = re.sub(rb"\\([0-7]{1,3}|\r\n|[\s\S])", unescape, token[1:-1])
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def pdf_stream_text(data):
    strings = []
    for block in re.findall(rb"\bBT\s+(.*?)\s+ET\b", data, re.S):
        for match in re.finditer(rb"(\[(?:[^\[\]()<>]|" + PDF_STRING + rb")*\]|" + PDF_STRING +
                                 rb")\s*(?:Tj\b|TJ\b|'|\")", block, re.S):
            line = "".join(pdf_string(token) for token in re.findall(PDF_STRING, match[1], re.S))
            if line.strip():
                strings.append(line.strip())
            if len(strings) >= 500:
                return "\n".join(strings)
    return "\n".join(strings)


def pdf_streams(data):
    cursor = 0
    for match in re.finditer(rb">>[ \t\r\n]*stream(?:\r\n|\r|\n)", data):
        if match.start() < cursor:
            continue
        start = data.rfind(b"<<", max(cursor, match.start() - 8192), match.start())
        if start < 0:
            continue
        dictionary = data[start:match.start()]
        length = re.search(rb"/Length\s+(\d{1,9})(?!\d)(?!\s+\d+\s+R)", dictionary)
        if length:
            end = match.end() + int(length[1])
            marker = re.match(rb"[\r\n]*endstream\b", data[end:end+32])
            if marker:
                cursor = end + marker.end()
                yield start, dictionary, data[match.end():end]
                continue
        end = data.find(b"endstream", match.end())
        if end >= 0:
            cursor = end + len(b"endstream")
            yield start, dictionary, data[match.end():end]


def enhanced_pages(path):
    if shutil.which("pdftotext"):
        try:
            proc = subprocess.run(["pdftotext", "-f", "1", "-l", "5", "-layout", str(path), "-"],
                                  capture_output=True, timeout=12, check=True)
            yield "pdftotext", proc.stdout[:100000].decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        yield "pypdf", "\f".join((page.extract_text() or "")[:24000] for page in reader.pages[:5])
    except Exception:
        pass  # Optional readers may raise format-specific exceptions.
    try:
        import fitz
        with fitz.open(str(path)) as document:
            yield "fitz", "\f".join(document[i].get_text() for i in range(min(len(document), 5)))
    except Exception:
        pass


def garbled(text):
    bad = sum(c == "\ufffd" or not c.isprintable() and not c.isspace() or
              unicodedata.category(c) == "Co" for c in text)
    return bad > len(text) * 0.05 or text.count("(cid:") >= 3 or bool(re.search(r"(?:Ã.|Â.){3}", text))


def xmp_fields(data, meta, evidence, details):
    packet = re.search(rb"<((?:[\w.-]+:)?(?:xmpmeta|RDF))\b[^>]*>.*?</\1\s*>", data, re.S)
    if not packet or re.search(rb"<!\s*(DOCTYPE|ENTITY)", packet[0], re.I):
        return
    try:
        root = ET.fromstring(packet[0])
    except (ValueError, ET.ParseError, LookupError):
        return
    fields = {"title": "title", "creator": "authors", "author": "authors", "doi": "doi",
              "publicationname": "venue", "publicationdate": "year", "date": "year", "arxiv": "arxiv"}
    for element in root.iter():
        values = [item.text.strip() for item in element.iter() if item.tag.endswith("}li") and item.text]
        if not values and element.text and element.text.strip():
            values = [element.text.strip()]
        for tag, items in [(element.tag, values), *((k, [v]) for k, v in element.attrib.items())]:
            key = tag.split("}")[-1].lower()
            if not items or key not in fields and key not in {"subject", "keywords", "identifier", "createdate"}:
                continue
            details.setdefault("xmp", {})[key] = items
            field = fields.get(key)
            if key == "identifier" and normalized_doi(items[0]):
                field = "doi"
            if field:
                set_field(meta, evidence, field, items if field == "authors" else items[0], "PDF XMP " + key)


def front_matter(text):
    return re.split(r"(?im)^\s*(?:\d+\.?\s*)?(?:references\b|bibliography\b|参考文献)", text, 1)[0]


def inspect_pdf(path, size, optional_tool=True):
    use_optional = optional_tool and os.environ.get("LITERATURE_STDLIB_ONLY") != "1"
    meta, evidence = blank_metadata(), {}
    with path.open("rb") as stream:
        head = stream.read(min(size, PDF_LIMIT))
        stream.seek(max(0, size - 65536))
        tail = stream.read()
    details = {"header": bool(re.search(rb"%PDF-\d\.\d", head[:1024])),
               "eof": b"%%EOF" in tail[-2048:],
               "encrypted": bool(re.search(rb"/Encrypt\s*(?:\d+\s+\d+\s+R|<<)", head + tail)),
               "image": bool(re.search(rb"/Subtype\s*/Image\b|\bBI\s+/[WH]\b", head)),
               "text_layer": False, "inspection_limited": size > PDF_LIMIT, "extractor": "stdlib"}
    if not details["header"] or not details["eof"]:
        return meta, evidence, "", "corrupt_pdf", details
    if details["encrypted"]:
        return meta, evidence, "", "encrypted_pdf", details
    extracted = []
    xmp_fields(head, meta, evidence, details)
    first_refs = []
    # Follow the first child of the page tree, independent of object storage order.
    objects = {m[1]: m.end() - 2 for m in re.finditer(rb"(?<!\d)(\d{1,10})\s+\d{1,5}\s+obj\s*<<", head)}
    root_ref = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", head)
    seen = set()
    page = None
    while root_ref and root_ref[1] in objects and root_ref[1] not in seen:
        seen.add(root_ref[1])
        offset = objects[root_ref[1]]
        end = head.find(b"endobj", offset)
        obj = head[offset:end] if end >= 0 else b""
        if re.search(rb"/Type\s*/Page\b", obj):
            page = obj
            break
        root_ref = re.search(rb"/Kids\s*\[\s*(\d+)\s+\d+\s+R", obj)
    if page is None and not seen:
        fallback = re.search(rb"/Type\s*/Page\b(.*?)endobj", head, re.S)
        page = fallback[0] if fallback else None
    if page:
        content = re.search(rb"/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)", page, re.S)
        if content:
            first_refs = re.findall(rb"(\d+)\s+\d+\s+R", content[1])
    page_streams = {objects[ref]: ref for ref in first_refs if ref in objects}
    first_text = {}
    scanned = 0
    for offset, dictionary, data in pdf_streams(head):
        if b"/Image" in dictionary or b"/Font" in dictionary and b"/Length1" in dictionary:
            continue
        if re.search(rb"/Filter\b", dictionary):
            if not re.search(rb"/Filter\s*(?:/FlateDecode\b|\[\s*/FlateDecode\s*\])", dictionary):
                continue
            try:
                data = zlib.decompressobj().decompress(data, TEXT_LIMIT)
            except zlib.error:
                continue
        scanned += len(data)
        if b"/Metadata" in dictionary or b"/XML" in dictionary:
            xmp_fields(data, meta, evidence, details)
        fragment = pdf_stream_text(data)
        extracted.append(fragment)
        if offset in page_streams:
            first_text[page_streams[offset]] = fragment
        if scanned >= PDF_LIMIT:
            details["inspection_limited"] = True
            break
    text = "\n".join(filter(None, extracted))[:24000]
    first = "\n".join(first_text.get(ref, "") for ref in first_refs) if first_refs or seen else next(filter(None, extracted), "")
    if use_optional and (len(text) < 80 or not first.strip() or garbled(text) or garbled(first)):
        for tool, candidate in enhanced_pages(path):
            candidate = candidate[:24000].strip(" \n\r\t")
            if candidate.strip() and not garbled(candidate) and (garbled(text) or garbled(first) or not first.strip() or len(candidate.strip()) >= len(text)):
                first = candidate.partition("\f")[0]
                text = candidate.strip(" \t\r\n")
                details["extractor"] = tool
                if len(text) >= 80:
                    break
    details["text_layer"] = bool(text)
    # PDF Info is used only when the trailer actually points to the object.
    info_ref = list(re.finditer(rb"/Info\s+(\d+\s+\d+)\s+R", head + tail))
    if info_ref:
        ref = re.sub(rb"\s+", rb"\\s+", info_ref[-1][1])
        info = re.search(rb"(?m)(?:^|[\r\n])\s*" + ref + rb"\s+obj\b(.*?)endobj", head, re.S)
        if not info and size > PDF_LIMIT:
            info = re.search(rb"(?m)(?:^|[\r\n])\s*" + ref + rb"\s+obj\b(.*?)endobj", tail, re.S)
        if info:
            for name in ("Title", "Author", "CreationDate", "Subject", "Keywords"):
                found = re.search(rb"/" + name.encode() + rb"\s*(" + PDF_STRING + rb")", info[1], re.S)
                if found:
                    raw = pdf_string(found[1])
                    details.setdefault("info", {})[name] = raw
                    if name in ("Title", "Author"):
                        set_field(meta, evidence, KEY_FIELDS[name.lower()], raw, "PDF Info /" + name)
    if not text.strip() or garbled(text):
        reason = "scanned_no_text" if not text and details["image"] and not details["inspection_limited"] else "pdf_text_unavailable"
        return meta, evidence, "", reason, details
    front = front_matter(first[:24000])
    locator = "PDF first page"
    for n, line in enumerate(front.splitlines(), 1):
        for field, pattern in (("doi", r"(?:\bdoi\s*[:：]|doi\.org/)\s*(" + DOI.pattern + ")"),
                               ("arxiv", r"\barxiv\s*[:：]\s*(" + ARXIV.pattern + ")")):
            match = re.search(pattern, line, re.I)
            if match:
                set_field(meta, evidence, field, match[1], f"{locator}:line {n}")
    text_fields(front, meta, evidence, locator, allow_heading=False)
    return meta, evidence, text, "ok", details


def pdf_like(path, extension):
    with path.open("rb") as stream:
        return extension == ".pdf" or b"%PDF-" in stream.read(1024)


def docx_content(path):
    parts = {}
    with zipfile.ZipFile(path) as archive:
        for name in ("word/document.xml", "docProps/core.xml"):
            if name not in archive.namelist() and name.startswith("docProps"):
                continue
            with archive.open(name) as stream:
                data = stream.read(TEXT_LIMIT + 1)
            if len(data) > TEXT_LIMIT or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data, re.I):
                raise ValueError(f"unsupported XML in {name}")
            parts[name] = ET.fromstring(data)
    document = parts["word/document.xml"]
    word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    text = "\n".join("".join(x.text or "" for x in p.iter(word + "t")) for p in document.iter(word + "p"))
    props = {}
    for element in parts.get("docProps/core.xml", []):
        name = element.tag.split("}")[-1]
        if name in ("title", "creator"):
            props[KEY_FIELDS[name]] = element.text
    return text, props


BIB_START = re.compile(r"@(\w+)\s*([({])\s*([^,\s]+)\s*,", re.I)


def bib_records(text):
    for match in BIB_START.finditer(text):
        if match[1].lower() in {"comment", "preamble", "string"}:
            continue
        cursor = match.end()
        fields = {}
        while True:
            field = re.match(r"\s*,?\s*([\w-]+)\s*=\s*", text[cursor:])
            if not field:
                break
            start = cursor + field.end()
            opening = text[start:start+1]
            end = start
            if opening in ('"', "{"):
                depth, end = 0, start + 1
                while end < len(text):
                    ch = text[end]
                    if ch == "\\":
                        end += 2
                        continue
                    if depth == 0 and ch == ('"' if opening == '"' else "}"):
                        break
                    depth += (ch == "{") - (ch == "}")
                    end += 1
                value = text[start + 1:end].replace("{", "").replace("}", "")
                cursor = end + 1
            else:
                bare = re.match(r"[^,}\)\s]+", text[start:])
                if not bare:
                    break
                value = bare[0]
                cursor = start + bare.end()
                if not value.isdigit():
                    continue
            fields[field[1].lower()] = value
        yield match[3], fields


def ris_records(text):
    key_map = {"TI": "title", "T1": "title", "AU": "authors", "A1": "authors", "PY": "year",
               "Y1": "year", "JO": "venue", "JF": "venue", "T2": "venue", "DO": "doi",
               "L1": "file", "ID": "alias"}
    record = {}
    for line in text.splitlines():
        match = re.match(r"([A-Z0-9]{2})\s+-\s*(.*)", line)
        if not match:
            continue
        tag, value = match.groups()
        if tag in ("TY", "ER"):
            if record:
                yield str(record.get("alias", "")), record
            record = {}
        elif tag in key_map:
            key = key_map[tag]
            if key == "authors":
                record.setdefault(key, []).append(value)
            else:
                record.setdefault(key, value)
    if record:
        yield str(record.get("alias", "")), record


CATALOGS = {".bib", ".ris", ".csv", ".tsv", ".json", ".enw", ".nbib"}
DOCUMENTS = {".md", ".txt", ".markdown", ".tex", ".html", ".htm", ".xml", ".yaml", ".yml"}


class ArticleHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks, self.props = [], {}
        self.skip = self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.skip = True
        if tag == "title":
            self.in_title = True
        if tag in ("p", "div", "br", "h1", "h2", "title", "li"):
            self.chunks.append("\n")
        if tag == "meta":
            a = dict(attrs)
            name = canonical(a.get("name", "")).removeprefix("citation_").removeprefix("dc.")
            if a.get("content"):
                self.props.setdefault(name, []).append(a["content"])

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip = False
        if tag == "title":
            self.in_title = False
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.chunks.append(data)
            if self.in_title:
                self.props.setdefault("title", []).append(data)


def document_text(text, ext, meta, evidence):
    props = {}
    if ext in {".htm", ".html"}:
        parser = ArticleHTML()
        parser.feed(text)
        parser.close()
        props = parser.props
        text = "".join(parser.chunks)
    elif ext == ".xml":
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
            raise ValueError("unsupported XML declaration")
        root = ET.fromstring(text)
        for elem in root.iter():
            name = elem.tag.split("}")[-1].lower()
            if elem.text and elem.text.strip():
                props.setdefault(name, []).append(elem.text.strip())
        text = "\n".join(root.itertext())
    elif ext == ".tex":
        for name, val in re.findall(r"\\(title|author|date|doi|keywords)\s*\{((?:[^{}]|\{[^{}]*\})*)\}",
                                    text.split(r"\begin{thebibliography}")[0]):
            props.setdefault(name, []).extend(val.strip() for val in val.split(r"\and"))
    elif ext in {".yaml", ".yml"}:
        # Only flat scalars and simple lists. Never evaluate YAML tags or includes.
        for line in text.splitlines():
            m = re.match(r"^([\w -]+):\s*(.+)", line)
            if m and not m[2].startswith(("!", "&", "*", ">", "|")):
                value = m[2].strip()
                values = value[1:-1].split(",") if value.startswith("[") and value.endswith("]") else [value]
                props[m[1].strip().lower()] = [v.strip().strip("\"'") for v in values]
    for name, values in props.items():
        name = {"journal_title": "journal", "publication_date": "date", "article-title": "title",
                "journal-title": "journal"}.get(name, name)
        field = KEY_FIELDS.get(name)
        if field:
            set_field(meta, evidence, field, values if field == "authors" else values[0], ext + " " + name)
        elif name in ("keywords", "关键词"):
            text = "Keywords: " + "; ".join(values) + "\n" + text
    return text


def tagged_records(text, ext):
    if ext == ".enw":
        pattern = r"^%(\S)\s+(.+)"
        mapping = {"T": "title", "A": "authors", "D": "year", "J": "venue", "R": "doi",
                   "K": "keywords", ">": "file", "F": "alias"}
    else:
        pattern = r"^([A-Z0-9]{2,4})\s*-\s*(.+)"
        mapping = {"PMID": "alias", "TI": "title", "AU": "authors", "FAU": "full_authors",
                   "DP": "year", "JT": "venue", "AID": "doi", "LID": "doi", "OT": "keywords"}
    record = {}
    for line in [*text.splitlines(), ""]:
        match = re.match(pattern, line)
        if not line.strip() or match and match[1] in ("0", "PMID"):
            if record:
                if "full_authors" in record:
                    record["authors"] = record.pop("full_authors")
                yield str(record.get("alias", "")), record
                record = {}
        if match and match[1] in mapping:
            name, value = mapping[match[1]], match[2]
            if name in ("authors", "full_authors", "keywords"):
                record.setdefault(name, []).append(value)
            elif name != "doi" or normalized_doi(value):
                record.setdefault(name, value)


def structured_records(text, extension):
    if extension == ".bib":
        return list(bib_records(text))
    if extension == ".ris":
        return list(ris_records(text))
    if extension in {".enw", ".nbib"}:
        return [(key or str(i), row) for i, (key, row) in enumerate(tagged_records(text, extension), 1)]
    if extension in {".csv", ".tsv"}:
        reader = csv.DictReader(io.StringIO(text), delimiter="\t" if extension == ".tsv" else ",")
        return [(str(n), {k: v for k, v in row.items() if k}) for n, row in enumerate(reader, 2)]
    data = json.loads(text)
    if isinstance(data, dict):
        data = next((data[k] for k in ("records", "items", "references", "aliases") if isinstance(data.get(k), list)), [data])
    return [(str(n), record) for n, record in enumerate(data, 1) if isinstance(record, dict)] if isinstance(data, list) else []


def parse_file(path, size, optional_tool=True):
    extension = path.suffix.lower()
    meta, evidence, records, text, warnings, details = blank_metadata(), {}, [], "", [], {}
    kind = extension.lstrip(".") or "unknown"
    reason = "ok"
    try:
        if pdf_like(path, extension):
            kind = "pdf"
            meta, evidence, text, reason, details = inspect_pdf(path, size, optional_tool)
        elif extension == ".docx":
            text, props = docx_content(path)
            for key, value in props.items():
                set_field(meta, evidence, key, value, "docProps/core.xml")
            text_fields(text, meta, evidence, "word/document.xml")
        elif extension in CATALOGS | DOCUMENTS:
            with path.open("rb") as stream:
                data = stream.read(TEXT_LIMIT + 1)
            if len(data) > TEXT_LIMIT:
                warnings.append("parse_size_limit")
                data = data[:TEXT_LIMIT]
            if b"\x00" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                raise ValueError("binary data in text file")
            text, details["encoding"], flags = decode_text(data)
            warnings.extend(flags)
            if "possible_mojibake" in flags:
                reason = "text_encoding_uncertain"
            elif extension in CATALOGS:
                if "parse_size_limit" not in warnings:
                    records = structured_records(text, extension)
            else:
                text = document_text(text, extension, meta, evidence)
                text_fields(front_matter(text), meta, evidence, "decoded text")
        else:
            reason = "unsupported_format"
    except (ValueError, OSError, ET.ParseError, zipfile.BadZipFile, RuntimeError, NotImplementedError, LookupError, csv.Error) as exc:
        warnings.append(type(exc).__name__)
        reason = "parse_failed"
    return {"file_type": kind, "metadata": meta, "field_evidence": evidence, "records": records,
            "text_excerpt": text[:12000], "warnings": warnings, "inspection": details, "parse_status": reason}
