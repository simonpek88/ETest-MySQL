"""企业知识库历史答案的匹配范围和引用有效性。"""

import hashlib
import json
import logging
import re
from collections import defaultdict
from functools import cache, lru_cache
from pathlib import Path

from app.paths import RAG_INDEX_META

logger = logging.getLogger(__name__)
_LOCAL_WORDS = re.compile(r"本站|站内|本场|我站|我室|本室|本库|我们站")
SHARED_SCOPE = "shared"


@cache
def _rag_catalog():
    try:
        from local_rag.app.config import SETTINGS, data_path
    except (OSError, ValueError, KeyError):
        return ({"北京站": "BJ", "天津站": "TJ", "武清站": "WQ", "总控室": "ZKS"},
                {"DKZX", "GSTX", "GJBZ"}, RAG_INDEX_META, RAG_INDEX_META.with_name("chunks.json"))
    catalog = SETTINGS.get("source_catalog", [])
    stations = {item["name"]: item["code"] for item in catalog if item["type"] == "station"}
    shared = {item["code"] for item in catalog if item["type"] in ("org", "global")}
    return stations, shared, data_path("index_meta", published=True), data_path("chunks", published=True)


def normalize_qa_question(question):
    question = re.sub(r"\s+", " ", str(question or "").strip())
    question = re.sub(r"^请问[，,：:\s]*", "", question)
    return question.rstrip("？?。！! ")


def question_scope(question, station):
    stations, _, _, _ = _rag_catalog()
    mentioned = [name for name in stations if name in question]
    if len(mentioned) == 1 and not _LOCAL_WORDS.search(question):
        return f"station:{mentioned[0]}", False
    return f"station:{station}", not mentioned and not _LOCAL_WORDS.search(question)


def cited_references(answer, references):
    ranks = {int(n) for group in re.findall(r"[\[［【]([\d,，、\s]+)[\]］】]", answer)
             for n in re.findall(r"\d+", group)}
    rank_map = {ref["rank"]: ref for ref in references if ref.get("id")}
    if ranks - rank_map.keys():
        return []
    identifiers = {}
    for ref in references:
        ref_id = ref.get("id", "")
        name = ref.get("source_label", "")
        if ref_id:
            identifiers[ref_id] = ref["rank"]
            if name and "-" in ref_id:
                identifiers[f"{name}-{ref_id.split('-', 1)[1]}"] = ref["rank"]
    stations, shared, _, _ = _rag_catalog()
    prefixes = set(stations) | set(stations.values()) | shared | {"国家标准", "公司体系", "调控中心"}
    prefixes.update(value.rsplit("-", 1)[0] for value in identifiers if "-" in value)
    prefix_pattern = "|".join(re.escape(value) for value in sorted(prefixes, key=len, reverse=True))
    cited_ids = set(re.findall(rf"(?<![A-Za-z])(?:{prefix_pattern})-\d{{3,}}", answer))
    if cited_ids - identifiers.keys():
        return []
    ranks.update(identifiers[ref_id] for ref_id in cited_ids)
    return [dict(ref) for rank, ref in rank_map.items() if rank in ranks]


def answer_scope(question, station, answer, references):
    stations, shared, _, _ = _rag_catalog()
    scope, can_share = question_scope(question, station)
    sources = {ref.get("source") for ref in references}
    if (can_share and sources <= shared
            and not _LOCAL_WORDS.search(answer) and not any(name in answer for name in stations)):
        return SHARED_SCOPE
    station_name = scope.split(":", 1)[1]
    if sources - shared - {stations.get(station_name)}:
        return ""
    return scope


def _topic(chunk):
    value = chunk.get("chapter") or Path(chunk.get("file") or "").stem
    return re.sub(r"\s+", "", re.sub(r"\b\d{4}(?=\D|$)", "", value)).casefold()


@lru_cache(maxsize=1)
def _read_chunks(path, checksum):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError("知识库切片与发布元数据不一致")
    chunks = json.loads(content)
    topics = defaultdict(set)
    evidence = {}
    for chunk in chunks:
        source = chunk.get("source", "")
        file = chunk.get("file", "")
        topic = _topic(chunk)
        identity = [source, file, topic, *(chunk.get(field) for field in
                    ("clause", "section", "heading_path", "row", "version")),
                    chunk.get("original_text") or chunk.get("text", "")]
        fingerprint = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()
        topics[(topic, source)].add(fingerprint)
        evidence[chunk["id"]] = (source, file, chunk.get("sha256", ""), topic, fingerprint)
    return topics, evidence


def evidence_signature(references, scope, *, verify_ids=False):
    """引用文件和相关章节的文件版本，可跨未影响该答案的索引发布比较。"""
    if not references:
        return None
    stations, shared, metadata_path, chunks_path = _rag_catalog()
    try:
        meta = json.loads(metadata_path.read_text(encoding="utf-8"))
        topics, evidence = _read_chunks(chunks_path, meta["chunks_sha256"])
    except (OSError, ValueError, KeyError):
        logger.warning("无法核对知识库答案的引用版本", exc_info=True)
        return None
    permitted = shared | {stations.get(scope.removeprefix("station:"))}
    versions = set()
    for ref in references:
        source = ref.get("source")
        if verify_ids:
            indexed = evidence.get(ref.get("id"))
            if not indexed or indexed[:2] != (source, ref.get("file")):
                return None
            if ref.get("sha256") and ref["sha256"] != indexed[2]:
                return None
            ref["topic"], ref["evidence_fingerprint"] = indexed[3:]
        topic, fingerprint = ref.get("topic"), ref.get("evidence_fingerprint")
        if not topic or fingerprint not in topics.get((topic, source), ()):
            return None
        for applicable_source in permitted | {source}:
            versions.update(topics.get((topic, applicable_source), ()))
    digest = hashlib.sha256(json.dumps(sorted(versions), ensure_ascii=False).encode("utf-8")).hexdigest()
    return meta.get("index_id", ""), digest
