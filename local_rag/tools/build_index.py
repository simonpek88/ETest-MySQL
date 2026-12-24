# -*- coding: utf-8 -*-
"""本地知识库索引构建 CLI。

用法（项目根 或 本 tools/ 目录下均可）：
  python build_index.py --help                   # 显示本帮助
  python build_index.py --rebuild all            # 全量重建（覆盖）；必须显式指定
  python build_index.py --reset                  # 只清空本机构建目录的索引
  python build_index.py --status                 # 查看构建目录索引的来源分布
  python build_index.py --rebuild 北京站SOP      # 清除 BJ 旧索引并只重建该目录（合并回索引）
  python build_index.py --rebuild BJ             # 同上，用缩写
  python build_index.py 北京站SOP 总控室SOP      # 只重建指定目录并合并回索引
  python build_index.py --reload                 # 重载项目索引并核对版本
  python build_index.py --docs 北京站SOP [目录名|缩写 ...]  # 导出题库人工解析为站室 md 补充材料

--docs <目录名|缩写> [目录名|缩写 ...]：把 questions 表中带【人工解析】标记的题目导出为
  对应站室目录下的「<目录名>_题库解析补充.md」。只写 md 文件，不重建索引、不重载服务；
  需要入库时再单独执行 python build_index.py --rebuild <目录名|缩写>。
不带参数不会重建索引，只打印用法。
构建成功后会把整套索引发布到项目的 local_rag/data；局部构建以该目录的索引为基线。
"""
import json
import sys
import time
from collections import Counter
from pathlib import Path

# 兼容从项目根（python -m local_rag.tools.build_index）和本目录（python build_index.py）启动
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
import numpy as np

from app.services.knowledge_gap import export_gaps_by_station, gap_snapshot
from local_rag.app.config import PUBLISHED_INDEX_ROOT, SETTINGS, data_path, docs_root
from local_rag.app.index_files import INDEX_KEYS, index_build_lock, sync_index
from local_rag.app.ingest import (
    build_chunks_with_parents,
    load_manifest,
    load_table_parents,
    save_manifest,
    save_table_parents,
)
from local_rag.app.models import get_models
from local_rag.app.search import chunk_index_text, save_index_snapshot

MANUAL_MARKER = "【人工解析】"


def strip_analysis_marker(text):
    """去掉 qAnalysis 首尾的人工/AI 标记行，只留正文。"""
    value = (text or "").strip()
    if "\\n" in value:
        value = value.replace("\\\\n", "\n").replace("\\n", "\n")
    lines = value.splitlines()
    while lines and (lines[0].strip() == MANUAL_MARKER
                     or lines[0].strip().startswith(("【AI解析", "【存疑"))):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    while lines and (lines[-1].strip() == MANUAL_MARKER
                     or lines[-1].strip().startswith(("【AI解析", "【存疑"))):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    return "\n".join(lines).strip()


def resolve_dirs(args):
    """目录名或缩写 -> (dirs, codes)，保持顺序并去重。"""
    mapping = SETTINGS["data"]["docs_dirs"]
    dirs, codes = [], []
    for arg in args:
        if arg in mapping:
            d, c = arg, mapping[arg]
        elif arg in mapping.values():
            d = next(k for k, v in mapping.items() if v == arg)
            c = arg
        else:
            raise ValueError(f"未知目录或缩写: {arg}（可选: {list(mapping)}）")
        if d not in dirs:
            dirs.append(d)
            codes.append(c)
    return dirs, codes


def _all_gap_snapshot():
    """汇总所有站室已补充知识点，生成入库快照。"""
    rows = []
    for item in SETTINGS.get("source_catalog", []):
        if item.get("type") != "station" or not item.get("name"):
            continue
        for chapter, point, content, clause in export_gaps_by_station(item["name"]):
            rows.append((item["name"], chapter, point, content, clause))
    return gap_snapshot(rows)


def clear_sources(codes):
    """从 manifest 和索引中移除指定来源。"""
    manifest = load_manifest()
    before = len(manifest["documents"])
    manifest["documents"] = [d for d in manifest["documents"]
                             if d.get("source") not in codes]
    save_manifest(manifest)
    print(f"manifest: {before} -> {len(manifest['documents'])} 条", flush=True)

    chunk_path, vector_path = data_path("chunks"), data_path("vectors")
    if chunk_path.exists() and vector_path.exists():
        chunks = json.loads(chunk_path.read_text(encoding="utf-8"))
        vectors = np.load(vector_path)
        keep = [i for i, c in enumerate(chunks) if c.get("source") not in codes]
        save_index_snapshot([chunks[i] for i in keep], vectors[keep])
        print(f"索引: {len(chunks)} -> {len(keep)} 条", flush=True)

    parents = [p for p in load_table_parents() if p.get("source") not in codes]
    save_table_parents(parents)


def build_with_progress(source_codes=None, merge=False):
    """分批编码并打印进度；merge=True 时合并进现有索引。"""
    chunks, parents = build_chunks_with_parents(source_codes)
    if not chunks:
        print("没有可索引的文档", flush=True)
        return False

    print(f"切片完成: {len(chunks)} 条（表格父块 {len(parents)} 个），开始编码...",
          flush=True)
    models = get_models()
    batch_size = int(SETTINGS["models"].get("embed_batch_size", 4))
    vectors = []
    t0 = time.time()
    for start in range(0, len(chunks), batch_size):
        batch = [chunk_index_text(c) for c in chunks[start:start + batch_size]]
        vectors.extend(models.encode_documents(batch, batch_size=batch_size))
        done = min(start + batch_size, len(chunks))
        if done % 160 == 0 or done == len(chunks):
            elapsed = time.time() - t0
            speed = done / max(elapsed, 0.1)
            eta = (len(chunks) - done) / max(speed, 0.1)
            print(f"  进度 {done}/{len(chunks)} ({done * 100 // len(chunks)}%)  "
                  f"已用 {elapsed:.0f}s  预计还需 {eta:.0f}s", flush=True)

    new_vectors = np.vstack(vectors).astype(np.float32)
    # 只有指定来源的局部刷新才合并；无条件合并会复制整库
    merge = bool(merge and source_codes)
    if merge:
        chunk_path, vector_path = data_path("chunks"), data_path("vectors")
        if chunk_path.exists() and vector_path.exists():
            old_chunks = json.loads(chunk_path.read_text(encoding="utf-8"))
            old_vectors = np.load(vector_path)
            if old_vectors.ndim != 2 or old_vectors.shape[1] != new_vectors.shape[1]:
                raise ValueError(
                    f"向量维度不一致: 旧索引 {old_vectors.shape} vs 新切片 {new_vectors.shape}，"
                    "请全量重建索引"
                )
            replaced = set(source_codes)
            keep = [i for i, c in enumerate(old_chunks) if c.get("source") not in replaced]
            chunks = [old_chunks[i] for i in keep] + chunks
            new_vectors = np.vstack([old_vectors[keep], new_vectors]).astype(np.float32) if keep else new_vectors
        replaced = set(source_codes)
        parents = [p for p in load_table_parents()
                   if p.get("source") not in replaced] + parents
        print(f"合并后索引: {len(chunks)} 条，表格父块 {len(parents)} 个", flush=True)

    save_index_snapshot(chunks, new_vectors, extra_meta={"gap_snapshot": _all_gap_snapshot()})
    save_table_parents(parents)
    print(f"索引写入完成, 耗时 {time.time() - t0:.1f}s", flush=True)
    return True


def rebuild_and_publish(targets=None):
    """先准备局部构建基线，再发布成功生成的整套索引。"""
    data = SETTINGS["data"]
    original_dirs = data["docs_dirs"]
    dirs, codes = resolve_dirs(targets) if targets else ([], [])
    with index_build_lock():
        if codes:
            baseline = sync_index(publish=False)
            if baseline:
                print(f"构建基线: {baseline['index_id']}", flush=True)
            data["docs_dirs"] = {name: original_dirs[name] for name in dirs}
        try:
            if not build_with_progress(source_codes=codes or None, merge=bool(codes)):
                return
            meta = sync_index(publish=True)
            print(f"已发布项目索引: {meta['index_id']}", flush=True)
            status()
        finally:
            data["docs_dirs"] = original_dirs


def reload_published_index():
    meta_path = data_path("index_meta", published=True)
    try:
        if not meta_path.is_file():
            raise ValueError(f"项目索引尚未同步或发布: {meta_path}")
        index_id = json.loads(meta_path.read_text(encoding="utf-8")).get("index_id")
        if not index_id:
            raise ValueError(f"索引元数据缺少 index_id: {meta_path}")
        server = SETTINGS["server"]
        response = httpx.post(
            f"http://{server['host']}:{server['port']}/v1/reload",
            params={"expected_index_id": index_id}, timeout=60, trust_env=False,
        )
        response.raise_for_status()
        result = response.json()
        if result.get("index_id") != index_id:
            raise ValueError(f"服务报告的索引版本为 {result.get('index_id')}，预期为 {index_id}")
        if result.get("index_dir") != str(PUBLISHED_INDEX_ROOT):
            raise ValueError("服务未确认项目索引目录，请重启 RAG 服务以加载新版代码")
        print(f"已重载项目索引: {index_id}，{result['chunks']} 条", flush=True)
    except httpx.HTTPStatusError as exc:
        print(f"重载失败（HTTP {exc.response.status_code}）: {exc.response.text}", file=sys.stderr)
        raise SystemExit(1) from None
    except (OSError, ValueError, httpx.RequestError) as exc:
        print(f"重载失败: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


def export_manual_analysis(dirs):
    """从 questions 表导出带【人工解析】标记的题，写入对应站室目录的 md 文件。"""
    catalog = {item["dir"]: item for item in SETTINGS.get("source_catalog", [])}
    from mysql_pool import get_connection
    conn = get_connection()
    try:
        cur = conn.cursor()
        for dir_name in dirs:
            item = catalog.get(dir_name, {})
            station = item.get("name", "")
            if item.get("type") != "station" or not station:
                print(f"跳过 {dir_name}: 非站室目录或未配置站室名", flush=True)
                continue
            cur.execute(
                "SELECT chapterName, qAnalysis FROM questions "
                "WHERE StationCN = %s AND qAnalysis LIKE %s ORDER BY chapterName, ID",
                (station, f"%{MANUAL_MARKER}%"),
            )
            rows = cur.fetchall()
            lines = [f"# {station}题库人工解析", ""]
            section = ""
            for index, (chapter, analysis) in enumerate(rows, 1):
                if chapter != section:
                    section = chapter
                    lines.extend([f"## {chapter}", ""])
                body = strip_analysis_marker(analysis)
                lines.append(f"### 知识点{index}")
                lines.append("")
                lines.append(body if body else "（解析为空）")
                lines.append("")
            target = docs_root() / dir_name / f"{dir_name}_题库解析补充.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(lines), encoding="utf-8")
            print(f"{dir_name}({station}): 导出 {len(rows)} 条 -> {target}", flush=True)

            # 独立导出知识缺口表（已补充的考点），覆盖写入，不追加、不带题干
            # 导出前逐条查重：已被 SOP 现有条款完整覆盖的标记为「重复待删」，不写入 md
            try:
                from app.services.knowledge_gap import (
                    export_gaps_with_id, checkGapDuplicate, delete_gap,
                )
                gap_rows = export_gaps_with_id(station)
                gap_lines = [f"# {station}知识点补充", ""]
                gap_section = ""
                gap_index = 0
                skipped = []
                for gid, chapter, point, content, clause in gap_rows:
                    duplicated, reason = checkGapDuplicate(station, point, content)
                    if duplicated:
                        delete_gap(gid)
                        skipped.append((gid, str(point or "")[:30], reason))
                        continue
                    chapter = chapter or "未分类"
                    if chapter != gap_section:
                        gap_section = chapter
                        gap_lines.extend([f"## {chapter}", ""])
                    gap_index += 1
                    clause = str(clause or "").strip()
                    title = f"### {clause} 知识点{gap_index}" if clause else f"### 知识点{gap_index}"
                    gap_lines.extend([title, "", str(content).strip(), ""])
                gap_target = docs_root() / dir_name / f"{dir_name}_知识点补充.md"
                gap_target.write_text("\n".join(gap_lines), encoding="utf-8")
                print(f"{dir_name}({station}): 导出知识缺口 {gap_index} 条 -> {gap_target}", flush=True)
                if skipped:
                    print(f"{dir_name}({station}): 查重跳过 {len(skipped)} 条（已删除记录及关联数据）:", flush=True)
                    for gid, p, reason in skipped:
                        print(f"  ID={gid} {p}（{reason}）", flush=True)
            except Exception as exc:
                print(f"{dir_name}({station}): 知识缺口导出跳过（{exc}）", flush=True)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def status():
    chunk_path = data_path("chunks")
    if not chunk_path.exists():
        print("索引不存在")
        return
    chunks = json.loads(chunk_path.read_text(encoding="utf-8"))
    print(f"索引: {len(chunks)} 条")
    print("来源分布:", dict(Counter(c.get("source") for c in chunks)))


def main():
    args = sys.argv[1:]
    if "--help" in args or "-h" in args or not args:
        print(__doc__)
        return

    if "--status" in args:
        status()
        return

    if "--reload" in args:
        reload_published_index()
        return

    if "--reset" in args:
        with index_build_lock():
            for key in INDEX_KEYS:
                data_path(key).unlink(missing_ok=True)
        print("已清空本机构建索引，如需重建请运行: python build_index.py --rebuild all")
        return

    if "--rebuild" in args:
        i = args.index("--rebuild")
        targets = []
        for a in args[i + 1:]:
            if a.startswith("--"):
                break
            targets.append(a)
        if not targets:
            print("用法: python build_index.py --rebuild <目录名|缩写|all>")
            return
        rebuild_and_publish(None if "all" in targets else targets)
        return

    if "--docs" in args:
        i = args.index("--docs")
        targets = []
        for a in args[i + 1:]:
            if a.startswith("--"):
                break
            targets.append(a)
        if not targets:
            print("用法: python build_index.py --docs <目录名|缩写>")
            return
        try:
            dirs, _ = resolve_dirs(targets)
            export_manual_analysis(dirs)
        except ValueError as exc:
            print(exc)
        return

    wanted = [a for a in args if not a.startswith("--")]
    if wanted:
        rebuild_and_publish(wanted)
        return

    print(__doc__)


if __name__ == "__main__":
    main()
