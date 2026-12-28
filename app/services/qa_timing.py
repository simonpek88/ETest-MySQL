"""企业知识库问答的分段耗时日志。"""
import logging
import time

logger = logging.getLogger(__name__)


def log_qa_phase(phase, started_at, status):
    logger.info(
        "knowledge_qa phase=%s duration_ms=%.1f status=%s",
        phase, (time.monotonic() - started_at) * 1000, status,
    )
