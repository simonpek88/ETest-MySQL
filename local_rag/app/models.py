# -*- coding: utf-8 -*-
"""本地 Embedding 与 Reranker 模型加载（GPU / CPU）。

Embedding 启动时加载；Reranker 延迟到首次重排时按需加载，
避免 use_reranker=false 的进程占用额外显存/内存和加载时间。
"""
import logging
import threading
import time

import torch
from sentence_transformers import CrossEncoder, SentenceTransformer

from .config import SETTINGS

logger = logging.getLogger(__name__)
_INSTANCE = None


def resolve_reranker_config(conf=None):
    """解析当前启用的 reranker 名称与路径，兼容旧的 models.reranker 配置。"""
    conf = conf if conf is not None else SETTINGS["models"]
    profiles = conf.get("reranker_profiles") or {}
    if profiles:
        name = conf.get("active_reranker") or next(iter(profiles))
        if name not in profiles:
            raise ValueError(
                f"未知 reranker profile: {name}（可选: {', '.join(profiles)}）"
            )
        return name, profiles[name]
    path = conf.get("reranker")
    if not path:
        raise ValueError("models 配置缺少 active_reranker/reranker_profiles 或 reranker")
    return "default", path


class Models:
    def __init__(self):
        conf = SETTINGS["models"]
        device = conf["device"]
        if device == "cuda" and not torch.cuda.is_available():
            device = "cpu"

        self.device = device
        self._embed_model_kwargs = self._dtype_kwargs(device, conf.get("dtype"))
        self._reranker = None
        self._reranker_lock = threading.Lock()
        self.reranker_load_seconds = None
        t0 = time.perf_counter()
        self.embedder = SentenceTransformer(
            conf["embedding"], device=device, **self._embed_model_kwargs
        )
        self.embedder_load_seconds = round(time.perf_counter() - t0, 3)
        self.dim = self.embedder.get_embedding_dimension()

    @staticmethod
    def _dtype_kwargs(device, dtype):
        if device not in ("cuda", "xpu") or not dtype:
            return {}
        mapping = {
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "float32": torch.float32,
        }
        if dtype not in mapping:
            raise ValueError(f"未知 dtype: {dtype}")
        return {"model_kwargs": {"torch_dtype": mapping[dtype]}}

    @property
    def reranker_name(self):
        return resolve_reranker_config()[0]

    @property
    def reranker_path(self):
        return resolve_reranker_config()[1]

    @property
    def reranker_loaded(self):
        return self._reranker is not None

    def ensure_reranker(self):
        """按需加载当前 active_reranker，多次调用只加载一次。"""
        if self._reranker is not None:
            return self._reranker
        with self._reranker_lock:
            if self._reranker is None:
                conf = SETTINGS["models"]
                name, path = resolve_reranker_config(conf)
                max_length = conf.get("reranker_max_length")
                reranker_dtype = conf.get("reranker_dtype") or conf.get("dtype")
                cross_kwargs = dict(self._dtype_kwargs(self.device, reranker_dtype))
                if max_length:
                    cross_kwargs["max_length"] = int(max_length)
                t0 = time.perf_counter()
                self._reranker = CrossEncoder(path, device=self.device, **cross_kwargs)
                self.reranker_load_seconds = round(time.perf_counter() - t0, 3)
                logger.info(
                    "reranker loaded: name=%s path=%s max_length=%s seconds=%.2f",
                    name, path, max_length or getattr(self._reranker, "max_length", "default"),
                    self.reranker_load_seconds,
                )
        return self._reranker

    @property
    def reranker(self):
        """兼容旧属性访问：访问时才触发加载。"""
        return self.ensure_reranker()

    @reranker.setter
    def reranker(self, value):
        self._reranker = value

    def encode_documents(self, texts, batch_size=16):
        return self.embedder.encode(
            texts,
            prompt="",
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )

    def encode_queries(self, texts):
        return self.embedder.encode(
            texts,
            prompt_name="query",
            batch_size=int(SETTINGS["models"].get("embed_batch_size", 16) or 16),
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )

    def encode_query(self, text):
        return self.encode_queries([text])[0]

    def rerank(self, query, texts):
        if not texts:
            return []
        pairs = [[query, t] for t in texts]
        batch_size = int(SETTINGS["models"].get("rerank_batch_size", 16) or 16)
        scores = self.ensure_reranker().predict(
            pairs,
            batch_size=min(batch_size, max(len(pairs), 1)),
            show_progress_bar=False,
        )
        return scores.tolist() if hasattr(scores, "tolist") else list(scores)


def get_models():
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = Models()
    return _INSTANCE
