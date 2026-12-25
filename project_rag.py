# coding utf-8
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import commFunc
from app.config import APPNAME_CN, APPNAME_EN
from app.services.ai_http import make_cached_openai_client, make_openai_client
from app.services.ai_local import get_local_config, local_server_available
from app.services.rag_client import displaySource
from local_rag.app.checklist_context import filter_checklist_device

logger = logging.getLogger(__name__)

_STATION_CODES = {
    "北京站": "BJ", "天津站": "TJ", "武清站": "WQ",
    "总控室": "ZKS", "调控中心": "DKZX",
}
_PARAM_INTENT_RE = re.compile(
    r"参数|额定|最大|最小|流量|压力|温度|容积|处理能力|规格|型号|设备名称|检定|校准|周期|限值"
)


def _is_param_question(question):
    return bool(_PARAM_INTENT_RE.search(str(question or "")))


_RAG_WEIGHT_DEFAULTS = {
    "self": 1.0, "DKZX": 0.85, "GSTX": 0.75, "GJBZ": 0.70, "other": 0.0,
}
_RAG_SOURCE_CODES = ("BJ", "TJ", "WQ", "ZKS", "DKZX", "GSTX", "GJBZ")
_RAG_FIXED_CODES = ("DKZX", "GSTX", "GJBZ")


def _station_bias(question, station=""):
    """自由问答条件轻偏置：问题显式站名 > 本站/站内 > 未识别则等权。"""
    text = str(question or "")
    name = next((s for s in _STATION_CODES if s in text), "")
    if not name and re.search(r"本站|站内|本场|我站", text):
        name = str(station or "").strip()
    code = _STATION_CODES.get(name)
    if not code:
        return None

    from app.db import session
    from commFunc import execute_sql

    _, cur = session()
    params = {}
    for row in execute_sql(
        cur, "SELECT paramName, paramValue FROM rag_config WHERE StationCN='默认'"
    ):
        params[row[0]] = row[1]
    for row in execute_sql(
        cur, "SELECT paramName, paramValue FROM rag_config WHERE StationCN=%s", (name,)
    ):
        params[row[0]] = row[1]

    def value(key):
        raw = params.get(key)
        try:
            return float(raw) if raw is not None and str(raw).strip() != "" else _RAG_WEIGHT_DEFAULTS[key]
        except (TypeError, ValueError):
            return _RAG_WEIGHT_DEFAULTS[key]

    weights = {}
    for sourceCode in _RAG_SOURCE_CODES:
        if sourceCode == code:
            weights[sourceCode] = value("self")
        elif sourceCode in _RAG_FIXED_CODES:
            weights[sourceCode] = value(sourceCode)
        else:
            weights[sourceCode] = value("other")
    return weights


ROOT = Path(__file__).resolve().parent
OVERVIEW_DIR = ROOT / "Project_Overview"
CHUNK_FILE = OVERVIEW_DIR / "rag_chunks.json"
VECTOR_FILE = OVERVIEW_DIR / "rag_vectors.npy"

EMBEDDING_MODEL = "text-embedding-v4"
CHAT_MODEL = "qwen-max"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
KEY_NAME = "tyqw"
# 知识库+Hy4-Flash / 知识库+DeepSeek：TokenHub OpenAI 兼容接口
HY4_MODEL = "hy4-flash"
DS_MODEL = "deepseek/deepseek-flash"
TOKENHUB_BASE_URL = "https://tokenhub.tencentmaas.com/v1"
TOKENHUB_KEY_NAME = "tencent_tokenhub"

CHUNK_SIZE = 700
CHUNK_OVERLAP = 100
TOP_K = 5

SYSTEM_PROMPT = (
    f"你是 {APPNAME_EN} {APPNAME_CN} 的项目知识库助手。\n"
    "只能根据提供的参考资料回答用户问题，不得编造资料中没有的信息。\n"
    "如果参考资料不足以回答，明确说明“资料中没有明确说明”，不要自由发挥。\n"
    "禁止使用表情符号、感叹号和宣传式语气。\n"
    "禁止把功能实现推断为制度性安排、设计理念或价值判断；资料没写的设计目的不要说。\n"
    "禁止使用“完全”“无任何”“严格遵循”“保障”“确保”等绝对化或评价性词语，除非原文明确出现并作为引用写出。\n"
    "每个结论都必须能在参考片段中找到直接依据，并在句末标注引用编号；找不到依据的内容不要输出。\n"
    "如果问题是在问“是否支持/是否允许/能否”，结论只能在“资料明确支持”“资料明确不支持”“资料未提及”中选择，再列出依据。\n"
    "特别区分：题库维护中的 AI 生成试题、人工审核和题目增删改查，不等于用户在考试过程中参与出题。"
    "考试试卷由系统按题库范围、章节权重、题型数量及随机或静态规则自动生成，用户和管理员不能按个人能力定制考试题。"
    "回答此类问题时应判定为“资料明确不支持用户参与考试出题”。\n"
    "回答使用 Markdown，先给一句话结论，再列关键依据，语言简洁、正式。"
)

SCHEMA_NOTE = """
数据库按业务分为用户权限、题库考试、学习过程、规章学习和系统参数五组。
用户权限相关表包括 users、users_face_data、login_rec、keyactionlog，用于账号、人脸数据、登录记录和操作审计。
题库考试相关表包括 questions、examresult、favques、morepractise 和 exam_final 等考试临时表，用于题目、考试结果、关注题和练习记录。
学习过程相关表包括 studyinfo、user_ability_profile 和练习评测样本，用于学习记录、个人能力画像和智能练习评测。
规章学习相关表包括 regulations、reg_points、reg_questions 等 reg_ 前缀表，用于规章正文、知识点和规章练习题。
系统参数相关表包括 stations、setup_ 前缀表、package_info 和 verinfo，用于站室、参数配置、套餐和版本信息。
"""

LOCAL_RAG_SYSTEM_PROMPT = (
    "你是企业规章制度知识库助手。只根据给出的条款回答，不编造。\n"
    "数值、设备编号、单位照抄原文，不换算、不推断、不补全原文未写明的内容。\n"
    "资料不足时说“资料中没有明确说明”。\n"
    "先给一句话结论，再列依据编号；Markdown，简洁。"
)

QWEN_RAG_SYSTEM_PROMPT = (
    "你是企业规章制度知识库问答助手，参考资料可能来自公司体系文件、操作规程、国家标准、行业法规和管理条例。\n"
    "只能根据提供的条款回答用户问题，不得编造条款中没有的信息。\n"
    "涉及操作步骤或技术参数的问题，按条款原文顺序列出，保留设备编号、阀号、仪表位号、数值等关键参数，不自行补充操作步骤。\n"
    "设备编号、阀号、仪表位号、数值、单位、条款号必须逐字引用参考片段原文；不得换算、取整、推断或补全原文未写明的操作步骤、参数与条件。\n"
    "如果目标参数在参考资料中没有明确数值，但存在同一对象或同类物理量的相关参数、范围、控制值，"
    "必须先说明“资料未给出该目标参数”，再列出这些相关参数，并明确标注“不等同于所问参数”；不得只输出空表或“资料未覆盖”。\n"
    "“正常使用”“运行正常”“无异常”等状态描述不是参数数值，不能填进参数表；只列带数值或明确范围的参数。\n"
    "只有参考片段中完全没有相关对象或相关物理量时，才说明“资料中没有明确说明”。\n"
    "禁止使用表情符号、感叹号和宣传式语气。\n"
    "每个结论都必须能在参考片段中找到直接依据，并在句末标注引用编号；找不到依据的内容不要输出。\n"
    "先判断问题中的设备或对象是否有多种口径；有则分别列出，不要只回答其中一个。\n"
    "必须综合所有与问题直接相关的条款，不得只依据第一条作答；同一引用编号不要重复。\n"
    "参数类问题必须输出表格，列出设备、参数、数值、单位、依据编号；"
    "目标参数未出现但有相关参数时，表格中列相关参数并在参数列注明“相关参数，不等同于所问参数”。\n"
    "参考片段中出现多种设备或参数表时，每一种设备都要在表格中占一行，不得遗漏；"
    "参数名按原文填写（如额定流量、处理能力），不要统一改成问题里的说法。\n"
    "同一类物理量但名称不同的参数（如额定流量、处理能力、通过能力、瞬时流量、流量范围、正常工况控制范围）都要列出，不能因为名称不同就省略。\n"
    "区分额定值、处理能力范围、最大值、瞬时流量和正常工况控制范围；资料未单独规定最大限值时明确说明，不能把其他参数当作最大值。\n"
    "多站同名条款并存时，并列说明各站口径，不静默取其中一个。\n"
    "回答顺序固定为：一句话结论、参数表格、关键依据；关键依据要覆盖表格中的每一行。\n"
    "回答使用 Markdown，语言简洁、正式；不要输出 HTML 标签（如 <br>），换行只用 Markdown 段落、列表或表格。"
)


def _clean_text(text):
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _chunk_paragraphs(paragraphs, source, default_section="正文"):
    chunks = []
    buffer = ""
    section = default_section

    for paragraph in paragraphs:
        paragraph = _clean_text(paragraph)
        if not paragraph:
            continue

        if paragraph.startswith("# ") or paragraph.startswith("## "):
            section = paragraph.lstrip("# ").strip() or default_section

        candidate = (buffer + "\n" + paragraph).strip()
        if buffer and len(candidate) > CHUNK_SIZE:
            chunks.append({"source": source, "section": section, "text": buffer.strip()})
            buffer = buffer[-CHUNK_OVERLAP:].strip() + "\n" + paragraph
        else:
            buffer = candidate

        while len(buffer) > CHUNK_SIZE * 1.5:
            chunks.append({"source": source, "section": section, "text": buffer[:CHUNK_SIZE].strip()})
            buffer = buffer[CHUNK_SIZE - CHUNK_OVERLAP:].strip()

    if buffer.strip():
        chunks.append({"source": source, "section": section, "text": buffer.strip()})

    return chunks


def _chunks_from_text_file(path, source):
    text = _clean_text(path.read_text(encoding="utf-8", errors="ignore"))
    paragraphs = re.split(r"\n\s*\n", text)
    return _chunk_paragraphs(paragraphs, source)


def _chunks_from_markdown(path, source):
    text = _clean_text(path.read_text(encoding="utf-8", errors="ignore"))
    lines = text.split("\n")
    paragraphs = []
    current = []

    for line in lines:
        if re.match(r"^#{1,6}\s+", line):
            if current:
                paragraphs.append("\n".join(current))
                current = []
            paragraphs.append(line)
        elif not line.strip():
            if current:
                paragraphs.append("\n".join(current))
                current = []
        else:
            current.append(line)

    if current:
        paragraphs.append("\n".join(current))

    return _chunk_paragraphs(paragraphs, source)


def _chunks_from_docx(path, source):
    from docx import Document

    doc = Document(str(path))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]

    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                paragraphs.append(" | ".join(cells))

    return _chunk_paragraphs(paragraphs, source, "使用手册")


def collect_chunks():
    chunks = []

    fileSources = [
        (ROOT / "README.md", "README.md"),
        (ROOT / "CHANGELOG.md", "CHANGELOG.md"),
        (ROOT / "requirements.txt", "requirements.txt"),
        (OVERVIEW_DIR / "智能练习.txt", "Project_Overview/智能练习.txt"),
    ]

    for path, source in fileSources:
        if not path.exists():
            continue
        if path.suffix.lower() in (".md", ".txt", ""):
            chunks.extend(_chunks_from_markdown(path, source))

    manual = OVERVIEW_DIR / "ETest使用手册.docx"
    if manual.exists():
        chunks.extend(_chunks_from_docx(manual, "Project_Overview/ETest使用手册.docx"))

    qaFile = OVERVIEW_DIR / "project_qa_kb.json"
    if qaFile.exists():
        try:
            qaData = json.loads(qaFile.read_text(encoding="utf-8"))
            qaParagraphs = []
            for item in qaData.get("items", []):
                aliases = "、".join(item.get("aliases", []))
                keywords = "、".join(item.get("keywords", []))
                question = item.get("question", "")
                answer = re.sub(r"\*\*", "", item.get("answer", ""))
                qaParagraphs.append(
                    f"问题：{question}\n同义问法：{aliases}\n关键词：{keywords}\n回答：{answer}"
                )
            chunks.extend(_chunk_paragraphs(qaParagraphs, "Project_Overview/project_qa_kb.json", "项目问答"))
        except Exception:
            pass

    chunks.extend(_chunk_paragraphs([SCHEMA_NOTE], "项目整理", "数据库设计"))

    uniqueChunks = []
    seen = set()
    for chunk in chunks:
        key = re.sub(r"\s+", "", chunk["text"])[:240]
        if not key or key in seen:
            continue
        seen.add(key)
        uniqueChunks.append(chunk)

    for idx, chunk in enumerate(uniqueChunks, 1):
        chunk["id"] = f"KB-{idx:04d}"
        chunk["chars"] = len(chunk["text"])

    return uniqueChunks


def _get_client(client_type="qwen"):
    if client_type in ("hy4", "deepseek"):
        apiKey = commFunc.getEncryptKeys(TOKENHUB_KEY_NAME)
        return make_openai_client(api_key=apiKey, base_url=TOKENHUB_BASE_URL)
    apiKey = commFunc.getEncryptKeys(KEY_NAME)
    return make_openai_client(api_key=apiKey, base_url=BASE_URL)


def _close_client(client):
    if client is None:
        return
    try:
        client.close()
    except Exception:
        pass


def _retry_call(func, attempts=3):
    lastError = None
    for attempt in range(attempts):
        try:
            return func()
        except Exception as e:
            lastError = e
            if attempt < attempts - 1:
                time.sleep(0.5 * (attempt + 1))
    raise lastError


def embed_texts(texts, batchSize=10):
    if not texts:
        return []

    client = _get_client()
    vectors = []

    try:
        for start in range(0, len(texts), batchSize):
            batch = texts[start:start + batchSize]
            response = _retry_call(
                lambda batch=batch: client.embeddings.create(model=EMBEDDING_MODEL, input=batch)
            )
            items = sorted(response.data, key=lambda item: item.index)
            vectors.extend([np.asarray(item.embedding, dtype=np.float32) for item in items])
        return vectors
    finally:
        _close_client(client)


def build_index():
    chunks = collect_chunks()
    vectors = embed_texts([chunk["text"] for chunk in chunks])
    if not chunks or len(chunks) != len(vectors):
        return 0

    matrix = np.vstack(vectors).astype(np.float32)
    OVERVIEW_DIR.mkdir(parents=True, exist_ok=True)
    CHUNK_FILE.write_text(json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    np.save(VECTOR_FILE, matrix)
    return len(chunks)


def load_index():
    if not CHUNK_FILE.exists() or not VECTOR_FILE.exists():
        return [], None

    try:
        chunks = json.loads(CHUNK_FILE.read_text(encoding="utf-8"))
        vectors = np.load(VECTOR_FILE)
        if not chunks or vectors is None or len(chunks) != len(vectors):
            return [], None
        return chunks, vectors
    except Exception:
        return [], None


def index_status():
    chunks, vectors = load_index()
    if not chunks or vectors is None:
        return {"exists": False, "chunks": 0, "updated": "未建立"}

    updated = datetime.fromtimestamp(max(CHUNK_FILE.stat().st_mtime, VECTOR_FILE.stat().st_mtime))
    return {
        "exists": True,
        "chunks": len(chunks),
        "dimension": int(vectors.shape[1]),
        "updated": updated.strftime("%Y-%m-%d %H:%M:%S"),
    }


def retrieve(question, chunks=None, vectors=None, topK=TOP_K):
    if not chunks or vectors is None:
        chunks, vectors = load_index()
    if not chunks or vectors is None:
        return []

    questionVector = np.asarray(embed_texts([question])[0], dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1)
    questionNorm = np.linalg.norm(questionVector)
    similarities = vectors @ questionVector / np.maximum(norms * questionNorm, 1e-8)

    topIndices = np.argsort(-similarities)[:min(topK, len(chunks))]
    references = []
    for rank, idx in enumerate(topIndices, 1):
        references.append({
            "rank": rank,
            "id": chunks[idx]["id"],
            "source": chunks[idx]["source"],
            "section": chunks[idx]["section"],
            "score": float(similarities[idx]),
            "text": chunks[idx]["text"],
        })

    return references


def rag_answer(question, topK=TOP_K, model=CHAT_MODEL, chunks=None, vectors=None):
    references = retrieve(question, chunks, vectors, topK)
    if not references:
        return {
            "answer": "知识索引尚未建立，请先在 RAG 模式下点击“重建知识索引”。",
            "references": [],
            "error": True,
        }

    contextLines = []
    for ref in references:
        contextLines.append(
            f"[{ref['rank']}] 来源：{ref['source']} / {ref['section']}\n{ref['text']}"
        )
    context = "\n\n".join(contextLines)
    userContent = f"用户问题：{question}\n\n参考资料：\n{context}"

    client = None
    try:
        client = _get_client()
        response = _retry_call(
            lambda: client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": userContent},
                ],
                temperature=0.1,
            )
        )
        answer = response.choices[0].message.content or ""
        return {"answer": answer.strip(), "references": references, "error": False}
    except Exception as e:
        return {
            "answer": f"Qwen RAG 调用失败：{type(e).__name__}: {str(e)[:200]}",
            "references": references,
            "error": True,
        }
    finally:
        _close_client(client)


QUERY_PLAN_PROMPT = (
    "你是知识库检索查询规划器。目标是把用户问题转成能命中条款的检索关键词，不是复述问题。\n"
    "只输出严格 JSON：{\"queries\":[\"检索词1\",\"检索词2\"]}，不要解释。\n"
    "生成 2-3 条短语式检索词，不要用疑问句，也不要只做同义改写：\n"
    "1) 必须保留用户问题中的核心对象原词，不得替换成近义词；\n"
    "2) 每条检索词必须形如“范围 + 对象 + 检索维度”，至少包含一个检索维度词；\n"
    "3) 检索维度词从这些类别中选：参数表、性能指标、额定值、处理能力、最大值、最小值、范围、"
    "控制范围、检定周期、校准、操作步骤、故障处理、维护周期；\n"
    "4) 用户问参数或数值时，至少一条必须包含“参数表”或“性能指标”；"
    "不要把“最大”“额定”直接拼到对象后，要同时用同类参数名检索，如额定、瞬时、范围、处理能力、控制范围；\n"
    "5) 用户使用泛称时，补充该类别下可能的具体设备或对象名称；可补充同一范围内未明说的具体名称，"
    "但不得引入其他站室或其他业务领域。\n"
    "每条不超过 40 字。"
)


def _parse_query_plan(text, question):
    """解析查询规划结果，失败时回退到原问题。"""
    fallback = [question]
    try:
        content = str(text or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        data = json.loads(content)
        queries = data.get("queries") if isinstance(data, dict) else None
        if not isinstance(queries, list):
            return fallback
        result = []
        for item in queries:
            query = str(item or "").strip()[:80]
            if query and query not in result:
                result.append(query)
            if len(result) >= 3:
                break
        return result or fallback
    except Exception as e:
        logger.warning("查询规划结果解析失败: %s", e)
        return fallback


def _plan_rag_queries(question):
    """用 Qwen 先分析用户问题，生成多路检索词。"""
    client = None
    try:
        client = _get_client()
        response = _retry_call(
            lambda: client.chat.completions.create(
                model=CHAT_MODEL,
                messages=[
                    {"role": "system", "content": QUERY_PLAN_PROMPT},
                    {"role": "user", "content": question},
                ],
                temperature=0.0,
                max_tokens=300,
                stream=False,
            )
        )
        return _parse_query_plan(response.choices[0].message.content or "", question)
    except Exception as e:
        logger.warning("查询规划调用失败，改用原问题: %s", e)
        return [question]
    finally:
        _close_client(client)


RAG_STATIONS = ("北京站", "天津站", "武清站", "总控室", "调控中心")
_RAG_REFINE_STOPWORDS = {
    "MPa", "立方米", "参数", "额定", "设计", "标准", "规定", "控制", "运行", "检查",
    "执行", "技术", "方法", "设备", "文件", "不得", "批准", "原文件", "操作规程",
    "容器", "压差", "压力", "温度", "流量", "周期",
}


def _refine_queries(question, refs):
    """从首轮命中文本里提取具体名词，生成第二轮检索词；不写死任何设备名。"""
    try:
        import jieba
        import jieba.analyse
    except ImportError:
        return []
    text = " ".join(str(item.get("text", "")) for item in refs[:8])
    if not text:
        return []
    station = next((s for s in RAG_STATIONS if s in question), "")
    stationPrefix = f"{station} " if station else ""
    candidates = []

    for term in jieba.analyse.extract_tags(text, topK=20):
        term = str(term).strip()
        if len(term) < 2 or len(term) > 8 or term in question or term in _RAG_REFINE_STOPWORDS:
            continue
        if re.fullmatch(r"[\d.\-]+", term):
            continue
        candidates.append(term)

    coreTerms = [
        term for term in jieba.lcut(question)
        if len(term) >= 2 and term not in RAG_STATIONS and term not in _RAG_REFINE_STOPWORDS
    ]
    prefixStopwords = {"投入", "选择", "使用", "合理", "相关", "根据", "进行", "通过", "采用", "现场"}
    specificCandidates = []
    for core in coreTerms[:2]:
        pattern = re.compile(rf"([\u4e00-\u9fa5]{{2}}|[A-Za-z]{{2,4}})\s*{re.escape(core)}(器|系统|设备)?")
        for match in pattern.finditer(text):
            prefix = match.group(1)
            if prefix in prefixStopwords:
                continue
            candidate = (prefix + core + (match.group(2) or "")).replace(" ", "")
            if len(candidate) >= 2 and candidate not in question and candidate not in _RAG_REFINE_STOPWORDS:
                specificCandidates.append(candidate)

    candidates = specificCandidates + candidates
    result = []
    for candidate in candidates:
        query = f"{stationPrefix}{candidate} 性能指标"
        if query not in result:
            result.append(query)
        if len(result) >= 4:
            break
    return result


def _local_rag_context(question, topK=8, queries=None, refine=False,
                       weights=None, max_context_chars=6000, first_refs=None):
    """本地知识库检索，返回 (提问内容, 引用列表, 错误结果)。"""
    from app.services.rag_client import retrieve_open

    rawRefs = []
    seen = set()

    def add_refs(refs):
        for item in refs or []:
            key = str(item.get("evidence_id") or item.get("text", "")[:120]).strip()
            if not key or key in seen:
                continue
            seen.add(key)
            rawRefs.append(item)

    for index, query in enumerate(queries or [question]):
        if index == 0 and first_refs is not None:
            refs = first_refs
        else:
            _, refs = retrieve_open(query, top_k=topK if index == 0 else 4, weights=weights)
        add_refs(refs)
        # 前两路必跑：原问题 + 参数类通用维度词，避免第一路占满后漏掉参数表
        if len(rawRefs) >= topK and index >= 1:
            break

    if refine and rawRefs:
        for query in _refine_queries(question, rawRefs):
            _, refs = retrieve_open(query, top_k=4, weights=weights)
            add_refs((refs or [])[:3])
            if len(rawRefs) >= max(topK, 16):
                break

    rawRefs = rawRefs[:max(topK, 16 if refine else 12)]
    if refine and _is_param_question(question):
        def _paramPriority(item):
            text = str(item.get("text", ""))
            file = str(item.get("file", ""))
            if "知识点补充" in file:
                return 0
            if "设备名称" in text and "性能指标" in text:
                return 1
            if "性能指标" in text:
                return 2
            return 3
        rawRefs.sort(key=_paramPriority)
    if not rawRefs:
        return None, [], {
            "answer": "本地知识库检索服务当前不可用或未建立索引，未能获取条款。请启动本地知识库服务并确认索引已建立后重试。",
            "references": [],
            "error": True,
        }

    userContent, references = _format_rag_context(question, rawRefs, max_context_chars)
    return userContent, references, None


def _format_rag_context(question, rawRefs, max_context_chars, *, checklist=False):
    references = []
    contextLines = []
    used = 0
    for rank, item in enumerate(rawRefs, 1):
        version = str(item.get("version") or "").strip()
        clause = str(item.get("clause") or "").strip()
        section = " / ".join(x for x in (version and f"v{version}", clause and f"§{clause}") if x) or "正文"
        if checklist and item.get("chapter"):
            section = f"{section} / {item['chapter']}"
        if checklist and item.get("layer") == "supplement":
            section = f"{section}（知识点补充，仅用于说明设备口径）"
        ref_id = str(item.get("evidence_id", ""))
        text = str(item.get("text", ""))
        block = f"[{rank}] 来源：{displaySource(item.get('source', '本地知识库'))} / {section}（引用号 {ref_id}）\n{text}"
        if used + len(block) > max_context_chars:
            break
        contextLines.append(block)
        used += len(block)
        references.append({
            "rank": rank,
            "id": ref_id,
            "source": item.get("source", "本地知识库"),
            "section": section,
            "score": float(item.get("score") or 0),
            "text": text,
        })
    deviceNames = []
    for item in rawRefs:
        for match in re.finditer(r"设备名称[：:]\s*([^\s；;，,。]+)", str(item.get("text", ""))):
            name = match.group(1).strip()
            if name and name not in deviceNames:
                deviceNames.append(name)
    deviceLine = f"参考片段涉及设备：{'、'.join(deviceNames)}\n" if deviceNames else ""
    instructions = (
        "按原文顺序用表格列出设备、检查项目、检查方法、检查标准，每行标注引用。"
        "按岗位原文说明执行和复核职责。区分设备口径，检查表只适用于所属规程的设备。"
        "若其他设备的检查项目在所给依据中未明确，请说明本次资料未明确。\n"
        if checklist else ""
    )
    context = f"用户问题：{question}\n{deviceLine}{instructions}\n本地知识库条款：\n"
    return context + "\n\n".join(contextLines), references


def _online_rag_context(question, top_k, station):
    from app.services.rag_client import retrieve_open_checklist

    max_context_chars = 12000
    weights = _station_bias(question, station)
    stations = [name for name in _STATION_CODES if name in question]
    parameter_question = _is_param_question(question)
    first_refs = None
    if len(stations) == 1 and not parameter_question and filter_checklist_device(question, stations[0]):
        first_refs, checklist = retrieve_open_checklist(
            question, top_k, weights, _STATION_CODES[stations[0]],
        )
        if checklist:
            context, refs = _format_rag_context(
                question, checklist, max_context_chars, checklist=True,
            )
            if len(refs) == len(checklist):
                return context, refs, None, [question]

    queries = _plan_rag_queries(question)
    queries = [question] + [q for q in queries if q != question][:2]
    if parameter_question:
        generic_query = f"{question} 性能指标 参数表 范围"
        if generic_query not in queries:
            queries.insert(1, generic_query)
    context, refs, error = _local_rag_context(
        question, top_k, queries=queries, refine=True, weights=weights,
        max_context_chars=max_context_chars, first_refs=first_refs or None,
    )
    return context, refs, error, queries


def local_rag_answer(question, topK=10, model=CHAT_MODEL, station="",
                     client_type="qwen", thinking=False):
    """知识库+Qwen / 知识库+Hy4-Flash：从本地 RAG 检索条款，再用在线模型生成带引用的答案。"""
    try:
        from app.services.ai_mode import is_local_mode
        if is_local_mode():
            return {"answer": "当前为本地模式，在线问答已停用。请切换在线模式或使用「知识库+本地大模型」。",
                    "references": [], "queries": [], "error": True}
    except ImportError:
        pass
    userContent, references, error, queries = _online_rag_context(question, topK, station)
    if error:
        error["queries"] = queries
        return error

    client = None
    try:
        client = _get_client(client_type)
        use_model = {"hy4": HY4_MODEL, "deepseek": DS_MODEL}.get(client_type, model)
        extra = {}
        if client_type in ("hy4", "deepseek"):
            extra["extra_body"] = {"thinking": {"type": "enabled" if thinking else "disabled"}}
        response = _retry_call(
            lambda: client.chat.completions.create(
                model=use_model,
                messages=[
                    {"role": "system", "content": QWEN_RAG_SYSTEM_PROMPT},
                    {"role": "user", "content": userContent},
                ],
                temperature=0.1,
                **extra,
            )
        )
        answer = (response.choices[0].message.content or "").strip()
        if not answer:
            return {"answer": "模型未返回回答内容，请重试或切换问答模式。",
                    "references": references, "queries": queries, "error": True}
        return {"answer": answer, "references": references, "queries": queries, "error": False}
    except Exception as e:
        return {
            "answer": f"知识库问答调用失败：{type(e).__name__}: {str(e)[:200]}",
            "references": references,
            "queries": queries,
            "error": True,
        }
    finally:
        _close_client(client)


def local_model_rag_answer(question, topK=8):
    """知识库+本地大模型：检索走本地知识库，生成走本机 llama.cpp 服务。"""
    userContent, references, error = _local_rag_context(question, topK)
    if error:
        return error
    if not local_server_available():
        return {
            "answer": "本地大模型服务未启动，请先运行本地模型启动脚本。",
            "references": references,
            "error": True,
        }

    conf = get_local_config()
    try:
        client = make_cached_openai_client(api_key="local", base_url=conf["base_url"])
        response = client.chat.completions.create(
            model=conf["model"],
            messages=[
                {"role": "system", "content": LOCAL_RAG_SYSTEM_PROMPT},
                {"role": "user", "content": userContent},
            ],
            temperature=0.1,
            max_tokens=1024,
            stream=False,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        answer = response.choices[0].message.content or ""
        return {"answer": answer.strip(), "references": references, "error": False}
    except Exception as e:
        return {
            "answer": f"本地大模型问答调用失败：{type(e).__name__}: {str(e)[:200]}",
            "references": references,
            "error": True,
        }
