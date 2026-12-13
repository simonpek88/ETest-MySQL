# 练习解析本地 RAG + 盲测存疑质检

> 2026-12-13 建立。仅用于「练习时的 A.I. 答案解析」；规章学习、Demo 的 Q&A、AI 出题均不接此链路。

## 架构（服务在项目外，OneDrive 之外）
- 检索服务部署在 `D:\Local_RAG\`（**不入本项目 git、不在 OneDrive**），FastAPI `127.0.0.1:8765`，启动 `D:\Local_RAG\start.bat`（uvicorn app.main:app）。
- 服务端文件：`app/main.py`（/health、/v1/reindex、/v1/search，启动预热加载模型）、`app/ingest.py`（docx 按条款切片、表格扁平化、manifest 版本管理）、`app/search.py`（向量+BM25+RRF+可选 rerank）、`app/models.py`（SentenceTransformer + CrossEncoder）、`config/settings.yaml`、`data/`（chunks.json、vectors.npy、manifest.yaml）。
- 模型：`Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B`，safetensors 格式，GPU 用 `device="cuda"` + float16（GTX 1660 Ti 是 Turing 不支持 bf16）。**llama.cpp 加载不了 safetensors，别用 llama。**
- 知识库：只索引 `QuesRefer/北京站SOP/` 下 11 个"修订版3.8"docx（5222 段落/255 表格/42 图片；图片不处理，表格扁平化进索引）。query 用题干+章节、**不带标准答案**；文档编码用空 prompt，query 用 prompt_name="query"。
- 检索调优：jieba 分词 + 数字/单位整体保留；过滤空壳标题切片（3528→2187）；BM25 权重 4.0；`use_reranker: false`（GTX 1660 Ti 上 rerank 6 候选要 9 秒，关闭后约 4.4 秒）；final_top_k=8。文档版本靠文件名"修订版X.Y"+manifest.yaml，内容变而版本不变会报错拒绝重建；换版后调 `POST /v1/reindex`。

## 项目侧接入（etest.py + app/services）
- `app/services/rag_client.py`（67 行）：`retrieve_context(question, chapter, top_k=8)` 走 httpx 调 `/v1/search`，MAX_CONTEXT_CHARS=4000，服务不可用/超时返回 ("",[])，调用方降级为无背景解析。
- `etest.py` 解析区：RAG 开关 `st.toggle("RAG 背景检索", key=K.analysis_rag)`（会话级，首次读 setup 表默认值 `RAG检索背景材料`，之后用户可即时切换对比）。开 RAG → 先检索再解析；解析下方 expander 展示"本次引用的 SOP 条款"（文件名/版本/条款号）。
- `app/state.py`：`K.analysis_rag` 键。切开 widget 时 `value` 与 `key` 不可同时传，初始化只判断 `K.analysis_rag not in st.session_state`（踩过坑，见 mem:conventions）。
- 开关参数 `RAG检索背景材料` 已在 `setup_默认` 与 5 个站室表插入（param=0 默认关闭），设置页 `app/ui/settings.py` 有 toggle。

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
