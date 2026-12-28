# -*- coding: utf-8 -*-
"""索引构建与混合检索：dense + BM25 + RRF + Reranker。"""
import hashlib
import json
import logging
import math
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

import jieba
import numpy as np
from rank_bm25 import BM25Okapi

from .config import CONFIG_DIR, SETTINGS, data_path
from .index_files import sha256_file
from .ingest import build_chunks_with_parents, load_table_parents, save_table_parents
from .models import get_models

logger = logging.getLogger(__name__)


@contextmanager
def _qa_search_phase(phase, enabled):
    if not enabled:
        yield
        return
    started_at = time.perf_counter()
    status = "error"
    try:
        yield
        status = "ok"
    finally:
        logger.info("knowledge_qa phase=%s duration_ms=%.1f status=%s",
                    phase, (time.perf_counter() - started_at) * 1000, status)

TOKEN_RE = re.compile(r"\d+(?:\.\d+)*\s*[a-zA-Z%℃]*|[a-zA-Z]+|[\u4e00-\u9fff]+")
_CONFIG_DIR = CONFIG_DIR
INDEX_FORMAT = 1

# 纯标题块识别：文本只是章节/附件标题、没有正文。用于检索时过滤，避免
# 重复标题（如多份“附件6：…通讯故障应急处置方案”）靠词面相似度挤占 TopK。
_TITLE_NUM_RE = re.compile(
    r"^(?:\d+(?:\.\d+)+(?!\d)|\d+\s|附件\s*[：:]?\s*(?:\d+|[一二三四五六七八九十]+)"
    r"|附件[一二三四五六七八九十]+|附录\s*[A-Za-z一二三四五六七八九十]?"
    r"|第[一二三四五六七八九十]+[章节]|目\s*录)"
)


def _norm_title(s):
    return re.sub(r"[\s\W_]+", "", str(s or "")).lower()


def _searchable_options(options):
    """保留含实际检索内容的选项，跳过纯粹的全选/元选项。"""
    result, seen = [], set()
    for value in options or []:
        text = str(value or "").strip()
        key = _norm_title(text)
        if not key or key in seen:
            continue
        if re.fullmatch(r"(?:以上|上述|前述|全部)(?:选项|各项)?(?:均|都|全|全部)?(?:是|不是|正确|错误|不正确|符合|不符合|属于|不属于)", key):
            continue
        seen.add(key)
        result.append(text)
    return result


def _option_covered(option, texts):
    """仅用文本覆盖决定是否需要补召回，不判断选项正误。"""
    key = _norm_title(option)
    if any(key in text for text in texts):
        return True
    if len(key) < 8:
        return False
    pairs = {key[i:i + 2] for i in range(len(key) - 1)}
    return any(sum(pair in text for pair in pairs) / len(pairs) >= 0.8 for text in texts)


def _fuse_ranks(dense_idx, bm25_idx, k, bm25_weight):
    scores = {}
    for rank, idx in enumerate(dense_idx, 1):
        scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank)
    for rank, idx in enumerate(bm25_idx, 1):
        scores[idx] = scores.get(idx, 0.0) + bm25_weight / (k + rank)
    return scores


def _is_title_only_chunk(chunk):
    """判断切片是否为空壳标题块（只含章节/附件标题，无正文语句）。

    保守规则：长度短、不含句读（。；，！？）、不含表格符号，且文本等于
    clause/section/heading_path 标题或符合编号标题格式；多行时要求每行都是标题。
    """
    raw = str(chunk.get("text") or "").strip()
    if not raw or len(raw) > 60:
        return False
    if re.search(r"[。；;，,！？!?]", raw) or re.search(r"[√○×]", raw):
        return False
    t = _norm_title(raw)
    if not t:
        return False
    cl = _norm_title(chunk.get("clause", ""))
    sec = _norm_title(chunk.get("section", ""))
    variants = {_norm_title(h) for h in (chunk.get("heading_path") or []) if _norm_title(h)}
    if cl:
        variants.add(cl)
    if sec:
        variants.add(sec)
    if cl and sec:
        variants.add(cl + sec)
    if t in variants:
        return True
    if not _TITLE_NUM_RE.match(raw) or len(t) > 45:
        return False
    lines = [_norm_title(x) for x in raw.splitlines() if x.strip()]
    if len(lines) > 1:
        # 多行标题块：只接受每一行都像标题（编号标题或元数据标题），
        # 避免把“标题 + 参与人员/编号”这类附带正文信息的块误判为纯标题。
        return all(
            (ln in variants) or bool(_TITLE_NUM_RE.match(x.strip()))
            for x, ln in zip([y for y in raw.splitlines() if y.strip()], lines, strict=True)
        )
    return True


# 依据层：带真实条款锚点的原文块；讲解层：人工解析/知识点补充等总结块
_CLAUSE_ANCHOR_RE = re.compile(
    r"(?:§\s*)?(\d+(?:\.\d+){1,5}|[A-Za-z]\.\d+(?:\.\d+)*)"
)


def _is_supplement_chunk(chunk):
    """判断是否讲解层切片（人工解析、知识点补充、知识点标题）。"""
    doc_type = str(chunk.get("doc_type", "")).strip()
    chunk_type = str(chunk.get("type", "")).strip()
    clause = str(chunk.get("clause", "")).strip()
    return (
        doc_type == "ai_supplement"
        or chunk_type == "md_supplement"
        or clause.startswith("知识点")
    )


def _is_evidence_chunk(chunk):
    """判断是否可作为条款依据的原文块。"""
    if _is_supplement_chunk(chunk):
        return False
    clause = str(chunk.get("clause", "")).strip()
    return bool(_CLAUSE_ANCHOR_RE.search(clause))


def _limit_supplement(indices, chunks, max_supplement):
    """依据层优先，讲解层按配额靠后。"""
    if max_supplement is None:
        return list(indices)
    evidence = [i for i in indices if _is_evidence_chunk(chunks[i])]
    supplement = [i for i in indices if _is_supplement_chunk(chunks[i])]
    known = set(evidence) | set(supplement)
    other = [i for i in indices if i not in known]
    return evidence + other + supplement[:max_supplement]


def _fill_rerank_pool(ordered, chunks, max_cand, max_supplement, protected=()):
    """重排候选池满额截取。

    ordered 前部为保护项（Dense/选项保护），必须直通重排且置于最前；
    其余候选按依据层→其他层→讲解层（受 max_supplement 配额）排列，
    被讲解层配额截掉的空位用后续非讲解层候选按原序补齐，保持满额。
    """
    protected = set(protected)
    keep = ordered[:len(protected)]
    rest = ordered[len(protected):]
    kept = _limit_supplement(rest, chunks, max_supplement)
    cand = list(keep) + kept
    if len(cand) < max_cand:
        kept_set = set(kept)
        cand.extend(
            i for i in rest
            if i not in kept_set and not _is_supplement_chunk(chunks[i])
            and len(cand) < max_cand
        )
    return cand[:max_cand]


def _parent_merge_final(ordered, chunks, top_k):
    """父表归并：同一父表的多行只占一个 TopN 名额，空出的名额由后续候选顺延补足。

    ordered 为已按最终分数定序的候选 idx（调用方已保证讲解层配额）。
    每遇到一个新父表取该组首个 idx 作为代表，组内其余候选行作为合并出处保留；
    直到凑满 top_k 个组或候选耗尽。返回 [(primary_idx, [组内 idx...]), ...]。
    """
    seen_parents = set()
    by_parent = {}
    for i in ordered:
        pid = str(chunks[i].get("parent_id") or "")
        if pid:
            by_parent.setdefault(pid, []).append(i)
    groups = []
    for i in ordered:
        if len(groups) >= top_k:
            break
        pid = str(chunks[i].get("parent_id") or "")
        if pid:
            if pid in seen_parents:
                continue
            seen_parents.add(pid)
            members = list(by_parent[pid])
        else:
            members = [i]
        groups.append((i, members))
    return groups


def _build_rerank_instruction(source="", chapter_hint="", sources=None, weights=None):
    """构造重排专用指令：提示 CrossEncoder 优先站室/岗位/设备/操作条件/条款层级一致。

    指令拼在 rerank query 前面，作为语义上下文而非硬过滤；无任何可提示信息时返回空串。
    """
    parts = ["请判断下面条款与题干的匹配程度，优先匹配："]
    priorities = ["同一站室的岗位职责与操作要求", "相同设备与操作条件（工况、压力、液位等）",
                  "条款层级与题干索问内容一致（依据层原文优先于讲解层）"]
    station_name = _station_name_for(source, sources, weights)
    if station_name:
        parts.append(f"站室：{station_name}；")
    if chapter_hint:
        parts.append(f"章节：{chapter_hint}；")
    parts.append("匹配要点：")
    parts.append("；".join(priorities) + "。")
    return " ".join(parts)


def _station_name_for(source="", sources=None, weights=None):
    """从检索请求的 source/sources/weights 推出中文站室名（仅用于指令提示）。"""
    candidates = []
    if source:
        candidates.append(str(source))
    if sources:
        candidates.extend(str(s) for s in sources)
    if isinstance(weights, dict):
        candidates.extend(str(k) for k in weights)
    names = SETTINGS.get("sources") or {}
    result = []
    for code in candidates:
        name = names.get(code) or (code if not re.fullmatch(r"[A-Z]{2,6}", code) else "")
        if name and name not in result:
            result.append(name)
    return "、".join(result[:3])


def _read_synonym_groups(path):
    """读取业务同义词表；每组内任意词出现即以同组其它词扩展检索文本。"""
    if not path.exists():
        return []
    groups = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        words = [w.strip() for w in line.split(",") if w.strip()]
        unique = []
        for w in words:
            if w not in unique:
                unique.append(w)
        if len(unique) > 1:
            groups.append(unique)
    return groups


_SYNONYM_GROUPS = _read_synonym_groups(_CONFIG_DIR / "synonyms.txt")


def expand_synonyms(text):
    """把文本中命中的业务同义词补齐到同组其它写法，只作用于检索侧。

    用于 query（不改变文档向量/原文证据），让"防护镜"能命中正文里的"防护眼镜"。
    """
    text = str(text or "")
    if not text or not _SYNONYM_GROUPS:
        return text
    extra = []
    for group in _SYNONYM_GROUPS:
        if any(word in text for word in group):
            for word in group:
                if word not in text and word not in extra:
                    extra.append(word)
    return (text + " " + " ".join(extra)).strip() if extra else text


def _read_term_file(path):
    if not path.exists():
        return [], ""
    raw = path.read_bytes()
    terms = [line.strip() for line in raw.decode("utf-8").splitlines()
             if line.strip() and not line.startswith("#")]
    return terms, hashlib.sha256(raw).hexdigest()


class TokenizerSnapshot:
    """每次构建 Index 独立加载词表，reload 即生效且不叠加全局词典。"""

    def __init__(self, config_dir=_CONFIG_DIR):
        d = Path(config_dir)
        userdict, self.userdict_sha256 = _read_term_file(d / "userdict.txt")
        stopwords, self.stopwords_sha256 = _read_term_file(d / "stopwords.txt")
        protected, self.protected_sha256 = _read_term_file(d / "protected_terms.txt")
        pset = set(protected)
        conflict = sorted(set(stopwords) & pset)
        if conflict:
            logger.warning("停用词与保护词冲突，已扣除: %s", conflict)
        self.stopwords = frozenset(stopwords) - pset
        self.jieba = jieba.Tokenizer()
        for line in userdict:
            parts = line.split()
            if parts:
                freq = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 3
                self.jieba.add_word(parts[0], freq=freq)

    def tokenize(self, text):
        tokens = []
        for part in TOKEN_RE.findall(text.lower()):
            if re.match(r"^[\d]", part):
                tokens.append(part.replace(" ", ""))
            else:
                tokens.extend(t for t in self.jieba.cut_for_search(part)
                              if t.strip() and t not in self.stopwords)
        return tokens

    def info(self):
        return {"mode": "jieba-cut_for_search",
                "userdict_sha256": self.userdict_sha256,
                "stopwords_sha256": self.stopwords_sha256,
                "protected_sha256": self.protected_sha256}


def _text_fingerprint(text):
    norm = "\n".join(
        line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def chunk_index_text(chunk):
    """用于向量、BM25 与重排的文本；兼容尚无 index_text 的旧切片。"""
    return chunk.get("index_text") or chunk.get("original_text") or chunk.get("text", "")


def chunk_display_text(chunk):
    """返回给调用方的原文；兼容旧切片。"""
    return chunk.get("original_text") or chunk.get("text", "")


def chunk_dedup_key(chunk):
    """检索去重键：同一逻辑文档 + 同一条款 + 正文指纹。

    不同 SOP、不同条款下出现相同行时不能合并。
    """
    doc_id = chunk.get("file") or chunk.get("sha256") or chunk.get("source", "")
    clause = (chunk.get("clause") or "").strip()
    return (
        chunk.get("source", ""),
        doc_id,
        clause,
        _text_fingerprint(chunk_display_text(chunk)),
    )


def save_index_snapshot(chunks, vectors, extra_meta=None):
    """原子写入 chunks/vectors，最后写 index_meta；读取端校验哈希拒绝混配快照。"""
    chunks = list(chunks)
    vectors = np.asarray(vectors, dtype=np.float32)
    if vectors.ndim != 2 or len(chunks) != len(vectors):
        raise ValueError(f"chunks/vectors 不一致: {len(chunks)} vs {vectors.shape}")
    ids = [c.get("id") for c in chunks]
    if len(set(ids)) != len(ids):
        raise ValueError("chunk id 存在重复")
    cp, vp, mp = data_path("chunks"), data_path("vectors"), data_path("index_meta")
    ct, vt, mt = (Path(str(cp) + ".tmp"), Path(str(vp) + ".tmp"), Path(str(mp) + ".tmp"))
    with open(ct, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False, indent=2)
    with open(vt, "wb") as f:
        np.save(f, vectors)
    os.replace(vt, vp)
    os.replace(ct, cp)
    index_id = uuid.uuid4().hex
    build_time = time.localtime()
    release_version = f"{time.strftime('%Y%m%d.%H%M%S', build_time)}-{index_id[:8]}"
    meta = {"index_format": INDEX_FORMAT, "index_id": index_id,
            "release_version": release_version,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S", build_time),
            "chunks": len(chunks), "vector_rows": int(vectors.shape[0]),
            "dimension": int(vectors.shape[1]),
            "chunks_sha256": sha256_file(cp), "vectors_sha256": sha256_file(vp),
            "embedding_model": SETTINGS.get("models", {}).get("embedding", ""),
            "tokenizer_config": {
                "userdict_sha256": _read_term_file(_CONFIG_DIR / "userdict.txt")[1],
                "stopwords_sha256": _read_term_file(_CONFIG_DIR / "stopwords.txt")[1],
                "protected_sha256": _read_term_file(_CONFIG_DIR / "protected_terms.txt")[1],
            }}
    if extra_meta is None and mp.exists():
        try:
            old_meta = json.loads(mp.read_text(encoding="utf-8"))
            if old_meta.get("gap_snapshot"):
                extra_meta = {"gap_snapshot": old_meta["gap_snapshot"]}
        except Exception:
            pass
    if extra_meta:
        meta.update(extra_meta)
    with open(mt, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    os.replace(mt, mp)
    return meta


def _load_index_snapshot():
    cp, vp, mp = (data_path(key, published=True) for key in ("chunks", "vectors", "index_meta"))
    if not all(path.is_file() for path in (cp, vp, mp)):
        raise FileNotFoundError("项目索引不完整，请先同步或运行 build_index --rebuild")
    meta = json.loads(mp.read_text(encoding="utf-8"))
    for path, key in ((cp, "chunks"), (vp, "vectors")):
        if sha256_file(path) != meta.get(f"{key}_sha256"):
            raise ValueError(f"索引快照不一致：{path.name} 校验失败，请确认文件已同步完成")
    chunks = json.loads(cp.read_text(encoding="utf-8"))
    vectors = np.load(vp)
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("索引 chunks 为空")
    if vectors.ndim != 2 or vectors.shape[0] != len(chunks):
        raise ValueError(f"索引快照不一致: chunks={len(chunks)}, vectors={vectors.shape}")
    if not np.isfinite(vectors).all():
        raise ValueError("向量中包含 NaN/Inf")
    ids = [c.get("id") for c in chunks]
    if len(set(ids)) != len(ids):
        raise ValueError("chunk id 存在重复")
    if meta and (meta.get("chunks") != len(chunks) or meta.get("vector_rows") != vectors.shape[0]):
        raise ValueError("索引快照数量与 index_meta 不一致")
    if meta.get("dimension") and meta["dimension"] != vectors.shape[1]:
        raise ValueError("索引快照维度与 index_meta 不一致")
    return chunks, vectors.astype(np.float32, copy=False), meta


def build_index():
    models = get_models()
    chunks, parents = build_chunks_with_parents()
    if not chunks:
        return 0
    vectors = models.encode_documents([chunk_index_text(c) for c in chunks])
    save_index_snapshot(chunks, vectors)
    save_table_parents(parents)
    return len(chunks)


class Index:
    def __init__(self):
        chunks, vectors, meta = _load_index_snapshot()
        self.chunks, self.vectors, self.meta = chunks, vectors, meta
        self._load_id = uuid.uuid4().hex
        self.tokenizer = TokenizerSnapshot()
        tokenized = [self.tokenizer.tokenize(chunk_index_text(c)) for c in self.chunks]
        self.bm25 = BM25Okapi(tokenized)
        postings = {}
        for i, toks in enumerate(tokenized):
            for tok in set(toks):
                postings.setdefault(tok, []).append(i)
        self.postings = {t: np.asarray(d, dtype=np.int64) for t, d in postings.items()}
        self.text_keys = [_text_fingerprint(chunk_display_text(c)) for c in self.chunks]
        self.title_only_mask = np.fromiter(
            (_is_title_only_chunk(c) for c in self.chunks),
            dtype=bool, count=len(self.chunks),
        )
        self._chapter_mask_cache = {}
        # 表格父块：parent_id -> 父表信息（来自 table_parents.json），供命中表格行时补全上下文
        self.parents = {str(p.get("parent_id")): p for p in load_table_parents(published=True)
                        if p.get("parent_id")}
        self.parent_rows = {}
        for c in self.chunks:
            pid = c.get("parent_id")
            if pid:
                self.parent_rows.setdefault(str(pid), []).append(c)

    def info(self):
        return {"chunks": len(self.chunks), "dimension": int(self.vectors.shape[1]),
                "index_id": self.meta.get("index_id", ""),
                "built_at": self.meta.get("built_at", ""),
                "tokenizer": self.tokenizer.info()}

    def qa_retrieval_version(self):
        """由实际加载的索引、运行时配置和本次载入标识决定。"""
        settings = json.dumps(
            [SETTINGS["retrieval"], SETTINGS["models"], SETTINGS["sources"],
             SETTINGS["source_rank"], _SYNONYM_GROUPS],
            sort_keys=True,
        )
        fingerprint = hashlib.sha256(settings.encode("utf-8")).hexdigest()
        return f"{self.meta.get('index_id', '')}:{self._load_id}:{fingerprint}"

    def _allowed_mask(self, mode, source, sources, weights=None):
        n = len(self.chunks)
        if weights:
            # 显式权重：只保留权重 > 0 的来源（<=0 视为不参与检索）
            wanted = {str(code) for code, w in weights.items() if float(w or 0) > 0}
            if not wanted:
                return np.zeros(n, dtype=bool)
            return np.fromiter((c.get("source") in wanted for c in self.chunks),
                               dtype=bool, count=n)
        if sources is not None:
            wanted = set(sources)
            if not wanted:
                return np.zeros(n, dtype=bool)
            return np.fromiter((c.get("source") in wanted for c in self.chunks),
                               dtype=bool, count=n)
        if mode == "filter" and source:
            return np.fromiter((c.get("source") == source for c in self.chunks),
                               dtype=bool, count=n)
        return np.ones(n, dtype=bool)

    @staticmethod
    def _eligible_top_k(scores, allowed, k):
        if k <= 0:
            return []
        valid = allowed & np.isfinite(scores)
        idx = np.flatnonzero(valid)
        if idx.size == 0:
            return []
        order = np.lexsort((idx, -scores[idx]))
        return idx[order[:k]].tolist()

    def _bm25_candidates(self, query_tokens, allowed, k):
        if k <= 0 or not query_tokens:
            return [], {}
        matched = np.zeros(len(self.chunks), dtype=bool)
        for tok in set(query_tokens):
            pos = self.postings.get(tok)
            if pos is not None and pos.size:
                matched[pos] = True
        valid = allowed & matched
        if not valid.any():
            return [], {}
        scores = self.bm25.get_scores(query_tokens)
        idx = np.flatnonzero(valid & np.isfinite(scores))
        if idx.size == 0:
            return [], {}
        order = np.lexsort((idx, -scores[idx]))
        top = idx[order[:k]].tolist()
        return top, {i: float(scores[i]) for i in top}

    def _chapter_mask(self, chapter):
        """按章节名匹配切片：优先 chapter 字段，回退文件/章节/标题路径（归一化子串）。

        结果按归一化章节名缓存在 Index 实例上（索引只读，章节种类有限）。
        """
        needle = _norm_title(chapter)
        if not needle:
            return None
        cache = getattr(self, "_chapter_mask_cache", None)
        if cache is None:
            cache = {}
            self._chapter_mask_cache = cache
        if needle in cache:
            return cache[needle]
        mask = np.zeros(len(self.chunks), dtype=bool)
        for i, chunk in enumerate(self.chunks):
            parts = [chunk.get("chapter", ""), chunk.get("file", ""),
                     chunk.get("section", ""), chunk.get("source", ""),
                     " ".join(chunk.get("heading_path") or [])]
            if needle in _norm_title(" ".join(str(p) for p in parts)):
                mask[i] = True
        result = mask if mask.any() else None
        cache[needle] = result
        return result

    def _parent_table_text(self, chunk, max_rows=80, max_chars=1600):
        """把表格行切片补全为父表上下文：表头 + 表标题 + 命中行 + 相邻行。

        父表段落直接追加在行文本后，供重排与 A.I. 上下文使用；超出长度预算时优先保留
        命中行前后相邻的行，避免长父表把重排窗口撑爆。
        """
        pid = str(chunk.get("parent_id") or "")
        parent = self.parents.get(pid)
        rows = self.parent_rows.get(pid) or []
        if not parent or len(rows) <= 1:
            return ""
        rows = sorted(rows, key=lambda r: (int(r.get("row") or 0), str(r.get("id") or "")))
        texts = [chunk_display_text(r) for r in rows]
        row_no = chunk.get("row")
        focus = None
        if row_no is not None:
            for i, r in enumerate(rows):
                if r.get("row") == row_no and r.get("id") == chunk.get("id"):
                    focus = i
                    break
        if focus is None:
            focus = 0
        order = [focus]
        for gap in range(1, max_rows):
            for pos in (focus - gap, focus + gap):
                if 0 <= pos < len(texts):
                    order.append(pos)
            if len(order) >= len(texts):
                break
        header_lines = []
        if parent.get("table_title"):
            header_lines.append(str(parent.get("table_title")).strip())
        headers = parent.get("headers") or []
        if headers:
            header_lines.append(" | ".join(str(h) for h in headers if str(h).strip()))
        chosen = []
        used = sum(len(h) for h in header_lines)
        for pos in order:
            line = texts[pos]
            if used + len(line) > max_chars and chosen:
                break
            chosen.append(pos)
            used += len(line)
        chosen.sort()
        return "\n".join(header_lines + [texts[pos] for pos in chosen])

    def _recall_options(self, query, options, preliminary, allowed, models, conf,
                        use_dense, use_bm25, expand_parents, chapter_hint):
        """对初步证据覆盖不足的选项补充召回；各选项独立、同等处理。"""
        texts = []
        for i in preliminary:
            chunk = self.chunks[i]
            if _is_supplement_chunk(chunk):
                continue
            text = chunk_display_text(chunk)
            if expand_parents and chunk.get("parent_id"):
                text += "\n" + self._parent_table_text(chunk)
            texts.append(_norm_title(text))
        covered = [option for option in options if _option_covered(option, texts)]
        missing = [option for option in options if option not in covered]
        if not missing or not (use_dense or use_bm25):
            return covered, []

        queries = [expand_synonyms(" ".join(p for p in (query, chapter_hint, option) if p))
                   for option in missing]
        limit = max(0, int(conf.get("option_top_k", 8)))
        k, bm_w = conf["rrf_k"], conf.get("bm25_weight", 1.0)
        rounds = []
        if use_dense and limit:
            vectors = np.asarray(models.encode_queries(queries), dtype=np.float32)
            raw = self.vectors @ vectors.T
        for pos, (option, option_query) in enumerate(zip(missing, queries, strict=True)):
            dense, bm25 = [], []
            if use_dense and limit and np.isfinite(vectors[pos]).all():
                dense = self._eligible_top_k(raw[:, pos], allowed, min(limit, conf["dense_top_k"]))
            if use_bm25 and limit:
                bm25, _ = self._bm25_candidates(self.tokenizer.tokenize(option_query), allowed,
                                                min(limit, conf["bm25_top_k"]))
            scores = _fuse_ranks(dense, bm25, k, bm_w)
            rounds.append((option, option_query, scores))
        return covered, rounds

    def retrieve(self, query, top_k=None, source="", mode="filter", sources=None, order=None,
                 weights=None, use_dense=True, use_bm25=True, use_source_weight=True,
                 use_dedup=True, use_reranker=None, query_vec=None, include_debug=False,
                 chapter="", evidence_only=False, max_supplement=None,
                 chapter_hint="", chapter_weight=None, chapter_bonus=None,
                 expand_table_parents=None, options=None, option_recall=None,
                 qa_diagnostics=False):
        conf = SETTINGS["retrieval"]
        top_k = conf["final_top_k"] if top_k is None else int(top_k)
        if top_k < 0:
            raise ValueError("top_k 不能为负")
        rerank_on = conf.get("use_reranker", False) if use_reranker is None else bool(use_reranker)
        expand_parents = bool(conf.get("expand_table_parents", True)) if expand_table_parents is None else bool(expand_table_parents)
        models = get_models()
        allowed = self._allowed_mask(mode, source, sources, weights=weights)
        chapter_filtered = 0
        chapter_mask = self._chapter_mask(chapter)
        if chapter_mask is not None:
            chapter_filtered = int((allowed & ~chapter_mask).sum())
            allowed = allowed & chapter_mask
        # 章节软提示：不硬过滤，仅给匹配章节的候选加权重排偏置（默认关闭，可按请求覆盖）
        chapter_hint = str(chapter_hint or "").strip()
        chapter_weight = float(conf.get("chapter_weight", 0.0) if chapter_weight is None else chapter_weight)
        chapter_bonus = float(conf.get("chapter_bonus", 0.0) if chapter_bonus is None else chapter_bonus)
        hint_mask = self._chapter_mask(chapter_hint) if chapter_hint else None
        if evidence_only:
            evidence_mask = np.array(
                [_is_evidence_chunk(chunk) for chunk in self.chunks], dtype=bool
            )
            allowed = allowed & evidence_mask
        title_only_filtered = 0
        if conf.get("filter_title_only", True):
            filtered_allowed = allowed & ~self.title_only_mask
            # 极端情况：过滤后一个可检索块都不剩，则退回不过滤，避免无结果
            if filtered_allowed.any():
                title_only_filtered = int((allowed & self.title_only_mask).sum())
                allowed = filtered_allowed
        retrieval_query = expand_synonyms(query)
        query_tokens = self.tokenizer.tokenize(retrieval_query) if use_bm25 else []

        dense_idx, dense_scores = [], {}
        if use_dense:
            if query_vec is None:
                with _qa_search_phase("vector_encode", qa_diagnostics):
                    query_vec = models.encode_query(retrieval_query)
            qvec = np.asarray(query_vec, dtype=np.float32)
            if np.isfinite(qvec).all():
                raw = self.vectors @ qvec
                dense_idx = self._eligible_top_k(raw, allowed, conf["dense_top_k"])
                dense_scores = {i: float(raw[i]) for i in dense_idx}

        bm25_idx, bm25_scores = [], {}
        if use_bm25:
            bm25_idx, bm25_scores = self._bm25_candidates(query_tokens, allowed, conf["bm25_top_k"])

        k, bm_w = conf["rrf_k"], conf.get("bm25_weight", 1.0)
        rrf = _fuse_ranks(dense_idx, bm25_idx, k, bm_w)

        # 显式 weights 优先：只要传了非空 dict 就按来源过滤并加权，不再依赖 mode；
        # weights 为 None 或 {} 时走原有 mode/order 逻辑（Demo 等开放检索不受影响）。
        explicit_weights = bool(weights)
        apply_weight = explicit_weights or (mode == "rank" and use_source_weight)
        source_weights = {}
        if explicit_weights:
            source_weights = {str(code): float(w) for code, w in weights.items()}
        elif apply_weight:
            eff = order
            if not eff:
                rank_conf = SETTINGS.get("source_rank", {})
                eff = rank_conf.get(source) or rank_conf.get("default") or []
            for pos, code in enumerate(eff):
                source_weights[code] = 1.0 / (1.0 + pos * 0.5)

        def source_weight_for(i):
            default_w = 0.0 if explicit_weights else 0.3
            return source_weights.get(self.chunks[i].get("source", ""), default_w) if apply_weight else 1.0

        def apply_rank_weight(i, score):
            chapter_boost = 1.0 + chapter_weight if (hint_mask is not None and hint_mask[i]) else 1.0
            return score * source_weight_for(i) * chapter_boost

        option_terms = _searchable_options(options)
        option_enabled = bool(option_terms) and top_k > 0 and (
            conf.get("option_recall", True) if option_recall is None else bool(option_recall)
        )
        covered_options, option_rounds, option_protected = [], [], []
        option_weight = max(0.0, float(conf.get("option_rrf_weight", 0.7)))
        rerank_query = retrieval_query
        if option_enabled and option_weight:
            preliminary = sorted(rrf, key=lambda i: (-apply_rank_weight(i, rrf[i]), i))
            preliminary = _limit_supplement(preliminary, self.chunks, max_supplement)[:top_k]
            covered_options, option_rounds = self._recall_options(
                query, option_terms, preliminary, allowed, models, conf, use_dense, use_bm25,
                expand_parents, chapter_hint,
            )
            # 同一切片可能命中多个选项，只取最大补充贡献，避免选项数量抬高分数。
            extra_rrf = {}
            for _, _, scores in option_rounds:
                for i, score in scores.items():
                    extra_rrf[i] = max(extra_rrf.get(i, 0.0), option_weight * score)
            for i, score in extra_rrf.items():
                rrf[i] = rrf.get(i, 0.0) + score
            if extra_rrf:
                # 重排模型需要看到待判断的全部选项，避免只按宽泛题干重排。
                rerank_query = f"{retrieval_query}\n待判断选项：{'；'.join(option_terms)}"
        # Reranker 专用指令：在查询前加入匹配优先级提示，强化站室/岗位/设备/操作
        # 条件/条款层级一致性，避免 CrossEncoder 仅按字面相似度排序（可按请求开关）。
        if rerank_on and conf.get("rerank_instruction", False):
            instruction = _build_rerank_instruction(
                source=source, chapter_hint=chapter_hint, sources=sources, weights=weights,
            )
            if instruction:
                rerank_query = f"{instruction}\n{rerank_query}"

        seen, deduped, removed = set(), [], []
        weight_of = {}
        for i in sorted(rrf, key=lambda i: (-rrf[i], i)):
            if not allowed[i]:
                continue
            c = self.chunks[i]
            if use_dedup:
                key = chunk_dedup_key(c)
                if key in seen:
                    removed.append({"idx": int(i), "evidence_id": c.get("id", ""), "reason": "duplicate"})
                    continue
                seen.add(key)
            weight_of[i] = source_weight_for(i)
            deduped.append((i, apply_rank_weight(i, rrf[i])))
        deduped.sort(key=lambda p: (-p[1], p[0]))
        if use_dedup and deduped:
            # 跨条款/跨文件的完全相同正文只保留加权排名最高的一条，其余记入 debug 别名，
            # 避免同一段文字占多个候选位（去重键带条款号，原逻辑拦不住这类重复）。
            seen_text, text_deduped = {}, []
            for i, weighted_score in deduped:
                text_key = self.text_keys[i]
                kept = seen_text.get(text_key)
                if kept is not None:
                    removed.append({
                        "idx": int(i),
                        "evidence_id": self.chunks[i].get("id", ""),
                        "reason": "duplicate_text",
                        "kept": self.chunks[kept].get("id", ""),
                    })
                    continue
                seen_text[text_key] = i
                text_deduped.append((i, weighted_score))
            deduped = text_deduped

        rerank_pool = []
        dense_protected = []
        rerank_all = []
        if rerank_on and deduped and top_k > 0:
            pool = [i for i, _ in deduped]
            max_cand = conf["rerank_candidates"]
            dense_keep = int(conf.get("rerank_dense_keep", 10) or 0)
            protected = []
            if dense_keep > 0 and dense_idx:
                chosen = set(pool[:max_cand])
                dense_top = set(dense_idx[:dense_keep])
                protected = [i for i in pool if i in dense_top and i not in chosen]
            # 多路召回保护：BM25 权重较高时 dense 独有的高相似块会被压出候选池，
            # 保留 dense 前若干名直通 rerank 由重排模型裁决。保护项占候选池名额并置于前部，
            # 避免追加到末尾后又被 [:rerank_candidates] 截掉。
            if option_rounds:
                pool_set = set(pool)
                # 每个选项最多保护一个最相关候选，补充候选最多占重排池的三分之一。
                option_keep = max_cand // 3
                for _, _, scores in option_rounds:
                    choices = [i for i in scores if i in pool_set]
                    if choices and len(option_protected) < option_keep:
                        best = min(choices, key=lambda i: (-apply_rank_weight(i, scores[i]), i))
                        if best not in option_protected:
                            option_protected.append(best)
            priority = list(dict.fromkeys(protected + option_protected))
            priority_set = set(priority)
            ordered = priority + [i for i in pool if i not in priority_set]
            # 依据层保底要在 rerank 前完成，避免讲解层占满候选池；
            # 保护项直通重排，讲解层不超配额，被截掉的空位由后续非讲解层候选补齐满额。
            cand = _fill_rerank_pool(ordered, self.chunks, max_cand, max_supplement,
                                     protected=priority)
            rerank_pool, dense_protected = cand, protected
            rerank_texts = []
            for i in cand:
                chunk = self.chunks[i]
                text = chunk_index_text(chunk)
                if expand_parents and chunk.get("parent_id"):
                    parent_text = self._parent_table_text(chunk)
                    if parent_text:
                        text = f"{text}\n{parent_text}" if text else parent_text
                rerank_texts.append(text)
            with _qa_search_phase("rerank", qa_diagnostics):
                rr = models.rerank(rerank_query, rerank_texts)
            # 来源权重残差偏置：CrossEncoder 分数相近时让高权重来源靠前，避免重排把
            # 来源优先级完全反转；w=1 无偏置，w 越小扣得越多（rerank_source_weight=0 关闭）。
            rerank_strength = float(conf.get("rerank_source_weight", 1.0) or 0.0)
            rerank_pairs = []
            for i, score in zip(cand, rr, strict=True):
                adjusted = float(score)
                if rerank_strength > 0 and apply_weight:
                    w = weight_of.get(i, 1.0)
                    if w > 0:
                        adjusted += rerank_strength * math.log(w)
                if chapter_bonus > 0 and hint_mask is not None and hint_mask[i]:
                    adjusted += chapter_bonus
                rerank_pairs.append((i, float(score), adjusted))
            rerank_all = sorted(rerank_pairs, key=lambda p: (-p[2], p[0]))
            final = _fill_rerank_pool([i for i, _, _ in rerank_all], self.chunks, top_k,
                                      max_supplement)
            final_pool = [i for i, _, _ in rerank_all]
            score_of = {i: adjusted for i, _, adjusted in rerank_all}
        else:
            final = [i for i, _ in deduped]
            score_of = {i: float(s) for i, s in deduped}
            # 讲解层保底必须在取 top_k 之前完成：高分讲解层（如补充知识点）
            # 若排在前面被依据层挤出 top_k，再保底就来不及了；被讲解层配额截掉的
            # 空位由后续非讲解层候选补齐，保持返回条数满额。
            final = _fill_rerank_pool(final, self.chunks, top_k, max_supplement)
            final_pool = final

        # 父表归并：同一父表的多行只占一个 TopN 名额，空出的名额由后续候选顺延补足，
        # 各命中行作为合并出处保留（evidence_ids）。
        merged_groups = _parent_merge_final(final_pool, self.chunks, top_k)
        final = [primary for primary, _ in merged_groups]
        merged_members = {primary: members for primary, members in merged_groups
                          if len(members) > 1}

        results = []
        for idx in final:
            c = self.chunks[idx]
            item = {"evidence_id": c["id"], "text": chunk_display_text(c),
                    "source": c["source"],
                    "version": c.get("version", ""), "sha256": c.get("sha256", ""),
                    "clause": c.get("clause", ""), "section": c.get("section", ""),
                    "chapter": c.get("chapter", ""),
                    "type": c.get("type", ""), "doc_type": c.get("doc_type", ""),
                    "layer": ("supplement" if _is_supplement_chunk(c)
                              else "evidence" if _is_evidence_chunk(c) else "other"),
                    "score": score_of.get(idx, 0.0)}
            if c.get("file"):
                item["file"] = c["file"]
            if c.get("row") is not None:
                item["row"] = c["row"]
            if c.get("parent_id"):
                item["parent_id"] = c["parent_id"]
                if expand_parents:
                    parent_text = self._parent_table_text(c)
                    if parent_text:
                        item["text"] = f"{item['text']}\n{parent_text}"
                        item["parent_expanded"] = True
            if idx in merged_members:
                members = merged_members[idx]
                item["evidence_ids"] = [self.chunks[i]["id"] for i in members]
                item["parent_merged"] = True
            if c.get("heading_path"):
                item["heading_path"] = c["heading_path"]
            if c.get("table_title"):
                item["table_title"] = c["table_title"]
            results.append(item)
        if not include_debug:
            return results, None
        dense_protected_set = set(dense_protected)
        option_protected_set = set(option_protected)
        debug = {
            "allowed_count": int(allowed.sum()),
            "chapter_filtered": chapter_filtered,
            "evidence_only": bool(evidence_only),
            "max_supplement": max_supplement,
            "title_only_filtered": title_only_filtered,
            "query_tokens": query_tokens,
            "dense": [{"idx": int(i), "evidence_id": self.chunks[i]["id"], "rank": r,
                       "score": dense_scores[i]} for r, i in enumerate(dense_idx, 1)],
            "bm25": [{"idx": int(i), "evidence_id": self.chunks[i]["id"], "rank": r,
                      "score": bm25_scores[i]} for r, i in enumerate(bm25_idx, 1)],
            "rrf": [{"idx": int(i), "evidence_id": self.chunks[i]["id"], "rrf": rrf[i]}
                    for i in sorted(rrf, key=lambda i: (-rrf[i], i))],
            "weighted": [{"idx": int(i), "evidence_id": self.chunks[i]["id"], "rank": r,
                          "score": float(s),
                          "source": self.chunks[i].get("source", ""),
                          "source_weight": float(weight_of.get(i, 1.0)),
                          "chapter_matched": bool(hint_mask is not None and hint_mask[i])}
                         for r, (i, s) in enumerate(deduped, 1)],
            "dedup_removed": removed,
            "source_weights": source_weights,
            "chapter_hint": chapter_hint,
            "chapter_match_count": int(hint_mask.sum()) if hint_mask is not None else 0,
            "chapter_weight": chapter_weight,
            "chapter_bonus": chapter_bonus,
            "option_recall": {
                "enabled": bool(option_enabled and option_weight),
                "weight": option_weight,
                "covered": covered_options,
                "queries": [{"option": option, "query": option_query, "candidates": [
                    {"evidence_id": self.chunks[i]["id"], "rrf": score}
                    for i, score in sorted(scores.items(), key=lambda p: (-p[1], p[0]))
                ]} for option, option_query, scores in option_rounds],
                "protected": [self.chunks[i]["id"] for i in rerank_pool if i in option_protected_set],
                "rerank_query": rerank_query,
            },
            "rerank_enabled": bool(rerank_on),
            "rerank_candidate_pool": [
                {"idx": int(i), "evidence_id": self.chunks[i]["id"],
                 "protected": i in dense_protected_set,
                 "option_protected": i in option_protected_set}
                for i in rerank_pool
            ],
            "rerank_scores": [
                {"idx": int(i), "evidence_id": self.chunks[i]["id"], "rank": r,
                 "score": raw_score, "adjusted": adjusted}
                for r, (i, raw_score, adjusted) in enumerate(rerank_all, 1)
            ],
            "final": [{"idx": int(i), "evidence_id": self.chunks[i]["id"], "rank": r,
                       "score": score_of.get(i, 0.0)} for r, i in enumerate(final, 1)],
            "parent_merged": [
                {"evidence_id": self.chunks[primary]["id"],
                 "parent_id": self.chunks[primary].get("parent_id", ""),
                 "evidence_ids": [self.chunks[i]["id"] for i in members]}
                for primary, members in merged_groups if len(members) > 1
            ],
        }
        return results, debug

    def search(self, query, top_k=None, source="", mode="filter", sources=None, order=None,
               weights=None):
        return self.retrieve(query, top_k=top_k, source=source, mode=mode,
                             sources=sources, order=order, weights=weights)[0]


_INDEX = None
_INDEX_LOAD_LOCK = Lock()


def get_index():
    global _INDEX
    if _INDEX is None:
        with _INDEX_LOAD_LOCK:
            if _INDEX is None:
                _INDEX = Index()
    return _INDEX


def reload_index(expected_index_id=None):
    global _INDEX
    new_index = Index()
    if expected_index_id is not None and new_index.info()["index_id"] != expected_index_id:
        raise ValueError("项目索引版本已变化，请确认同步完成后重试")
    with _INDEX_LOAD_LOCK:
        _INDEX = new_index
    return new_index
