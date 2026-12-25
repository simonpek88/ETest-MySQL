"""为命中原文检查表的滤芯更换前问答补齐结构化依据。"""
import re
import unicodedata

_CHECKLIST_HEADERS = {"检查项目", "检查方法", "检查标准"}
_CHECKLIST_INTENT = re.compile(r"(?:检查|核查)(?:项目|什么|哪些)|哪些.{0,8}(?:检查|核查)")
_OTHER_INTENT = re.compile(r"前后|更换后|换后|后续|(?:更换|操作|作业)(?:步骤|流程)|为什么|原因|区别|对比|比较")
_ROLE_PAIR = re.compile(r"[A-Z]岗\s*执行[，,、；;\s]+[A-Z]岗\s*复核")


def _compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def filter_checklist_device(question, station):
    """从明确的站室滤芯更换前检查问题提取设备全称。"""
    if not station or not _CHECKLIST_INTENT.search(question) or _OTHER_INTENT.search(question):
        return ""
    prefix = rf"(?:请问[，,]?)?{re.escape(station)}(?:的)?"
    device = r"([\w()\-]{1,24}?)(?:的)?滤芯"
    text = _compact(question)
    match = re.match(rf"{prefix}(?:(?:更换|换){device}|{device}(?:更换|换))(?:之前|前)", text)
    if not match:
        return ""
    name = match.group(1) or match.group(2)
    return "" if name in text[match.end():] else name


def _display_text(chunk):
    return chunk.get("original_text") or chunk.get("text", "")


def _scope_references(chunks, anchor, station):
    source = anchor["source"]
    chapter = anchor["chapter"]
    notes = [
        chunk for chunk in chunks
        if chunk.get("source") == source and chunk.get("chapter") == chapter
        and chunk.get("type") == "md_supplement"
        and chunk.get("file", "").endswith("_知识点补充.md")
    ]
    if not 1 <= len(notes) <= 5:
        return []

    note_text = _compact("\n".join(_display_text(note) for note in notes))
    related = {}
    for chunk in chunks:
        topic = chunk.get("chapter") or ""
        if chunk.get("source") != source or topic == chapter or chunk.get("section") != "目的":
            continue
        if chunk.get("type") != "clause" or not topic.startswith(station):
            continue
        subject = re.sub(r"(?:运行|使用|维护)?操作规程$", "", topic.removeprefix(station))
        subject = _compact(subject)
        if len(subject) >= 3 and subject in note_text:
            related.setdefault(topic, chunk)
    return [*notes, *related.values()] if 1 <= len(related) <= 4 else []


def inspection_checklist_context(index, question, station, source, results):
    """核对设备、岗位、表格和范围证据，条件不足时交给原问答流程。"""
    device = filter_checklist_device(question, station)
    if not device or not results:
        return []
    topic = re.compile(
        rf"{re.escape(_compact(station))}{re.escape(device)}滤芯更换(?:操作|作业)?规程"
    )
    chunks = index.chunks
    positions = {chunk["id"]: i for i, chunk in enumerate(chunks) if chunk.get("source") == source}
    for result in results:
        pos = positions.get(result.get("evidence_id"))
        if pos is None:
            continue
        anchor = chunks[pos]
        if not topic.fullmatch(_compact(anchor.get("chapter"))):
            continue
        # 无父表的命中项只能作为紧邻表格的岗位说明，避免按相同条号串到别的表。
        parent_id = anchor.get("parent_id")
        if not parent_id and pos + 1 < len(chunks):
            parent_id = chunks[pos + 1].get("parent_id")
        parent = index.parents.get(parent_id)
        if not parent or not _CHECKLIST_HEADERS.issubset(parent.get("headers") or ()):
            continue
        if not any("作业准备" in heading for heading in (parent.get("heading_path") or ())):
            continue
        rows = sorted(index.parent_rows.get(parent_id, ()), key=lambda row: row.get("row") or 0)
        if not rows or len(rows) != parent.get("row_count"):
            continue
        if [row.get("row") for row in rows] != list(range(1, len(rows) + 1)):
            continue
        if any(not all(field in _display_text(row) for field in _CHECKLIST_HEADERS) for row in rows):
            continue
        first_pos = positions.get(rows[0]["id"])
        if not first_pos:
            continue
        role = chunks[first_pos - 1]
        if role.get("type") != "clause" or not _ROLE_PAIR.search(_display_text(role)):
            continue
        group = ("source", "file", "sha256", "clause", "chapter")
        if any(item.get(key) != anchor.get(key) for item in [role, *rows] for key in group):
            continue
        scope = _scope_references(chunks, anchor, station)
        if not scope:
            continue
        return [
            {
                **{key: chunk.get(key, "") for key in ("source", "file", "clause", "chapter", "version")},
                "evidence_id": chunk["id"],
                "text": _display_text(chunk),
                "layer": "supplement" if chunk.get("type") == "md_supplement" else "evidence",
            }
            for chunk in [role, *rows, *scope]
        ]
    return []
