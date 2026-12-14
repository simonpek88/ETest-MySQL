# 本地知识库检索 + 盲测存疑质检

> 2026-12-13 建立，12-14 升级为多来源。用于练习解析与知识库 Q&A Demo 的「本地知识库问答」模式；规章学习、AI 出题不接此链路。完整交接见项目根 `Handout.md`。

## 架构（服务在项目外，OneDrive 之外）
- 检索服务部署在 `本地知识库服务目录/`（**不入本项目 git、不在 OneDrive**），FastAPI `127.0.0.1:8765`，启动 `本地知识库服务的启动脚本`（uvicorn app.main:app）。服务目录固定；`docs_root` 指向的 `QuesRefer/` 随机器不同，换机器改 `settings.yaml` 的 `docs_root` + `device`（无 GPU 用 `cpu`）。
- 服务端文件：`app/main.py`（/health、/v1/reindex、/v1/search，启动预热加载模型）、`app/ingest.py`（docx 按条款切片、表格扁平化、manifest、按来源编号）、`app/search.py`（向量+BM25+RRF+来源加权/过滤+可选 rerank）、`app/models.py`（SentenceTransformer + CrossEncoder）、`app/config.py`（`_derive_views` 从 source_catalog 派生三视图）、`config/settings.yaml`、`data/`（chunks.json、vectors.npy、manifest.yaml）、`build_index.py`（CLI，带进度）。
- 模型：`Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B`，safetensors，GPU 用 `device="cuda"` + float16（GTX 1660 Ti 是 Turing 不支持 bf16）；CPU 设 `device: cpu`。**llama.cpp 加载不了 safetensors，别用 llama。** 索引文件机器无关，可 GPU 机建好拷 CPU 机用（模型须一致）。
- 知识库：`settings.yaml` 的 `source_catalog` 是唯一对应表（dir/code/name/type/rank），派生 `docs_dirs`/`sources`/`source_rank`。7 来源：BJ/TJ/WQ/ZKS（考试站室）、DKZX（调控中心，管理机构）、GJBZ 国家标准、GSTX 公司体系；TG/BF 在 `extra_sources` 备用。文件均已去掉"修订版"版本号。项目侧 `QuesRefer/` 整体已移出 Git 追踪（企业文档仅本地保留）；规章上传不再写入 `RegWord/`，改用系统临时目录解析后即删。
- 索引规则：chunk id 按来源独立编号（`BJ-0001`/`TJ-0001`）；去重键 `(source,正文前200字)` 来源内去重、跨来源保留；**版本号与 supersede 已取消**，内容变更就地更新 sha256，更新靠清除该来源后 `--rebuild`；docx 内嵌图片 CRC 损坏时容错解析只取正文。
- 检索调优：jieba 分词 + 数字/单位整体保留；过滤空壳标题切片；BM25 权重 4.0；`use_reranker: false`（CUDA 重排 20 条实测 8.8~9.0 秒，不重排 0.1 秒，效果无标注集验证）；final_top_k=8。文档编码用空 prompt，query 用 prompt_name="query"。
- 维护 CLI（`build_index.py`，分批进度每 160 条）：`--status` 看分布、`--rebuild <目录|缩写>` 清除该来源重建并合并、`--reset` 全清、无参全量。**运行中服务有内存缓存 `_INDEX`，外部 CLI 重建后须重启服务；HTTP `/v1/reindex` 会自动 reload。**

## 项目侧接入（etest.py + app/services）
- `app/services/rag_client.py`：`retrieve_context(question, chapter, top_k=8, source="", mode="filter")` 走 httpx 调 `/v1/search`，MAX_CONTEXT_CHARS=4000，服务不可用/超时返回 ("",[])，调用方降级为无背景解析。`source` 为站室名（rank 模式）或来源代码（filter 模式），`mode` 为 `filter`/`rank`。
- `project_rag.py`：`local_rag_answer()` = 本地检索（rag_client）+ qwen-max 生成带引用答案，`LOCAL_RAG_SYSTEM_PROMPT` 覆盖公司体系/国标/法规；另有软件/项目文档在线 RAG（`rag_answer()`，text-embedding-v4 + qwen-max，语料含 `Demo/project_qa_kb.json` 稳定问答，74 切片）与之并存。两者命名与 prompt 均无 SOP/北京站字样。
- Demo（`app/ui/demo.py`）三模式：稳定问答、Qwen RAG 问答（项目文档）、本地知识库问答（本地检索，全开放不传 source）。会话键 `K.project_local_messages`。**不在 Demo 里轮询服务状态**（用户明确要求：检测慢且状态显示不准）；指标区只显示静态信息（检索方式/生成模型/引用说明），错误提示是静态文案，不做运行时检测。
- `etest.py` 解析区：RAG 开关 `st.toggle("RAG 背景检索", key=K.analysis_rag)`（会话级，首次读 setup 表默认值 `RAG检索背景材料`，之后用户可即时切换对比）。开 RAG → 按当前站室 `source` + `mode="rank"` 检索再解析（公共题库 `commquestions` 传空走默认 `DKZX>GSTX>GJBZ`）；空结果统一提示"未检索到相关条款，请确认服务已启动并建立索引"。**不在切题时轮询 `/health`**（用户明确要求：检测慢且状态显示不准）；服务状态提示只在 toggle 的 help 文本里静态说明，不做运行时检查。解析下方 expander 展示"本次引用的条款"（文件名/条款号）。
- `app/state.py`：`K.analysis_rag`、`K.project_local_messages` 键。切开 widget 时 `value` 与 `key` 不可同时传，初始化只判断 `K.analysis_rag not in st.session_state`（踩过坑，见 mem:conventions）。
- 开关参数 `RAG检索背景材料` 在 `setup_默认` 与 5 个站室表，2026-12-14 起 6 表全部 `param=1`（默认打开，供演示）；设置页 `app/ui/settings.py` 有 toggle。会话内首次进解析区读该值初始化，之后可切换对比，老会话需重新登录才拿到新默认值。

## 盲测存疑质检（核心不变量）
- **开 RAG = 盲测**：`aiAnalysisJson_AI(blind=True)` 用 `AI_ANALYSIS_BLIND_PROMPT`，`build_ai_analysis_content(include_answer=False, include_existing=False)` —— 不给模型题库标准答案和已有解析，让它依据题干+选项+RAG材料独立判断。AI 自评的 answerCheck 被置空，**以代码 `is_answer_consistent(aiAnswer, standardAnswer, qType)` 为准**。
- **关 RAG = 非盲测**：提供标准答案，行为同旧版；不一致不入库、不改题目状态。
- 选择题答案映射：AI 可能返回选项文本（如"1.0 MPa"）而非字母，`_map_answer_to_option_letter()` 映射成字母；题库答案存数字索引（0=A），`_extract_option_letters()` 已兼容数字→字母。
- **盲测不一致**：`save_doubt_analysis()` 写固定文案 `【存疑｜AI 依据 RAG 判断答案为 X，与题库答案 Y 不一致，存疑｜模型｜时间】` 并置 `doubtFlag=1`，**不改 auditStatus**；人工解析（含 `【人工解析】`）不覆盖。
- **存疑题不影响出题**：组卷/练习/自适应 SQL（commFunc.py）只认 `auditStatus='已审核'`，不认 doubtFlag；`doubtFlag` 只出现在审核模块和存疑入库函数。存疑题保持已审核，正常参与抽题，同时进入复核列表。
- **审核闭环**：`app/ui/questions.py` 的 `quesModify()` 用 `(auditStatus='未审核' OR doubtFlag=1)` 筛选，存疑题排前（ORDER BY doubtFlag DESC），状态显示"已审核 · 【存疑待复核】"；"通过"/"保存并审核"都置 `doubtFlag=0`。`_ensure_question_doubt_column()` 幂等给 questions/commquestions 加列+索引。
- `doubtFlag` 只加在 `questions`/`commquestions`（有 auditStatus）；morepractise/favques 无审核字段，存疑只写文案不置标记。

## 已知限制
- 参数记忆题（设计压力/阀号/距离）关 RAG 时 AI 只能复述答案或无依据判断（如"数值偏低"）——本质限制，prompt 已要求老实说"设备参数题给答案、不要编推理"，无需再调。
- 通义千问关 RAG 仍会偷懒复述"根据题库标准答案"，DeepSeek 较守规矩——模型执行力差异，非 prompt 问题。
- 图片未进索引：P&ID 工艺流程图（设备编号5101/XV9104等）、站区平面图、接地电阻接线图的信息在文字切片里找不到；若涉及设备编号的题解析变差，再考虑 OCR 或人工转写。
