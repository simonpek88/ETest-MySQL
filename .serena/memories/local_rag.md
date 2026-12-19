# 本地知识库检索 + 盲测存疑质检

> 2026-12-13 建立，12-14 升级为多来源，12-16 程序迁入项目，12-19 企业知识库改为三模式并接入本地大模型。用于练习解析与企业知识库问答；规章学习、AI 出题不接此链路。完整交接见项目根 `Handout.md`。

## 架构（程序随项目走 Git，配置/模型/索引留本机）—— 2026-12-16 迁移后
- **程序在项目内**：`local_rag/`（顶层包），`git pull` 同步；`local_rag/app/` 六个文件（config/ingest/main/models/search/__init__）、`local_rag/tools/`（build_index.py、evaluate.py、audit_chunks.py）。import 一律 `local_rag.app.*`（项目根已有 `app/` 包，直接用 `app.*` 会撞名）。
- **配置/模型/索引留本机** `D:\Local_RAG\`（**不入 Git、不进 OneDrive**）：`config/settings.yaml` 等 yaml、词表（userdict/stopwords/protected_terms/synonyms）、`models/`、`data/`（chunks.json、vectors.npy、manifest.yaml、index_meta.json）。两台电脑各自维护，不随项目同步。
- **找配置**：`local_rag/app/config.py` 优先读环境变量 `LOCAL_RAG_CONFIG` 指向的 yaml，未设则回退 `D:\Local_RAG\config\settings.yaml`；词表目录 `CONFIG_DIR` 跟随 yaml 所在目录；`docs_root` 支持相对路径，按项目根（`config.py` 的 `parents[2]`）解析——台式机 `settings.yaml` 已改为 `docs_root: "QuesRefer"`。笔记本不重建索引，`docs_root` 用不到，保持原样即可。
- **启动**：`D:\Local_RAG\start_local_rag.bat`（本机文件，手工复制，两台各自维护），内容为 `cd /d "%~dp0project"` + `python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`。`project` 是每台电脑建一次的 junction（`mklink /J "D:\Local_RAG\project" "<项目根>"`），这样 bat 三行纯 ASCII、两台通用。冷启动加载模型约 30 秒，期间 `/health` 连不上是正常的。**不要改回写死中文路径 + chcp（实测 cd 会失败）**。
- **两台电脑分工**：台式机改代码+重建索引 → 手工复制 `data/` + `models/` 到笔记本；笔记本 `git pull` 拿程序，用 `settings.yaml` 手工改成与台式机相同的模型和维度（笔记本不重建、只服务演示，`settings_XPU.yaml` 是残留文件不用）。**索引不跨不同维度/模型混用**：台式机 embedding 是 `ritrieve_zh_v1`（1792 维），向量 `index_meta.json` 记录模型与 sha256，服务启动三重校验不一致直接拒绝加载。
- FastAPI `127.0.0.1:8765`：`/health`、`/v1/search`、`/v1/reindex`；服务端文件职责：`main.py`（启动预热加载模型）、`ingest.py`（docx 按条款切片、表格扁平化、manifest、按来源编号）、`search.py`（向量+BM25+RRF+来源加权/过滤+可选 rerank）、`models.py`（SentenceTransformer + CrossEncoder）、`config.py`（`_derive_views` 从 source_catalog 派生三视图）。
- 模型：台式机 `ritrieve_zh_v1`（1792 维）+ `Qwen3-Reranker-0.6B`，safetensors，GPU `device="cuda"` + float16（GTX 1660 Ti 是 Turing 不支持 bf16）。**llama.cpp 加载不了 safetensors，别用 llama。** 当前 `settings.yaml`：BM25 权重 4.0、rerank qwen3 开启、`rerank_candidates: 30`、`final_top_k: 8`。文档编码用空 prompt，query 用 prompt_name="query"。
- 知识库：`settings.yaml` 的 `source_catalog` 是唯一对应表（dir/code/name/type/rank），派生 `docs_dirs`/`sources`/`source_rank`。7 来源：BJ/TJ/WQ/ZKS（考试站室）、DKZX（调控中心，管理机构）、GJBZ 国家标准、GSTX 公司体系；TG/BF 在 `extra_sources` 备用。文件均已去掉"修订版"版本号。项目侧 `QuesRefer/` 整体已移出 Git 追踪（企业文档仅本地保留）；规章上传不再写入 `RegWord/`，改用系统临时目录解析后即删。
- 索引规则：chunk id 按来源独立编号（`BJ-0001`/`TJ-0001`）；去重键 `(source,正文前200字)` 来源内去重、跨来源保留；**版本号与 supersede 已取消**，内容变更就地更新 sha256，更新靠清除该来源后 `--rebuild`；docx 内嵌图片 CRC 损坏时容错解析只取正文。
- **空壳标题块修复（2026-12-16）**：`ingest.py` 的 `_is_bare_heading_chunk()` 在 `flush()` 成块时过滤"只有附件/附录标题、无正文"的块（含两行拆分的 `附件 6\n方案名`、手动换行拼多条标题），标题仍经 `heading_path` 进入正文块 `index_text`，出处不丢。窄规则：无句读/表格符号、首行是附件/附录标题、其余为无自身编号短行；带句读或编号的正文一律保留。检索侧 `filter_title_only: true` 只覆盖单行标题，两行形态靠切片侧补。诊断命令：`python -m local_rag.tools.audit_chunks --source BJ --tag xxx`（报告写本机 `data.root` 同级 `reports/`，不进 Git）。
- 检索调优：jieba 分词 + 数字/单位整体保留；BM25 权重 4.0；final_top_k=8。jieba 默认词典在 `import jieba` 时加载（在模型预热之前），用户词表 + BM25 索引在首次检索（`get_index()`）时懒加载，与模型加载互不依赖。
- 维护 CLI：`python -m local_rag.tools.build_index`：`--status` 看分布、`--rebuild <目录|缩写>` 清除该来源重建并合并、`--reset` 全清、无参全量（分批进度每 160 条）。**运行中服务有内存缓存 `_INDEX`，外部 CLI 重建后须重启服务；HTTP `/v1/reindex` 会自动 reload。**

## 评测（2026-12-16）
- `Test/rag_evals/`：`judge.py`（规则判题：证据匹配）、`eval_questions.py`（评测入口，`python eval_questions.py <tag> <jsonl>`）、`make_bj_sample.py`（从 questions 随机抽样生成评测集）、`data/`（样例 jsonl）。词表从 `LOCAL_RAG_CONFIG` 所在目录读取，结果写脚本目录 `results/`。
- 北京站 30 题随机抽样评测：Hit 25/30 = 83.3%，MRR 0.651（判断 7/7、填空 2/2、单选 10/13、多选 6/8）；未命中 1498/1310/1476/1239/1199。根因是空壳附件标题块（BM25 同分 + reranker 虚高）挤占 Top8，正文块在索引里但被挤出——已按上一行修复切片侧，待重建索引后复测。
- 规则判题（`judge.py`）：单选/多选依赖正确选项文本在召回切片出现，判断题干关键词覆盖/解析结论 bigram，填空答案文本包含；评测优先看人工依据是否进 Top8，再看 judge() 是否通过。

## 项目侧接入（etest.py + app/services）
- `app/services/rag_client.py`：`retrieve_context(question, chapter, top_k=8, source="", mode="filter")` 走 httpx 调 `/v1/search`，MAX_CONTEXT_CHARS=4000，服务不可用/超时返回 ("",[])，调用方降级为无背景解析。`source` 为站室名（rank 模式）或来源代码（filter 模式），`mode` 为 `filter`/`rank`。
- `project_rag.py`：`local_rag_answer()` = 本地检索（rag_client）+ qwen-max 生成带引用答案；`local_model_rag_answer()` = 本地检索 + 本机 llama-server（8766）生成，`max_tokens=1024`，会话独立；`rag_answer()` 是旧项目文档在线 RAG 代码，UI 已删但函数保留。命名与 prompt 均无 SOP/北京站字样。
- 企业知识库（`app/ui/demo.py`，路由名「企业知识库」）三模式：项目问答（读 `Demo/project_qa_kb.json`）、知识库+Qwen（8765 检索 + qwen-max）、知识库+本地大模型（8765 检索 + 8766 生成）。旧「Qwen RAG 问答」已从 UI 删除，`rag_answer()` 代码保留但无入口。会话键：`K.project_qa_messages`、`K.project_local_messages`、`K.project_local_llm_messages`。本地大模型的可用性复用登录时探活结果 `K.local_llm_available`，**不在 Demo 里轮询服务状态**；指标区显示静态信息，错误提示是静态文案。详见 `mem:local_llm`。
- `etest.py` 解析区：RAG 开关 `st.toggle("RAG 背景检索", key=K.analysis_rag)`（会话级，首次读 setup 表默认值 `RAG检索背景材料`，之后用户可即时切换对比）。开 RAG → 按当前站室 `source` + `mode="rank"` 检索再解析（公共题库 `commquestions` 传空走默认 `DKZX>GSTX>GJBZ`）；空结果统一提示"未检索到相关条款，请确认服务已启动并建立索引"。**不在切题时轮询 `/health`**（用户明确要求：检测慢且状态显示不准）；服务状态提示只在 toggle 的 help 文本里静态说明，不做运行时检查。解析下方 expander 展示"本次引用的条款"（文件名/条款号）。
- `app/state.py`：`K.analysis_rag`、`K.project_local_messages`、`K.project_local_llm_messages`、`K.local_llm_available` 键。切开 widget 时 `value` 与 `key` 不可同时传，初始化只判断 `K.analysis_rag not in st.session_state`（踩过坑，见 mem:conventions）。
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
