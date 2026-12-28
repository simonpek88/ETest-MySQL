# -*- coding: utf-8 -*-
"""本地知识库 RAG 检索服务（多来源）。

启动（在项目根目录执行）：
    python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765

首次使用需先建索引：
    python -m local_rag.tools.build_index --rebuild all
"""
import logging
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from .checklist_context import inspection_checklist_context
from .config import PUBLISHED_INDEX_ROOT, SETTINGS, data_path
from .index_files import index_build_lock, sync_index
from .search import build_index, get_index, reload_index

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _patchProactorConnReset():
    """过滤 Windows asyncio Proactor 连接被远端重置时的 shutdown 异常日志。

    对端断开后 socket.shutdown() 可能抛 ConnectionResetError（WinError 10054），
    asyncio 默认回调会打印整段 Traceback 并跳过后续关闭清理；这里吞掉该清理异常。
    """
    try:
        import asyncio.proactor_events as pe
        import socket
    except Exception:
        return
    cls = getattr(pe, "_ProactorBasePipeTransport", None)
    if cls is None or getattr(cls, "_etestConnLostPatched", False):
        return

    def _call_connection_lost(self, exc):
        if self._called_connection_lost:
            return
        try:
            self._protocol.connection_lost(exc)
        finally:
            if self._sock is not None and hasattr(self._sock, "shutdown") and self._sock.fileno() != -1:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
            self._sock = None
            server = self._server
            if server is not None:
                server._detach()
                self._server = None
            self._called_connection_lost = True

    cls._call_connection_lost = _call_connection_lost
    cls._etestConnLostPatched = True


_patchProactorConnReset()

app = FastAPI(title="本地知识库 RAG 检索服务", version="0.2.0")


@app.on_event("startup")
def warmup():
    """启动时预加载模型，避免首次检索请求等待数秒。"""
    try:
        from .models import get_models
        models = get_models()
        if SETTINGS["retrieval"].get("use_reranker"):
            models.ensure_reranker()
        logger.info("模型预加载完成（reranker loaded=%s）", models.reranker_loaded)
    except Exception:
        logger.exception("模型预加载失败")


class SearchRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(..., description="题干")
    chapter: str = Field("", description="章节名，可选")
    top_k: int = Field(0, ge=0, le=100, description="返回条数，0 表示用配置默认值")
    source: str = Field("", description="站室名或来源代码；filter 模式为代码，rank 模式为站室名")
    mode: Literal["", "filter", "rank"] = Field("filter", description="filter=按来源过滤，rank=按来源加权排序，空=不限制")
    sources: list[str] | None = Field(None, description="来源白名单（硬过滤，优先于 source）；显式传 [] 表示无可用来源")
    weights: dict[str, float] | None = Field(
        None,
        description="显式来源权重：权重 > 0 的来源参与并加权，<= 0 或未列出的来源不参与；传 None/{} 表示不启用（走原有 mode/order 逻辑）",
    )
    order: list[str] | None = Field(None, description="rank 模式的来源顺序（权重按位置递减）；缺省用 source_rank")
    evidence_only: bool = Field(False, description="只返回带真实条款号的依据层原文块")
    max_supplement: int | None = Field(None, ge=0, le=100, description="讲解层切片最多保留条数")
    chapter_hint: str = Field("", description="章节软提示：匹配章节的候选加权/重排偏置，不做硬过滤")
    chapter_weight: float | None = Field(None, ge=0, le=5, description="章节软加权系数（RRF 加权乘 1+w）")
    chapter_bonus: float | None = Field(None, ge=0, le=10, description="章节命中候选的重排分数偏置")
    expand_table_parents: bool | None = Field(None, description="表格行命中时补全父表上下文（表头+相关行），默认按服务端配置")
    options: list[str] | None = Field(None, max_length=8, description="选择题全部选项文本，用于选项级补充检索，不包含标准答案")
    option_recall: bool | None = Field(None, description="选项级补充检索开关，默认按服务端配置")
    debug: bool = Field(False, description="为 true 时返回各阶段候选与分数，便于排查")
    checklist_source: str = Field("", max_length=24, description="为该站室检查表问答附带完整结构化依据")
    qa_diagnostics: bool = Field(False, description="记录问答检索耗时并返回实际检索版本")


class HealthResponse(BaseModel):
    status: str
    index_exists: bool
    chunks: int = 0
    dimension: int = 0
    index_id: str = ""
    built_at: str = ""


@app.get("/health", response_model=HealthResponse)
def health():
    chunk_path = data_path("chunks", published=True)
    exists = chunk_path.exists()
    chunks = 0
    if exists:
        import json
        with open(chunk_path, "r", encoding="utf-8") as f:
            chunks = len(json.load(f))
    dimension = 0
    if exists:
        import numpy as np
        vec_path = data_path("vectors", published=True)
        if vec_path.exists():
            dimension = int(np.load(vec_path, mmap_mode="r").shape[1])
    index_id, built_at = "", ""
    meta_path = data_path("index_meta", published=True)
    if meta_path.exists():
        try:
            import json
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            index_id = meta.get("index_id", "")
            built_at = meta.get("built_at", "")
        except Exception:
            logger.warning("index_meta 读取失败", exc_info=True)
    return HealthResponse(status="ok", index_exists=exists, chunks=chunks, dimension=dimension,
                          index_id=index_id, built_at=built_at)


@app.get("/v1/sources")
def sources():
    """返回 source_catalog 来源清单，供 ETest 管理页动态生成配置项。"""
    return {
        "sources": [
            {
                "code": item["code"],
                "name": item["name"],
                "type": item.get("type", ""),
                "rank": item.get("rank", 99),
            }
            for item in SETTINGS.get("source_catalog", [])
        ]
    }


@app.post("/v1/reindex")
def reindex():
    try:
        with index_build_lock():
            count = build_index()
            if count:
                sync_index(publish=True)
        note = "索引已发布到项目目录，调用 /v1/reload 生效" if count else "没有可索引的文档"
        return {"status": "ok", "chunks": count, "note": note}
    except Exception as e:
        logger.exception("reindex failed")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e


@app.post("/v1/reload")
def reload(expected_index_id: str | None = None):
    """将项目目录中的索引读入内存，失败时保留原索引。"""
    try:
        index = reload_index(expected_index_id=expected_index_id)
        info = index.info()
        return {"status": "ok", "chunks": len(index.chunks),
                "index_id": info["index_id"], "built_at": info["built_at"],
                "index_dir": str(PUBLISHED_INDEX_ROOT),
                "tokenizer": info["tokenizer"]}
    except Exception as e:
        logger.exception("reload failed")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e


@app.get("/v1/index_count")
def index_count():
    """查看服务内存中当前索引条数（诊断用）。"""
    try:
        index = get_index()
        return {"status": "ok", **index.info(), "qa_retrieval_version": index.qa_retrieval_version()}
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        logger.exception("index_count failed")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e


@app.post("/v1/search")
def search(req: SearchRequest):
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    if req.mode not in ("", "filter", "rank"):
        raise HTTPException(status_code=400, detail="mode 只能是 filter、rank 或空字符串")
    if req.top_k < 0 or req.top_k > 100:
        raise HTTPException(status_code=400, detail="top_k 必须在 0~100 之间")
    query = question
    try:
        index = get_index()
        qa_version = index.qa_retrieval_version() if req.qa_diagnostics else ""
        results, debug = index.retrieve(
            query, req.top_k or None, source=req.source, mode=req.mode,
            sources=req.sources, order=req.order, weights=req.weights,
            include_debug=req.debug, chapter=req.chapter,
            evidence_only=req.evidence_only, max_supplement=req.max_supplement,
            chapter_hint=req.chapter_hint, chapter_weight=req.chapter_weight,
            chapter_bonus=req.chapter_bonus,
            expand_table_parents=req.expand_table_parents,
            options=req.options, option_recall=req.option_recall,
            qa_diagnostics=req.qa_diagnostics,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    payload = {
        "results": results,
        "count": len(results),
        "query": query,
    }
    if debug is not None:
        payload["debug"] = debug
    if qa_version:
        payload["qa_retrieval_version"] = qa_version
    if req.checklist_source:
        station = SETTINGS["sources"].get(req.checklist_source, "")
        payload["checklist_context"] = inspection_checklist_context(
            index, query, station, req.checklist_source, results,
        )
    return payload
