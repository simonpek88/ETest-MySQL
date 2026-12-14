# 本地 RAG 检索服务部署方案 v2

执行对象：CodeBuddy。本文替代 v1，仅建设独立、通用、完全本地运行的知识检索服务。

> **当前实现状态（2026-12-14）**：本文是目标规范，本地实际部署是简化实现，二者差异如下。实际安装、目录映射、CLI 维护与跨机器部署以项目根目录 `Handout.md` 为准。
>
> | 规范目标 | 实际实现 |
> |---|---|
> | Qdrant + SQLite 持久化、多知识库 `kb_id` | numpy `vectors.npy` + `chunks.json` + `manifest.yaml` 三个文件；按 `source` 区分来源 |
> | Docling/OCR 解析 PDF/XLSX/扫描件 | 仅 python-docx 解析 DOCX 正文与表格 |
> | 版本号 `version_id`、supersede、生效确认 | 已取消版本号；更新流程为清除该来源索引后 `--rebuild` |
> | 管理界面 | 无；仅 FastAPI + CLI `build_index.py` |
> | `/v1/kbs`、`/v1/jobs`、`/v1/evidence` 等接口 | 仅 `/health`、`/v1/reindex`、`/v1/search` |
> | 检索过滤 `kb_id`/`filters`/`status` | `source` + `mode`（`filter` 按来源过滤 / `rank` 按来源加权） |
> | 30 条标注查询验收、Recall 指标 | 未执行；rerank 默认关闭（实测 20 候选约 9 秒，CPU/GPU 差异明显） |
> | 多查询 `/v1/search/batch` | 未实现 |

## 1. 范围与执行要求

实际检查环境、开发、安装、下载模型、启动服务、测试并交付运行说明。不得修改任何已有应用或其配置，不实现生成式问答、在线模型接口、API 密钥管理、模型路由或业务逻辑。RAG 在本文中特指供外部应用调用的文档检索层；不包含生成环节。首次安装允许下载依赖及权重，之后导入、OCR、向量化、检索、重排全部离线运行。不得自动使用云服务替代本地组件。

检查操作系统、CPU、RAM、GPU、驱动、磁盘、Python、Docker、端口及网络。优先支持目标机器实际操作系统；默认单用户、本机访问。不得覆盖已有文件或删除已有数据。无 GPU 时应能使用 CPU。内存 16GB 起步、32GB 推荐，SSD 预留 30GB 为初始估算，实际以测试为准。

## 2. 技术栈

| 模块 | 选型 |
|---|---|
| 运行环境 | Python 3.11 优先，独立虚拟环境，按兼容性锁定依赖 |
| 文档解析 | Docling，TXT/MD/CSV 原生解析；XLSX 保留表格结构 |
| 本地 OCR | 优先验证 RapidOCR 中文识别，必要时选择兼容的本地实现 |
| Embedding | Qwen/Qwen3-Embedding-0.6B，1024 维，归一化，余弦距离 |
| 关键词检索 | jieba + rank-bm25，保留数字、单位、编号和否定词 |
| 向量存储 | Qdrant 本地持久化，优先 Docker；无 Docker 时使用 qdrant-client 本地模式 |
| 检索融合 | RRF |
| Reranker | Qwen/Qwen3-Reranker-0.6B |
| 元数据 | SQLite，事务及外键 |
| API | FastAPI + Uvicorn |
| 管理界面 | Streamlit，仅通过 API 访问 |

首版直接使用 Python 模块实现，不强制使用 LlamaIndex/LangChain，不引入 GraphRAG。模型、设备、缓存路径、检索参数和端口均可配置。

## 3. 安装与模型部署

- 检测环境并写入 reports/environment.md；根据硬件选择 CPU/CUDA/MPS，实际验证所选 dtype、batch 和运行稳定性。
- 安装 torch、transformers、sentence-transformers、huggingface-hub、docling、qdrant-client、jieba、rank-bm25、fastapi、uvicorn、streamlit、httpx、pydantic-settings、python-multipart、pytest 等必要依赖；锁定实际验证通过的版本，不虚构版本号。
- 下载官方模型，记录仓库 revision、缓存路径和维度。Embedding 查询按官方 instruction 格式编码，文档按官方文档编码方式处理；Reranker 使用官方 yes/no 打分模板或验证过的等价实现，不得以向量相似度冒充重排。
- 下载后设置离线加载，验证解析器及 OCR 的附加权重也已缓存。模型失败明确报错，不静默切换云端。限制输入长度并记录截断；CPU batch 初始 1–4，按实测调整。
- Qdrant Docker 端口仅绑定 127.0.0.1:6333，固定经验证的镜像版本和持久卷；本地模式仅允许单进程独占存储。API 默认 127.0.0.1:8765，UI 默认 127.0.0.1:8501，冲突时配置调整。
- 提供目标系统可运行的 setup/start/stop/backup/restore 脚本。停止脚本只终止本项目进程；不删除已有 Docker 卷。

## 4. 目录结构

```text
local-rag/
  app/{api,ingestion,retrieval,storage}/
  app/config.py
  ui/
  config/settings.yaml
  data/{originals,parsed,indexes,backups}/
  models/
  scripts/
  tests/
  reports/
  .gitignore
  requirements.lock
  README.md
```

所有路径可配置；数据、权重、实际资料、日志不提交 Git。

## 5. 文档管理与解析

支持 PDF（含扫描件）、DOCX、XLSX、TXT、MD、CSV。旧 DOC/XLS 若具备本地转换器则转换，否则明确提示不支持。保留原件、解析结果、导入进度及错误记录；禁止执行宏和嵌入脚本，限制文件大小，防止路径穿越。

按标题、章节、条款、列表、表格结构切片，目标 512 tokens、最大 1024 tokens、必要时重叠 64 tokens。长条款拆分保留编号及上下文，表格保留列名、单位、行列关系，过长时重复表头。原文与检索增强文本分别保存。OCR 低质量内容标记待核对，不猜测模糊数字。

元数据包括 kb_id、document_id、version_id、chunk_id、filename、sha256、title、section_path、clause_number、page_start/page_end、sheet_name、row_range、paragraph_range、effective_date、status、original_text、parser_version、model_revision。无法取得的定位字段为 null，禁止虚构页码。

支持多个独立知识库，按 SHA256 在库内去重；同一逻辑文档的新内容创建新版本，由用户确认生效，不按文件修改时间推断版本有效性。默认仅检索有效版本。新版本索引完成且校验通过才切换，失败保留旧版。SQLite 与 Qdrant 不共享事务，使用暂存索引、任务状态、重试及一致性修复；查询校验有效版本。删除须确认并同步清理索引，支持增量导入、更新及重建。

## 6. 混合检索

1. 接收通用 query 或 queries（多条独立检索词），保留原始文本；不依赖生成模型改写。
2. 按知识库、文档、版本、状态等过滤后执行稠密 Top30 与中文 BM25 Top30。确保两个检索路径使用同一过滤范围，避免失效资料混入。BM25 索引持久化或可确定性重建。
3. RRF 融合（k=60），去重后初始最多 30 个候选进入 reranker。返回前 8 个片段，可按同文档同版本补充相邻上下文，保留来源并控制返回长度。
4. 多查询分别执行检索，保留 query_id 与结果对应关系，不强制合并为单一排名。
5. 返回原文、定位、版本、各阶段分数、耗时及告警。分数不是正确概率；无结果返回空列表，不生成内容。低相关阈值必须基于验证集调优，不使用未经校准的固定置信度。

## 7. API 合同

统一 JSON、HTTP 状态码、可读错误信息。导入/重建使用持久任务 ID，支持状态查询及失败重试。提供 OpenAPI 文档和 curl/PowerShell 示例。接口版本化，不随意破坏兼容性。

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | /health | 服务、模型、存储及索引健康状态 |
| GET/POST | /v1/kbs | 列出/创建知识库 |
| GET/POST | /v1/kbs/{kb_id}/documents | 文档列表/上传（multipart） |
| GET | /v1/jobs/{job_id} | 导入及重建进度 |
| PATCH/DELETE | /v1/documents/{version_id} | 修改元数据、状态/删除指定版本 |
| POST | /v1/kbs/{kb_id}/reindex | 重建索引 |
| POST | /v1/search | 单查询检索 |
| POST | /v1/search/batch | 多查询检索 |
| GET | /v1/evidence/{evidence_id} | 原文及定位 |

单查询请求示例（规范目标）：

```json
{"kb_id":"default","query":"设备维护周期及例外条件","top_k":8,"filters":{"status":"active"},"include_neighbors":false}
```

实际实现的 `/v1/search` 请求（字段更少，无 kb_id/filters）：

```json
{"question":"设备维护周期及例外条件","chapter":"","top_k":8,"source":"北京站","mode":"rank"}
```

- `source`：站室名（`rank` 模式，决定加权顺序）或来源代码（`filter` 模式）；留空则不限制。
- `mode`：`filter` 按来源过滤，`rank` 按来源加权排序。练习解析用 `rank` 且公共题库传空，Demo 全开放时不传。

响应结构示例（仅展示字段，不代表真实检索结果）：

```json
{"results":[{"evidence_id":"example-id","text":"示例原文","filename":"example.pdf","document_id":"doc-id","version_id":"ver-id","section":"2.1","page_start":3,"page_end":3,"dense_score":0.7,"bm25_score":5.0,"rrf_score":0.03,"rerank_score":0.8}],"warnings":[],"index_revision":"revision-id","latency_ms":120}
```

批量请求使用 kb_id、queries（含 query_id、query）、top_k、filters；返回按 query_id 分组的检索结果。限制批量数量、top_k、上传大小及并发。仅本机访问，禁止任意来源 CORS；如需跨设备访问另行设计鉴权。不得暴露任意文件系统读取接口。

## 8. 管理界面

中文界面：运行状态、知识库创建/管理、批量导入、进度及错误详情、文档列表、版本切换、删除、重建索引、检索测试、原文定位、参数配置、模型状态、备份恢复说明。可查看纯向量、BM25、融合与重排结果及耗时，可导出 JSON/CSV。UI 不直接访问数据库或重复加载模型。无聊天、生成式问答或在线模型设置页面。

## 9. 初始配置

```yaml
embedding_model: Qwen/Qwen3-Embedding-0.6B
embedding_dim: 1024
reranker_model: Qwen/Qwen3-Reranker-0.6B
device: auto
chunk_target_tokens: 512
chunk_max_tokens: 1024
chunk_overlap_tokens: 64
dense_top_k: 30
bm25_top_k: 30
rrf_k: 60
rerank_candidates: 30
final_top_k: 8
```

模型升级可选 4B 或其他经验证的本地模型。Embedding 模型、维度或编码方式变化时新建索引并完整重建；更换 Reranker 通常无需重建向量，但必须重新评测。保留配置、版本及可回滚索引。上述参数均为初始值，不是实测最优值。

## 10. 安全与持久化

运行阶段不向互联网发送查询、原文、向量、日志或遥测。验证离线缓存与网络行为。限制本地服务访问范围；文档中的指令一律视为普通文本，不执行。日志避免默认记录完整查询及原文。API 返回的数据由调用方自行管理，RAG 不负责控制外部应用后续的数据传输。

备份需暂停写入或使用一致性快照，覆盖 SQLite、Qdrant、原件、解析结果及配置清单。实际演练恢复，验证索引与元数据一致性。模型权重可单独缓存备份，记录 revision。

## 11. 验收测试

- 实际导入无敏感信息的 PDF、DOCX、XLSX、扫描件及版本冲突样例，验证原文定位。
- 验证重复导入、失败重试、重启恢复、版本切换、废止过滤、删除、重建、跨库隔离、备份恢复、API 错误处理及批量检索。
- 验证中文检索、精确数字、单位、否定词、标准编号、表格、相邻条款及无匹配查询。
- 建立至少 30 条人工标注相关证据的合成查询，比较纯向量、纯 BM25、融合、融合+重排；记录 Recall@30、Recall@8、MRR、p50/p95 延迟、峰值内存。初始目标合成集 Recall@8 ≥90%，返回原文与保存片段匹配率 100%，废止版本误召回及跨库泄漏为零。若未达标，列出失败样例与原因，不伪造结果或降低标准掩盖问题。
- 首次下载完毕后断网，验证导入、OCR、向量化、检索、重排及 API 调用成功。记录是否发生外部网络请求；验证仅本机监听。
- 合成测试不代表真实资料效果；后续可用人工标注的真实查询调优，不需要引入生成模型进行验收。

## 12. 交付与执行顺序

A：环境检查、隔离环境、依赖与模型下载、离线加载验证。
B：解析、切片、版本控制、索引与混合检索。
C：FastAPI、管理界面及启动/停止脚本。
D：真实运行测试、备份恢复、性能评估、使用说明。

交付源代码、锁定依赖、配置样例、启动/停止/备份/恢复脚本、README、环境报告、测试报告、API 文档及独立调用示例。每阶段实际执行并记录命令、结果及错误。不得仅生成代码后宣称完成部署。缺少权限、网络、硬件时，明确列出未完成项及必要人工操作。

## 13. 官方参考

- https://huggingface.co/Qwen/Qwen3-Embedding-0.6B
- https://huggingface.co/Qwen/Qwen3-Reranker-0.6B
- https://docling-project.github.io/docling/getting_started/installation/
- https://qdrant.tech/documentation/
- https://fastapi.tiangolo.com/

本方案默认 CPU 可运行、GPU 可选、单用户本机部署。目标机器配置和实际资料规模尚未提供，须由 CodeBuddy 实测确认。本文为实施规范，未声称已完成部署。
