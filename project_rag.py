# coding utf-8
import json
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import commFunc
from app.services.ai_http import make_cached_openai_client, make_openai_client
from app.services.ai_local import get_local_config, local_server_available

ROOT = Path(__file__).resolve().parent
DEMO_DIR = ROOT / "Demo"
CHUNK_FILE = DEMO_DIR / "rag_chunks.json"
VECTOR_FILE = DEMO_DIR / "rag_vectors.npy"

EMBEDDING_MODEL = "text-embedding-v4"
CHAT_MODEL = "qwen-max"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
KEY_NAME = "tyqw"

CHUNK_SIZE = 700
CHUNK_OVERLAP = 100
TOP_K = 5

SYSTEM_PROMPT = (
    "你是 E-Test 安全生产业务学习考试系统的项目知识库助手。\n"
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
    "你是企业规章制度知识库问答助手，参考资料可能来自公司体系文件、操作规程、国家标准、行业法规和管理条例。\n"
    "只能根据提供的条款回答用户问题，不得编造条款中没有的信息。\n"
    "涉及操作步骤或技术参数的问题，按条款原文顺序列出，保留设备编号、阀号、仪表位号、数值等关键参数，不自行补充操作步骤。\n"
    "设备编号、阀号、仪表位号、数值、单位、条款号必须逐字引用参考片段原文；不得换算、取整、推断或补全原文未写明的操作步骤、参数与条件。\n"
    "如果参考资料不足以回答，明确说明“资料中没有明确说明”，不要自由发挥；回答中涉及的具体论点，若在参考片段中找不到依据就标注“该点资料未覆盖”，不要用常识补齐。\n"
    "禁止使用表情符号、感叹号和宣传式语气。\n"
    "每个结论都必须能在参考片段中找到直接依据，并在句末标注引用编号；找不到依据的内容不要输出。\n"
    "回答使用 Markdown，先给一句话结论，再列关键依据，语言简洁、正式。"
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
        (DEMO_DIR / "智能练习.txt", "Demo/智能练习.txt"),
    ]

    for path, source in fileSources:
        if not path.exists():
            continue
        if path.suffix.lower() in (".md", ".txt", ""):
            chunks.extend(_chunks_from_markdown(path, source))

    manual = DEMO_DIR / "ETest使用手册.docx"
    if manual.exists():
        chunks.extend(_chunks_from_docx(manual, "Demo/ETest使用手册.docx"))

    qaFile = DEMO_DIR / "project_qa_kb.json"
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
            chunks.extend(_chunk_paragraphs(qaParagraphs, "Demo/project_qa_kb.json", "项目问答"))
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


def _get_client():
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
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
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


def _local_rag_context(question, topK=8):
    """本地知识库检索，返回 (提问内容, 引用列表, 错误结果)。"""
    from app.services.rag_client import retrieve_open

    context, rawRefs = retrieve_open(question, top_k=topK)
    if not context:
        return None, [], {
            "answer": "本地知识库检索服务当前不可用或未建立索引，未能获取条款。请启动本地知识库服务并确认索引已建立后重试。",
            "references": [],
            "error": True,
        }

    references = []
    for rank, item in enumerate(rawRefs, 1):
        version = str(item.get("version") or "").strip()
        clause = str(item.get("clause") or "").strip()
        section = " / ".join(x for x in (version and f"v{version}", clause and f"§{clause}") if x) or "正文"
        references.append({
            "rank": rank,
            "id": item.get("evidence_id", ""),
            "source": item.get("source", "本地知识库"),
            "section": section,
            "score": float(item.get("score") or 0),
            "text": item.get("text", ""),
        })
    return f"用户问题：{question}\n\n本地知识库条款：\n{context}", references, None


def local_rag_answer(question, topK=8, model=CHAT_MODEL):
    """知识库+Qwen：从本地 RAG 检索条款，再用 Qwen 生成带引用的答案。"""
    try:
        from app.services.ai_mode import is_local_mode
        if is_local_mode():
            return {"answer": "当前为本地模式，在线 Qwen 问答已停用。请切换在线模式或使用「知识库+本地大模型」。",
                    "references": [], "error": True}
    except ImportError:
        pass
    userContent, references, error = _local_rag_context(question, topK)
    if error:
        return error

    client = None
    try:
        client = _get_client()
        response = _retry_call(
            lambda: client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": LOCAL_RAG_SYSTEM_PROMPT},
                    {"role": "user", "content": userContent},
                ],
                temperature=0.1,
            )
        )
        answer = response.choices[0].message.content or ""
        return {"answer": answer.strip(), "references": references, "error": False}
    except Exception as e:
        return {
            "answer": f"知识库问答调用失败：{type(e).__name__}: {str(e)[:200]}",
            "references": references,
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
