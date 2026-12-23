# 本地知识库检索 + 盲测存疑质检

> 2026-12-13 建立，12-14 升级为多来源，12-16 程序迁入项目，12-19 企业知识库改为三模式并接入本地大模型。用于练习解析与企业知识库问答；规章学习、AI 出题不接此链路。完整交接见项目根 `Handoff.md`。

## 架构（程序随项目走 Git，配置/模型/索引留本机）—— 2026-12-16 迁移后
- **程序在项目内**：`local_rag/`（顶层包），`git pull` 同步；`local_rag/app/` 六个文件（config/ingest/main/models/search/__init__）、`local_rag/tools/`（build_index.py、evaluate.py、audit_chunks.py）。import 一律 `local_rag.app.*`（项目根已有 `app/` 包，直接用 `app.*` 会撞名）。
- **配置/模型/索引留本机** `D:\Local_RAG\`（两台电脑目录一致；**不入 Git、不进 OneDrive**）：`config/settings.yaml` 等 yaml、词表（userdict/stopwords/protected_terms/synonyms）、`models/`、`data/`（chunks.json、vectors.npy、manifest.yaml、index_meta.json）。两台电脑各自维护，不随项目同步。
- **找配置**：`local_rag/app/config.py` 优先读环境变量 `LOCAL_RAG_CONFIG` 指向的 yaml，未设则回退 `D:\Local_RAG\config\settings.yaml`；词表目录 `CONFIG_DIR` 跟随 yaml 所在目录；`docs_root` 支持相对路径，按项目根（`config.py` 的 `parents[2]`）解析——台式机 `settings.yaml` 已改为 `docs_root: "QuesRefer"`。笔记本不重建索引，`docs_root` 用不到，保持原样即可。
- **启动**：`D:\Local_RAG\start_local_rag.bat`（本机文件，手工复制，两台各自维护），内容为 `cd /d "%~dp0project"` + `python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`。`project` 是每台电脑建一次的 junction（`mklink /J "D:\Local_RAG\project" "<项目根>"`），这样 bat 三行纯 ASCII、两台通用。冷启动加载模型约 30 秒，期间 `/health` 连不上是正常的。**不要改回写死中文路径 + chcp（实测 cd 会失败）**。
- **两台电脑分工**：台式机改代码+重建索引 → 手工复制 `data/` + `models/` 到笔记本；笔记本 `git pull` 拿程序，用 `settings.yaml` 手工改成与台式机相同的模型和维度（笔记本不重建、只服务演示，`settings_XPU.yaml` 是残留文件不用）。**索引不跨不同维度/模型混用**：台式机 embedding 是 `ritrieve_zh_v1`（1792 维），向量 `index_meta.json` 记录模型与 sha256，服务启动三重校验不一致直接拒绝加载。
- FastAPI `127.0.0.1:8765`：`/health`、`/v1/search`、`/v1/reindex`；服务端文件职责：`main.py`（启动预热加载模型）、`ingest.py`（docx 按条款切片、表格扁平化、manifest、按来源编号）、`search.py`（向量+BM25+RRF+来源加权/过滤+可选 rerank）、`models.py`（SentenceTransformer + CrossEncoder）、`config.py`（`_derive_views` 从 source_catalog 派生三视图）。`SearchRequest`（2026-12-22 DAST 后）：`question` 用 `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]` 把空串/纯空格拦在 Pydantic 层返回 422；`mode` 用 `Literal["", "filter", "rank"]`，不再靠函数内手动 400，避免与 OpenAPI 文档不一致。DAST 用 Schemathesis（OpenAPI fuzzing），排除 `/v1/reindex`、`/v1/reload`，报告存项目 `.schemathesis/reports/`。
- 模型：台式机 `ritrieve_zh_v1`（1792 维）+ `Qwen3-Reranker-0.6B`，safetensors，GPU `device="cuda"` + float16（GTX 1660 Ti 是 Turing 不支持 bf16）。**llama.cpp 加载不了 safetensors，别用 llama。** 当前 `settings.yaml`：BM25 权重 4.0、rerank qwen3 开启、`rerank_candidates: 30`、`final_top_k: 8`。文档编码用空 prompt，query 用 prompt_name="query"。
- 知识库：`settings.yaml` 的 `source_catalog` 是唯一对应表（dir/code/name/type/rank），派生 `docs_dirs`/`sources`/`source_rank`。7 来源：BJ/TJ/WQ/ZKS（考试站室）、DKZX（调控中心，管理机构）、GJBZ 国家标准、GSTX 公司体系；TG/BF 在 `extra_sources` 备用。文件均已去掉"修订版"版本号。项目侧 `QuesRefer/` 整体已移出 Git 追踪（企业文档仅本地保留）；规章上传不再写入 `RegWord/`，改用系统临时目录解析后即删。
- 索引规则：chunk id 按来源独立编号（`BJ-0001`/`TJ-0001`）；去重键 `(source,正文前200字)` 来源内去重、跨来源保留；**版本号与 supersede 已取消**，内容变更就地更新 sha256，更新靠清除该来源后 `--rebuild`；docx 内嵌图片 CRC 损坏时容错解析只取正文。
- **切片表注随行 + 短标题不单独成片（2026-12-23 已改代码，索引由用户手工重建）**：`ingest.py` 新增 `_split_table_footnotes()`（把整行合并表注如「项目：注 1：现场噪声超过 85dB 时应配」从数据行剥离，父块保留，`_table_notes_for_row()` 只把行内引用的 `注N` 附到该行 text/index_text，如耳塞行自动带「注1：现场噪声超过 85dB 时应配」）、`_is_subheading_only_line()`（如「2） 2号罐高液位报警作业流程」这类无句读编号小标题行不再单独成片，存入 `pending_headings` 随下一段正文或紧邻表格出现在 text/index_text，遇新条款/分节标题清空）。`_parse_table(..., subheadings=)` 接收挂起小标题。只读试解析 `北京站操作规程.docx`：`2.4.10.4.2` 切片 63→50 条、纯标题行不再占槽；出处错配仍 0；index_text 超 500 token 0。**72 题（旋流过滤器 85dB）修不出来**：`2.4.8.4.1` 的 PPE 表只有「注1：雨天应配」，源文档该表本就缺耳塞行与 85dB 注释。
- **内嵌应急预案 plan_label 串标修复（2026-12-23）**：`北京站操作规程.docx` 每个操作规程章节末尾都附了完整应急预案正文（突发停电/油品泄漏/自控通讯故障，反复 13 次），`parse_docx_with_parents` 的 `is_plan_heading` 每遇一次就 `plan_counter+=1` 且不清 `plan_label`，导致后续操作规程切片全被错挂"预案N-自控系统通讯故障"前缀（修复前 1394/1805=77.2% 错配，AI 解析出处张冠李戴）。修复三处：① `matched` 分支遇到 `2.4.x 操作规程` 一级章节时重置 `plan_label=""`；② `is_plan_heading` 按方案名复用预案编号（`plan_labels` 字典），同一方案不再拆成预案3/5/6/8/10/13；③ `is_program_heading` 分支重置。单文件验证错配 1394→0，3 份方案收敛为预案1/2/3。**不用剥离源文档**（SOP 更新一次就要剥离一次，不可持续），改切分器一劳永逸；重建索引用 `python local_rag/tools/build_index.py --rebuild 北京站SOP` + `--reload`。
- **检索侧 text 去重（待办，2026-12-23 已验证未实现）**：BJ 切片精确 text 重复 257 组/733 个（配备表、通用职责、内嵌预案副本，抽检确认语义等价、无"正文同但岗位不同"的危险重复），稀释 Top8。模拟 61 道未审核题：按 text 去重后 Hit@2 3→10、MRR 0.187→0.220、改善 14 题变差 0。拟在 `search.py` RRF 后按 text.strip() 精确去重、保留排名最高条+出处别名，不动索引。另 `Test/rag_evals/data/test_北京站_未命中.jsonl` 是全量 64 道未命中回归题集（多选 37/单选 21/判断 3/填空 3；归因：23 答案在 Top8 但 judge 未认、22 答案词不在 Top8、17 证据分散、2 否定式）。全量 776 题基线（重建后索引、练习权重、Top8）：Hit@8 91.8%、MRR@8 0.7634、Hit@1 519。并发上限：`--workers 4` 稳定 0 失败，`8` 会打挂 8765（14/40 超时）。
- **空壳标题块修复（2026-12-16）**：`ingest.py` 的 `_is_bare_heading_chunk()` 在 `flush()` 成块时过滤"只有附件/附录标题、无正文"的块（含两行拆分的 `附件 6\n方案名`、手动换行拼多条标题），标题仍经 `heading_path` 进入正文块 `index_text`，出处不丢。窄规则：无句读/表格符号、首行是附件/附录标题、其余为无自身编号短行；带句读或编号的正文一律保留。检索侧 `filter_title_only: true` 只覆盖单行标题，两行形态靠切片侧补。诊断命令：`python -m local_rag.tools.audit_chunks --source BJ --tag xxx`（报告写本机 `data.root` 同级 `reports/`，不进 Git）。
- 检索调优：jieba 分词 + 数字/单位整体保留；BM25 权重 4.0；final_top_k=8。jieba 默认词典在 `import jieba` 时加载（在模型预热之前），用户词表 + BM25 索引在首次检索（`get_index()`）时懒加载，与模型加载互不依赖。
- 维护 CLI：`python -m local_rag.tools.build_index`：`--status` 看分布、`--rebuild <目录|缩写>` 清除该来源重建并合并、`--docs <目录|缩写>` 导出题库人工解析补充 md、`--reset` 全清、无参全量（分批进度每 160 条）。**运行中服务有内存缓存 `_INDEX`，外部 CLI 重建后须重启服务；HTTP `/v1/reindex` 会自动 reload；但 `--reload` 会访问 `/v1/reload`。**
- **重建/重载索引一律由用户自己执行（2026-12-23 用户明确要求）**：助手只改代码、改题库数据、`--docs` 导出补充材料，不要擅自运行 `--rebuild`/`--reload`/全量重建，改完只告知用户命令。本机 CodeBuddy 记忆同记。
- `local_rag/tools/set_aikey.py`（2026-12-23 新增）：明文输入 keyname 与 API Key，经 `app.services.crypto.encrypt_config`（Fernet + `.fernet.key`）加密写入 `aikeys` 表；同 keyname 则 UPDATE、不存在则 INSERT，写后回读解密校验、不打印明文；`--list` 只列 keyname。用法 `python local_rag/tools/set_aikey.py [--keyname X --key Y]`。存量 key：`tencent_tokenhub`、`deepseek`、`tyqw`、`ima_apikey`、`ima_client_id`、`lke_appkey`、`tencent_secret_id`、`tencent_secretkey` 等。**存值不要带首尾引号**（ima 两个 key 曾因带单引号导致 401，已清理重存）。
- **ima 知识库接口实测（2026-12-23）**：`https://ima.qq.com/openapi/wiki/v1/*`（Skill/Claw 凭证：`ima-openapi-clientid` + `ima-openapi-apikey`，aikeys 里 keyname `ima_apikey`/`ima_client_id`）。`search_knowledge_base`/`get_knowledge_list`/`search_knowledge` 可用，但 `search_knowledge` 只按文件标题/元数据匹配、不返回正文（`highlight_content` 为空），`get_media_info` 只返回原始 docx 签名下载链接（与本地 `QuesRefer/北京站SOP/北京站操作规程.docx` 逐字节一致）。**不能替代本地 8765 条款级检索，未接入业务链路。**
- **腾讯云 ADP 对话端 API 实测（2026-12-23）**：`POST https://wss.lke.cloud.tencent.com/adp/v2/chat`（注意不是 `wss.lke.tencentcloud.com`，后者报 4505004 App key invalid），Body 需 `AppKey`(=aikeys `lke_appkey`)、`VisitorId`、`RequestId`、`ConversationId`、`Contents:[{Type:text,Text}]`、`Stream:"disable"`；返回 SSE 文本，`data: {...}` 行 JSON，取 `Type=response.completed` 的 `Response.Messages[].Contents[].Text`（总结）与 `Response.Procedures[]`（`Name=knowledge` 时 `Knowledge.Outputs[].Content` 为「文档名+文档片段」引用）。`tencent_secret_id`/`tencent_secretkey` 是配置端用、对话端不用。**坑**：① 应用生成模型当前误选 `youtu-rewrite 16K`（Prompt 改写模型），总结质量差；应换生成模型（`youtu-mrc-pro`/`youtu-mrc-standard`/`hunyuan-*`/`DeepSeek-*`/`Tencent HY 2.0 *`），但用户账号是企业认证且模型广场在 TokenHub 控制台（ADP 里在 资源中心→模型→自定义接入→腾讯云 TokenPlan），当时没调通、暂搁置。② 提问带选项/标准答案会走 `large_language_model` 直接回复不检索知识库（编造），只发题干（最佳：章节+题干）才走 `knowledge`；是否走知识库不稳定，批量前要校验 Procedures。③ 已为未审核题批量生成解析的 ADP 路线**暂停**。

## 评测（2026-12-16）
- `Test/rag_evals/`：`judge.py`（规则判题：证据匹配）、`eval_questions.py`（评测入口，`python eval_questions.py <tag> <jsonl>`）、`make_bj_sample.py`（从 questions 随机抽样生成评测集）、`data/`（样例 jsonl）。词表从 `LOCAL_RAG_CONFIG` 所在目录读取，结果写脚本目录 `results/`。
- 北京站 30 题随机抽样评测：Hit 25/30 = 83.3%，MRR 0.651（判断 7/7、填空 2/2、单选 10/13、多选 6/8）；未命中 1498/1310/1476/1239/1199。根因是空壳附件标题块（BM25 同分 + reranker 虚高）挤占 Top8，正文块在索引里但被挤出——已按上一行修复切片侧，待重建索引后复测。
- 规则判题（`judge.py`）：单选/多选依赖正确选项文本在召回切片出现，判断题干关键词覆盖/解析结论 bigram，填空答案文本包含；评测优先看人工依据是否进 Top8，再看 judge() 是否通过。

## 项目侧接入（etest.py + app/services）
- `app/services/rag_client.py`：`retrieve_context(question, chapter, top_k=8, source="", mode="filter")` 走 httpx 调 `/v1/search`，MAX_CONTEXT_CHARS=4000，服务不可用/超时返回 ("",[])，调用方降级为无背景解析。`source` 为站室名（rank 模式）或来源代码（filter 模式），`mode` 为 `filter`/`rank`。
- `project_rag.py`：`local_rag_answer()` = 本地检索（rag_client）+ qwen-max 生成带引用答案；`local_model_rag_answer()` = 本地检索 + 本机 llama-server（8766）生成，`max_tokens=1024`，会话独立；`rag_answer()` 是旧项目文档在线 RAG 代码，UI 已删但函数保留。命名与 prompt 均无 SOP/北京站字样。
- 企业知识库（`app/ui/knowledge_qa.py`，路由名「企业知识库」）三模式：项目问答（读 `Project_Overview/project_qa_kb.json`）、知识库+Qwen（8765 检索 + qwen-max）、知识库+本地大模型（8765 检索 + 8766 生成）。旧「Qwen RAG 问答」已从 UI 删除，`rag_answer()` 代码保留但无入口。会话键：`K.project_qa_messages`、`K.project_local_messages`、`K.project_local_llm_messages`。本地大模型的可用性复用登录时探活结果 `K.local_llm_available`，**不在知识库页面里轮询服务状态**；指标区显示静态信息，错误提示是静态文案。详见 `mem:local_llm`。
- `etest.py` 解析区：RAG 开关 `st.toggle("RAG 背景检索", key=K.analysis_rag)`（会话级，首次读 setup 表默认值 `RAG检索背景材料`，之后用户可即时切换对比）。开 RAG → 按当前站室 `source` + `mode="rank"` 检索再解析（公共题库 `commquestions` 传空走默认 `DKZX>GSTX>GJBZ`）；空结果统一提示"未检索到相关条款，请确认服务已启动并建立索引"。**不在切题时轮询 `/health`**（用户明确要求：检测慢且状态显示不准）；服务状态提示只在 toggle 的 help 文本里静态说明，不做运行时检查。解析下方 expander 展示"本次引用的条款"（文件名/条款号）。
- `app/state.py`：`K.analysis_rag`、`K.project_local_messages`、`K.project_local_llm_messages`、`K.local_llm_available` 键。切开 widget 时 `value` 与 `key` 不可同时传，初始化只判断 `K.analysis_rag not in st.session_state`（踩过坑，见 mem:conventions）。
- 开关参数 `RAG检索背景材料` 在 `setup_默认` 与 5 个站室表，2026-12-14 起 6 表全部 `param=1`（默认打开，供演示）；设置页 `app/ui/settings.py` 有 toggle。会话内首次进解析区读该值初始化，之后可切换对比，老会话需重新登录才拿到新默认值。

## 盲测存疑质检（核心不变量）
- **开 RAG = 盲测**：`aiAnalysisJson_AI(blind=True)` 用 `AI_ANALYSIS_BLIND_PROMPT`，`build_ai_analysis_content(include_answer=False, include_existing=False)` —— 不给模型题库标准答案和已有解析，让它依据题干+选项+RAG材料独立判断。AI 自评的 answerCheck 被置空，**以代码 `is_answer_consistent(aiAnswer, standardAnswer, qType)` 为准**。
- **关 RAG = 非盲测**：提供标准答案，行为同旧版；不一致不入库、不改题目状态。
- 选择题答案映射：AI 可能返回选项文本（如"1.0 MPa"）而非字母，`_map_answer_to_option_letter()` 映射成字母；题库答案存数字索引（0=A），`_extract_option_letters()` 已兼容数字→字母。
- **盲测不一致**：`save_doubt_analysis()` 写固定文案 `【存疑｜AI 依据 RAG 判断答案为 X，与题库答案 Y 不一致，存疑｜模型｜时间】` 并置 `doubtFlag=1`，**不改 auditStatus**；人工解析（含 `【人工解析】`）不覆盖。
- **存疑题不影响出题**：组卷/练习/自适应 SQL（commFunc.py）只认 `auditStatus='已审核'`，不认 doubtFlag；`doubtFlag` 只出现在审核模块和存疑入库函数。存疑题保持已审核，正常参与抽题，同时进入复核列表。
- **审核闭环**：`app/ui/questions.py` 的 `quesModify()` 用 `(auditStatus='未审核' OR doubtFlag=1)` 筛选；**站室题库显示排序 2026-12-23 改为 `ORDER BY chapterName, doubtFlag DESC, ID`**（按章节+存疑优先+ID，方便按章节查资料；公共题库无章节字段仍 `doubtFlag DESC, ID`）；审核界面控件与章节筛选未变。状态显示"已审核 · 【存疑待复核】"；"通过"/"保存并审核"都置 `doubtFlag=0`。`_ensure_question_doubt_column()` 幂等给 questions/commquestions 加列+索引。
- `doubtFlag` 只加在 `questions`/`commquestions`（有 auditStatus）；morepractise/favques 无审核字段，存疑只写文案不置标记。

## 已知限制
- 参数记忆题（设计压力/阀号/距离）关 RAG 时 AI 只能复述答案或无依据判断（如"数值偏低"）——本质限制，prompt 已要求老实说"设备参数题给答案、不要编推理"，无需再调。
- 通义千问关 RAG 仍会偷懒复述"根据题库标准答案"，DeepSeek 较守规矩——模型执行力差异，非 prompt 问题。
- 图片未进索引：P&ID 工艺流程图（设备编号5101/XV9104等）、站区平面图、接地电阻接线图的信息在文字切片里找不到；若涉及设备编号的题解析变差，再考虑 OCR 或人工转写。

## A.I. 解析质量治理与知识缺口闭环（2026-12-20/21）

> 详细过程见项目根 `Handoff.md` 第四、五节；本节只记不变量。

### 三步解析校验（全在 `app/services/ai_judge.py`）
- 在线/本地模型共用同一套校验：① `verify_basis_quotes(analysis_text, references)` 依据子串重叠率≥0.25（无标注/无材料不判失败）；② `verify_numbers(analysis_text, references, question, options)` 数字+单位参数是否在材料/题干/选项允许集合内（归一 `0.1MPa`=`0.10MPa`，纯数字条款号/引用号/序号不参与）；③ `verify_option_analysis(raw, qType, options, references)` 逐项结构完整性。
- 校验失败不静默：写 `_basisCheck`/`_numberCheck`/`_structCheck` 并置 `hasEvidence=False`，`etest.py` 存疑入库 + 人工队列，仍展示但带橙色标记。
- **逐项结构只在线模型有**：`OPTION_ANALYSIS_SCHEMA_NOTE` 仅追加在线 prompt；本地 4B 保持短提示词（实测复杂 JSON 会失败，会破坏已验证的 5/5 演示）。新字段（optionAnalysis/basis/flaw/missing_basis/errorSpan/correctForm）只展示不入库，`qAnalysis` 格式不变；`render_option_analysis_markdown()` 无新字段返回空串 → 前端回退旧 Markdown。
- `flaw` 五类枚举：数值偏差/顺序颠倒/概念混淆/条件缺失/张冠李戴——这是**解析侧对已有选项分类**，不是出题侧打标签（用户明确不做后者）。
- 2026-12-21 修正（50 题诊断）：模型常编造 basis_idx，越界/非数字从硬失败移到 `warnings`（不影响 `ok`），判断题跳过 optionAnalysis 完整性检查；硬失败保留 basis 非原文、缺 key、verdict/flaw 非法、选择题选项不全。渲染时越界项追加 `:orange[依据标注异常]`。
- 不改模型/量化/GPU：2026-12-20 实测 4B Q4 是演示最优（同批 5 题 5/5、24.5 秒/题），换 9B/R1-Distill/升量化无收益；瓶颈在检索和编造校验，不在模型。

### 知识缺口闭环（`knowledge_gaps` 表 + `app/services/knowledge_gap.py` + `app/ui/knowledge_gaps.py`）
- 补知识库和改题库解析彻底解耦：答案对 + `missing_basis=true` 只登记缺口，**不改人工解析、不进复核队列**；`needDoubt` 本就不含 missing_basis。
- 两类来源隔离去重：`practice_ai`（练习解析自动登记，带题干/chapter）vs `manual`（知识库问答**只手工添加**，题干/内容可空，避免学员随意提问淹没）。去重键 `(source, station, chapter, point前30字)`；`upsert_gap` 另做题干 bigram Jaccard≥0.6 相似合并（同 source/station/chapter），命中追加 qid 不新建。
- 页面只显示待补充，保存后 `st.rerun()` 自动前进到下一条，无撤回按钮；状态用 `kg_view_state={station,index}` 集中管理。手工新增表单在顶部 expander。
- 导出：`build_index --docs` 生成 `{dir}_知识点补充.md`，**覆盖写、不带题干**，空章节归 `## 未分类` 排末尾；导出后不清空表。
- 查重：导出前 `checkGapDuplicate` 判定已被 SOP 条款完整覆盖的，直接 `delete_gap` 删记录及关联（2026-12-21 由"标记重复待删"改为直接删）。

### 企业知识库问答留痕与依据治理（2026-12-21）
- 页面从 `demo.py` 拆到 `app/ui/knowledge_qa.py`；`app/services/qa_log.py` 建 `qa_log` 表记录提问/检索串/依据/弃答/追问次数，同问题反复提问或弃答 → 管理员在「知识点补充」页看到候选。
- 问答先分析问题再检索：参数类问题同时查额定值/瞬时流量/处理能力等口径，相关参数单列并注明"不等同于所问参数"；原文条款作依据、知识点总结只作讲解参考；多站同名条款并列不取其一。
- 站室权重按问题文字：写明站名按该站，"本站/站内"按当前站，未写站别各来源等权（`retrieve_open`）。
- 补充知识点生效的两个坑：① `retrieve_open` 传 `max_supplement=None`——讲解层配额会把高分补充材料挤掉；② `search.py` 讲解层保底必须在取 `top_k` **之前**做，否则高分补充材料被挤出 Top8 后再保底来不及；③ `project_rag._paramPriority` 把"知识点补充"文件排参数题最前。
- `judge_rag_hit` 不再排除 supplement：人工解析/补充知识点算依据（之前被过滤导致"白写"）。
- 练习解析只按本站 + 通用体系（DKZX/GSTX/GJBZ），其他站室权重 0.4→0（`rag_config.权重_其他站室` 已改 0）；不再引用别站参数。
- 显示层中文号：`displaySource()`/`displayifyText()` 把 `BJ`/`TJ-1235` 显示为北京站/天津站-1235，底层 evidence_id 与检索 ID 一律不动，反查必须用原始 ID。
