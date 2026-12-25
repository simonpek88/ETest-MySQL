# ETest-MySQL 项目概览

> 本文件随代码一起版本化（`.serena/memories/`）。结构或约定变更后必须同步更新再 push，其他电脑 clone/pull 后即可获得最新项目认知。
> 2026-12-25 补充（主版本升至 1.16，CHANGELOG 最新 1.16.5334，README 徽章同步）：`commModules.normalize_q_option()` 统一 qOption 格式化（AI 出题、Word 导入、审核保存、修改保存均接入，选项文本内分号改中文逗号）；`ai_judge.py` 的 `verify_option_analysis`/`_map_answer_to_option_letter` 改为复用 `rag_client.choice_options`，全库统一只按 `[;；]` 或字母行首切分（修复中文逗号导致「逐项不完整 4/5」误判存疑），`choice_options` 仅多行才按字母行首切（修复 `A、` 开头单行题误拆）；`rag_client._build_context_block` 新增 `_context_scope_label()` 在背景材料头补所属规程/表格名；`displayifyText()` 增加 `<br\s*/?>` → Markdown 硬换行；`AI_ANALYSIS_BLIND_PROMPT`/`OPTION_ANALYSIS_SCHEMA_NOTE` 补判题口径（按指定规程锁定依据、概括表述不抠字眼、否定式题结论与逐项一致），`QWEN_RAG_SYSTEM_PROMPT` 禁 HTML 标签。同日再补：`project_rag.local_rag_answer` 默认 `thinking=False`（Hy4 实测思考开 11.16s/2782 字推理 vs 关 1.12s，且思考开可能正文为空；空正文现在返回 `error=True` 提示重试），`knowledge_qa.py` 调用显式传 `thinking=False` 并去掉「深度思考较慢」欢迎语；`app/db.py` 新增 `invalidate_session()`，`execute_sql_and_commit` 对 `autocommit=True` 时 `commit()` 报 `read of closed file` 的连接回收场景吞异常并丢弃缓存连接（返回成功）；`etest.py` 与 `local_rag/app/main.py` 新增 `_patchProactorConnReset()` 过滤 Windows asyncio Proactor 的 WinError 10054 `ConnectionResetError` 日志并保留关闭清理。北京站随机 50 题评测：Hit@8 50/50、MRR@8 0.870、一致 45/50，5 道不一致题逐题复盘（1339 靠章节标签转一致、1295 题干改写「过滤器」后转一致；260/1295/1867 补人工解析并恢复审核；11/1867 的精确依据分别被 `max_supplement=1` 与附件章节软加权挤出 Top8，属后续 ③ 待办）。同日 13:31 之后（提交 `5fa3556`）：知识库检查表问答优化——`local_rag/app/checklist_context.py`、`/v1/search` 新增 `checklist_source` 参数返回 `checklist_context`、`rag_client.retrieve_open_checklist`、`project_rag._online_rag_context/_format_rag_context`（检查表类问题直接用该站完整检查表上下文，不走多路改写）；`knowledge_qa.py` 的 Hy4 问答改为 `thinking=client_type == "hy4"`（Hy4 重新开启思考，DeepSeek/Qwen 保持关闭），`local_rag_answer` 函数默认仍为 `thinking=False`。系统名统一改为「安全生产业务综合考培系统」（`app/config.py` 的 `APPNAME_CN`、`etest.py` 的 `page_title`、README、`project_rag.SYSTEM_PROMPT`、`Project_Overview/project_qa_kb.json`）。
> 最近一次全面核对：2026-12-24（同日补充：个人画像「选择分析模型」改为从 `setup_*` 读并默认选中 `param=1`，见 `study.py` 行；北京站 SOP 全量 767 题盲测评测见 `mem:local_rag`）。P0–P3 检索/解析路线图全部落地：**选项级补充召回**`options/option_recall`（47 题 A/B 全面正向）、**重排候选池满额补齐**`_fill_rerank_pool`、**父表归并**`_parent_merge_final`（同 parent_id 多行只占一个 TopN 名额，`evidence_ids` 保留出处）、**上下文预算管理**`build_context`（超预算截短保留开头，实际引用与校验依据统一）、**`_structCheck` 纳入存疑判定**、**证据不足二次检索**`missing_targets_from_result/retrieve_supplement`、**自动审核多选要求全选项覆盖**`_multi_option_full`、**章节权重 cw=0.1** 写入本机 settings（47 题一致率 46/47 最高）、**Reranker 专用指令**已实现但 47 题复测净负面（MRR 0.9085→0.8128、一致率 46/47→44/47）→ 默认关闭并显式 `rerank_instruction: false`；P3 阶段诊断：正确证据进候选池后 100% 进 Top8，dense 30/41、bm25 40/41、rrf/pool 41/41 → Dense/BM25/RRF 不调参；随机 100 题复测 Hit@8 96/100、一致率 92/100，4 道资料侧不一致题 12/17/1632/1811 转未审核；8765 需重启加载新代码）。此前 12-23（`ingest.py` 修复内嵌应急预案 `plan_label` 串标 + **表格脚注随行、短标题不单独成片**；出处错配 1394→0，方案编号收敛为预案1/2/3；北京站全量 776 题评测 Hit@8 91.8%/MRR 0.7634，未命中 64 道存为回归题集，其中「答案词不在 Top8」22 道已回退为未审核；审核列表站室题库排序改为 `chapterName, doubtFlag DESC, ID`；新增 `local_rag/tools/set_aikey.py`；**重建/重载索引由用户自己执行**；检索侧 text 去重已验证待实现；ima/腾讯云 ADP 对话接口已实测但未接入，ADP 批量生成解析暂搁置）。此前 12-22：练习解析 A.I. 模型新增「Hy4-Flash」在线选项并写入全部 `setup_*` 表，沿用 `aikeys.tencent_tokenhub`；显示名一律由 `setup_*` 的 paramName 去掉"大模型"派生，各站室统一 `Qwen大模型`/`DeepSeek大模型`/`Hy4-Flash大模型`；AI 出题接入 `hy4_AI_GenerQues`（no-thinking），出题页模型选项从 `setup_*` 读、Word 文件名与目标章节大致匹配不一致时二次确认防传错；企业知识库问答新增「知识库+Hy4-Flash」「知识库+DeepSeek」两个在线模式，经腾讯云 TokenHub OpenAI 兼容接口；顶层建列 `_ensure_audit_schema` 连接失败重试、删除解析 popover 动态 key 收起；`Demo/` 重命名为 `Project_Overview/`，项目问答知识库内容更新并重建索引；`app/paths.py` 常量改为 `PROJECT_OVERVIEW`；会话空闲超时 3 小时。此前 12-21 核对：解析质量三步校验、知识缺口闭环、企业知识库问答留痕与依据治理、补充知识点生效、版本号 1.15.5252；12-19 核对：本地大模型、加密标准、企业知识库三模式、菜单命名（版本号 1.15.5202）；12-16 核对：本地 RAG 程序迁入项目 `local_rag/`，配置/模型/索引留本机；docs_root 相对路径；空壳标题块切片侧过滤；新增 `Test/rag_evals/`。
> 跨机路径口径：`D:/Local_RAG`、`D:/Local_LLM` 两台电脑目录一致（见 `mem:conventions`）。

## 用途
安全生产业务学习考试系统（E-Test）。Streamlit Web 应用，提供账号/人脸登录、考试、普通与智能练习、题库管理与审核、错题/关注题集、规章学习、职鉴学习/实操、企业知识库问答、A.I. 出题与解析、学习画像、排行/证书徽章、培训看板、系统管理、数据库备份。系统名已去掉「调控中心」，使用手册仍暂未同步改名。
- `etest.py`：入口（ROUTES 映射页面）+ 答题簇 + 7 个 `page_*` 路由目标；练习解析区支持本地 RAG 盲测、三步校验存疑入库与本地大模型可选。练习解析模型选项由 `setup_*` 的 `%大模型` paramName 动态生成（显示名=paramName 去"大模型"，`family` 内部键仍为"通义千问"/"DeepSeek"/"Hy4-Flash" 供 `_callAIModelJson` 查表）；`xxx解析模式` 行只写不读（每会话默认回到首个便宜子模式省 token）；顶层 `_ensure_audit_schema()` 对连接失效重试一次。
- `README.md`：对外说明；`Handoff.md`：本地知识库改造及各阶段工作交接文档，勿当空文件忽略。

## 技术栈
Python 3.11+ / Streamlit 1.68；版本锁定见 `requirements.txt`，摘要见 `mem:tech_stack`。加密标准见 `mem:crypto`：aikeys Fernet、用户密码 Argon2id、备份用 `.fernet.key` 派生子密钥。

## 代码结构（2026-12-19 核对）
### 入口与基础设施
- `etest.py`（约 1662 行）：登录门禁 → 侧边栏 `sac.menu` → `ROUTES` 映射页面。答题簇仍在此文件：作答先写内存缓存，切题/交卷才落库；练习交卷额外写 `trainingresult`。练习解析区 `retrieve_context()` 检索本地 RAG、`save_doubt_analysis()` 存疑入库、三步校验标记存疑（`_structCheck` 已纳入存疑判定 `structOk`）、证据不足二次检索 `missing_targets_from_result()/retrieve_supplement()` 自动补检重答；本地模型只在登录时探活成功后可选。
- 菜单：考试模式一级目录「考试」（选择考试/开始考试）；练习模式一级目录「练习与培训」（生成题库/题库练习/规章学习/职鉴理论学习/职鉴实操模拟/企业知识库）；管理端一级目录「系统维护」（参数设置/知识库检索设置/数据库备份/信息查询/用户状态/操作日志），原「查询」菜单取消并入。无 Demo 菜单；旧「密码加密」入口已删。
- `app/config.py`（21 行）：应用名 `APPNAME_CN = 安全生产业务综合考培系统`（2026-12-25 更名）/ `APPNAME_EN = E-Test`、版本常量、评分 `EMOJI`、登录令牌 `LOGIN_TOKEN_KEY` / `LOGIN_TOKEN_TTL=8h`。改 token key 会使已登录浏览器失效。
- `app/paths.py`（42 行）：资源路径单一来源；新增 `FERNET_KEY_FILE = ROOT/.fernet.key`；写目录前 `ensure_dir()`。
- `app/state.py`：所有 `st.session_state` 键名唯一来源，类 `K` 的属性名与键值一致；含 `local_llm_available`、`project_local_llm_messages`、`project_hy4_messages`、`project_ds_messages`、`del_analysis_popover_seq`、`ai_gener_confirm`。
- `app/db.py`（60 行）：`session()` 返回 `(conn, cur)`；连接挂会话跨 rerun 复用，游标每次新建；`_alive()` 节流 `ping(reconnect=True)`；CLI 环境退化为新建连接。`close_session()` 登出归还连接。
- `app/audit.py`（22 行）：`updateKeyAction()` 写 `keyactionlog`。

### app/ui/ 页面模块
| 文件 | 行数 | 职责 |
|---|---:|---|
| `common.py` | ~235 | localStorage、登录令牌、表名校验、访问计数徽章、时钟、表格高亮、版本信息。`aboutInfo()` 通过 `app.paths.RAG_INDEX_META` 读取发布索引的 `release_version`，在评分标签首行显示 |
| `login.py` | 514 | token 恢复、登录/登出、人脸录入与比对（单独同意+PIA）、用户画像、密码校验、登录时本地模型探活、考试入口人脸门禁 |
| `query.py` | 423 | 信息查询、用户状态管理、答题记录/成绩查询 |
| `demo.py` | 80 | 仅 A.I. 填空/简答判题演示；企业知识库问答已迁出 |
| `knowledge_qa.py` | ~450 | 企业知识库问答（项目问答 / 知识库+Qwen / 知识库+Hy4-Flash / 知识库+DeepSeek / 知识库+本地大模型），问答留痕、参数题先分析后检索；各在线模式独立对话历史 |
| `knowledge_gaps.py` | 247 | 知识点补充管理页：缺口逐条审核 + 手工新增分区 |
| `rag_settings.py` | 251 | 知识库检索设置页（权重、开关） |
| `questions.py` | ~890 | 题库录入（Word/AI）、试题修改与审核（含 doubtFlag 存疑复核）、章节权重；AI 出题模型选项从当前站室 `setup_*` 的 `%大模型` 行读取（显示名=去"大模型"），分派 DeepSeek/Qwen/Hy4-Flash 三出题函数；点生成时用 `_rough_chapter_match` 比对 Word 文件名与目标章节（下拉/新输入都算），不一致弹二次确认（`ai_gener_confirm`）防传错 |
| `account.py` | 232 | 用户编码查询、改密、重置密码；旧密码加密页已删 |
| `settings.py` | 840 | 参数设置、数据录入、站室/用户新增、AI 模型配置、数据库运维与备份 |
| `study.py` | ~655 | 学习信息、排行、证书、徽章、错题集、画像展示；个人画像「选择分析模型」从当前站室 `setup_*` 的 `%大模型` 行读取（显示名=去"大模型"，默认选中 `param=1`，`Qwen` 映射到内部键「通义千问」供 `_callAIModelJson` 查表），与 `etest.py`/`questions.py` 模型选项口径一致 |
| `training.py` | 867 | 一键练习、推荐题单、专项练习、组卷、培训看板、练习结果表 `trainingresult` |

`page_home` / `page_reg_learn` / `page_prof_learn` / `page_prof_prac` / `page_prof_admin` / `page_reg_admin` / `page_exam` 留在 `etest.py`，是 `ROUTES` 落点。

### app/services/
- `export.py`（357 行）：考试成绩 Excel、题库 Word、答题记录 Excel 导出。
- `ai_judge.py`：A.I. JSON 判分/解析簇，对外 `*_Json_AI`、`is_answer_consistent`、`save_question_analysis`/`save_doubt_analysis`、解析持久化；含盲测 prompt、本地专用短提示词、本地原始返回落盘；三步校验 `verify_basis_quotes`/`verify_numbers`/`verify_option_analysis` + 逐项渲染 `render_option_analysis_markdown`。`_callAIModelJson` 的 `modelConf` 支持「通义千问」(qwen-max)、「DeepSeek」(deepseek-flash)、「Hy4-Flash」(`hy4-flash`，走 TokenHub `tencent_tokenhub` 密钥，`response_format=json_object` + `thinking` 开关)，全部 5 个 `*_Json_AI` 入口共用。详见 `mem:local_rag`。
- `ai_local.py`（45 行）：本地模型地址/别名配置、socket 探活、思考块清理。
- `ai_http.py`（25 行）：OpenAI 兼容客户端构造与缓存客户端。
- `crypto.py`（73 行）：Fernet 配置加解密、Argon2id 密码哈希、备份专用 HKDF 子密钥。
- `ability_profile.py`（325 行）：用户能力画像簇。
- `rag_client.py`（约 343 行）：本地知识库检索 HTTP 客户端 `retrieve_context()` / `retrieve_for_practice()` / `retrieve_open()` / `index_status()`，显示层 `displaySource()`/`displayifyText()`；上下文预算 `build_context()`/`format_context()`；选项补充检索参数 `options`/`option_recall`；证据不足二次检索 `missing_targets_from_result()`/`retrieve_supplement()`。
- `ai_mode.py`（69 行）：A.I. 在线/本地切换开关（按站室存 `setup_*`「A.I.运行模式」）。
- `auto_audit.py`（约 268 行）：本地知识库+规则自动审核；`high_confidence` 多选题用 `_multi_option_full` 要求 Top 结果覆盖全部正确选项（避免部分命中即放行）。
- `knowledge_gap.py`（501 行）：知识缺口 `knowledge_gaps` 表 CRUD、去重合并、补充 md 导出。
- `qa_log.py`（195 行）：企业知识库问答留痕 `qa_log` 表。

### 根目录模块
- `commFunc.py`：Fernet 密钥读取 `getEncryptKeys()`、规范化答案比对 `answers_equal()`、A.I. 出题三函数 `deepseek_AI_GenerQues`/`tongyi_AI_GenerQues`/`hy4_AI_GenerQues`（共用 `build_gener_prompt`，Hy4 走 TokenHub `tencent_tokenhub` 且默认 no-thinking）、组卷/自适应组卷、动态考试表 `CreateExamTable`、SQL helper、共享 helper。旧 AES `encrypt/decrypt` 仅迁移工具使用，业务不要再引。
- `commModules.py`（290 行）：`getVerInfo`、表清理/去重、题目规范化、站室列表、`get_update_content`。
- `regFunc.py`（578 行）/ `regUI.py`（524 行）：规章学习模块，自动建表 `reg_category`/`regulations`/`reg_points`/`reg_questions`；通过参数接收 `conn, cur`，自身不建连接。
- `face_login.py`（227 行）：摄像头/WebRTC 人脸比对登录与录入，照片 SHA256 去重，写 `users_face_data`。
- `project_rag.py`：三入口——`rag_answer()` 是旧项目文档在线 RAG（text-embedding-v4 + qwen-max，代码保留但 UI 已删）；`local_rag_answer()` 是企业知识库在线问答，经 `client_type`（`qwen`/`hy4`/`deepseek`）与 `thinking` 参数复用于「知识库+Qwen」(qwen-max)、「知识库+Hy4-Flash」(`hy4-flash`)、「知识库+DeepSeek」(`deepseek/deepseek-flash`)；后两者走腾讯云 TokenHub OpenAI 兼容接口 `https://tokenhub.tencentmaas.com/v1`，密钥 `aikeys.tencent_tokenhub`（`TOKENHUB_BASE_URL` / `TOKENHUB_KEY_NAME`），用 `extra_body={"thinking":{"type":"enabled"/"disabled"}}` 控推理；`local_model_rag_answer()` 是「知识库+本地大模型」（8765 检索 + 8766 生成）。含问答先分析后检索、参数口径展开、依据排序与补充知识点优先。三模型同题对比（2026-12-22）：qwen-max 6.4s 无推理、hy4-flash 29.4s、deepseek-flash 50.4s，deepseek 最准、qwen 最快；用户决定保留 DeepSeek 模式。
- `mysql_pool.py`（24 行，已被 .gitignore 忽略但历史曾跟踪）：PooledDB 连接池，本机 MySQL 3001，库 `etest-mysql`；密码硬编码，勿提交。
- `db_tool.py`（311 行）：备份/恢复 CLI，仅 `backup`/`restore`；mysqldump → gzip(6) → Fernet，文件头 `ETESTBK01`，输出 `DB/MySQL_Backup/*.sql.enc`。密钥来自 `.fernet.key` 派生的备份子密钥；无 `init`、无备份密码、无 `aikeys.bskey`。CLI 直接 `mysql_pool.get_connection()`，不经 `app.db.session()`。备份产物与同名 `.sha256` 纳入 Git 追踪。
- `gen_badges.py`（98 行）：pybadges 生成 SVG 徽章到 `Images/badges/`，用 `package_info` 去重。
- 天气模块 `gd_weather.py`、`hf_weather.py` 与 `commFunc.gen_jwt()` 已于 2026-12-18 全部删除，不再恢复。

### 本地大模型（2026-12-19）
- 模型 `Qwen3.5-4B-Q4_K_M.gguf`，llama.cpp `llama-server.exe` 常驻 127.0.0.1:8766；启动脚本只在本机 `D:/Local_LLM/start_local_llm.bat`，项目内不保留副本、不进 Git。范围仅练习解析可选 + 企业知识库「知识库+本地大模型」问答；不进正式判分/出题/规章。详见 `mem:local_llm`。

### 本地知识库服务（2026-12-16 迁入项目）
- `local_rag/app/`：`config.py` 定义构建与发布目录，`index_files.py` 负责快照同步和校验，`ingest.py` 切片，`search.py` 加载索引并检索，`main.py` 提供 HTTP 接口，`models.py` 管理模型。用 `local_rag.app.*` 导入。
- `local_rag/tools/`：`build_index.py` 先从数据库导出站室补充材料到 `QuesRefer/`，再重建并发布索引，另提供索引重载命令。`evaluate.py` 负责评测，`audit_chunks.py` 负责切片审计。
- `D:/Local_RAG/data/` 是本机构建目录，配置、词表和模型也放在 `D:/Local_RAG/`。项目 `local_rag/data/` 是服务读取的发布目录，由 GitHub 在两台电脑间同步，`vectors.npy`、`chunks.json`、`table_parents.json` 使用 Git LFS。`docs_root: QuesRefer` 按项目根解析。详见 `mem:local_rag`。

### 资源与测试目录
- `MyComponentsScript/*.txt`：嵌入 Streamlit 的 HTML 片段。`Clock-Big-Circle.txt` 已删除。
- 其他目录：`DB/MySQL_Backup/`、`Project_Overview/`、`Documents/`、`ExamResult/`、`Fonts/`、`ID_Photos/`、`Images/`、`InputQues/`、`QuesDoc/`、`QuesRefer/`、`Test/`。
- `QuesRefer/`：企业文档与知识库源语料。`北京站SOP/` 已纳入 Git 跟踪（`.gitignore` 用 `QuesRefer/*` + `!QuesRefer/北京站SOP/`），其他来源目录按 `.gitignore` 排除。来源映射见本地服务 `settings.yaml` 的 `source_catalog`。
- `Documents/`：规范文档 `Local_RAG_Deployment.md`（入库）；`人员名单.xlsx` 敏感文件已忽略。
- `Test/`：5 个 `_test_*.py` 手工场景脚本（无 pytest/unittest `def test_`），pytest 默认不收集；`Test/rag_evals/` RAG 评测脚本。保留追踪用于多电脑同步。
- `.streamlit/`、`.playwright-mcp` 为本机缓存，已忽略。`.codebuddy/skills/changelog-updater/` 随 Git 同步；`.gitignore` 为 `.codebuddy/*` + `!.codebuddy/skills/`。
- **Streamlit 官方 agent skill（v1.68）**：随 Git 同步的权威副本是 `.codebuddy/skills/streamlit-docs/`（81 文件，SKILL.md 约 40KB，含 references/ 30 篇 + 模板），`use_skill("streamlit-docs")` 加载。`.claude/` 已在 `.gitignore` 忽略，其中 `skills/developing-with-streamlit/` 是各机本地的 SymbolicLink（指向本机 Streamlit 安装目录，如台式机 K 盘），是否存在取决于该机器装了哪个版本——2026-12-21 在笔记本核对时不存在，但不能推断台式机也不存在，不要写死成全局事实。改 Streamlit 代码前必须按 SKILL.md 的 Reference routing table 读对应 reference 全文。
- `.serena/`（含 `project.yml` 与 `memories/`）随代码版本化；`.serena/.gitignore` 排除 `cache/` 与 `project.local.yml`。结构/约定变更后更新本文件再 push。

## 版本号机制
- 常量在 `app/config.py`（`APP_VERSION = 1.16`）。`getVerInfo()` 返回 `(verinfo, verLM, likeCM)` = (`SUM(pyMC)`, `MAX(pyLM)`, 平均评分)；**building = `SUM(pyMC)`**（第一个返回值）。
- `updatePyFileinfo()` 只扫描项目根目录 `.py`，`app/services/` 改动不会自动计数；用户已永久授权版本脚本阻塞时直接补 `verinfo` 计数。building 以各机 `verinfo` 表 `SUM(pyMC)` 实时值为准（笔记本 2026-12-21 核对为 5271，台式机以自身 DB 为准），CHANGELOG/README 徽章可能短暂滞后（当时均为 1.15.5252）；记忆中不要固化具体数字。
- 展示唯一入口 `app.ui.common.getAppVerInfo()`，模块级 `_APP_VER_CACHE` 每次脚本重跑只刷新一次；新增展示位不要再直接调 `getVerInfo()`。展示 4 处：侧边栏、主页、关于页、badge。
- CHANGELOG 更新必须用项目 skill `.codebuddy/skills/changelog-updater/`：版本取 `APP_VERSION + SUM(pyMC)`，由 `scripts/next_version.py` 计算，文案通俗面向使用者，六类标签固定。`get_update_content()` 只扫前 30 行，新条目必须放在前 30 行内。

## 首页统计徽章
- `displayVisitCounter_static()`（`@st.fragment`）渲染访问次数与在线人数两个徽章。
- 在线口径：登录置 `activeUser=1`，只有登出才置 0；刷新/关页面不清零，人数会偏高。考试模式登录要求 `activeUser=0`。

## 数据库约定
- 业务连接统一 `app.db.session()`；命令行工具（`db_tool.py`）直接用 `mysql_pool.get_connection()`。MCP 用 `.mcp.json`，备份 CLI 可用 `.mysql.cnf`。不要记录或提交明文密码。
- 主要表：`users`、`users_face_data`、`aikeys`、`verinfo`、`keyactionlog`、`login_rec`、`questions`、`commquestions`、`morepractise`、`favques`、`studyinfo`、`trainingresult`、`questionaff`、`stations`、`setup_<站名>`/`setup_默认`、`examidd`、`examresult`、动态 `exam_*`/`exam_final_*`、`user_ability_profile`、`package_info`、`rag_config`、`knowledge_gaps`（知识缺口）、`qa_log`（企业知识库问答留痕）、`练习评测样本`、规章表。2026-12-18 已删除 `hf_cn_city` 表和 `stations.location_id` 列。
- 加密：`aikeys.aikey` 是 Fernet token；`users.userPassword` 是 Argon2id 哈希；`aikeys` 已无 `bskey`。`.fernet.key` 丢失会导致配置与备份无法解密，必须备份。详见 `mem:crypto`。
- `verinfo` 双重用途：版本/building 统计与杂项状态，故 `SUM(pyMC)` 含这些计数。
- 多处运行时自动迁移/补列。新题默认 `未审核`，组卷只取 `已审核`。
- `questions`/`commquestions` 有 `doubtFlag TINYINT(1)`（AI 盲测存疑标记，默认 0）+ 索引 `idx_doubtFlag`；存疑题保持 `auditStatus=已审核`，正常参与出题，同时进入审核复核列表。
- 用户编码为整数，时间多为 INT 秒级时间戳，时区 UTC+8。值一律 `%s` 参数绑定；表名/列名仍 f-string 拼接但须先校验并反引号包裹。
- 题库 `qAnswer`：单选/多选为 0-based 选项下标（多选分号分隔如 `0;2`，`2`=选项 C），判断题 `0`/`1`，填空题为文本；展示用 `chr(65+int(i))`。填空判分用 `answers_equal()` 规范化匹配，不走 AI。
- 培训看板口径：`studyinfo` 无站室字段，按 `JOIN users` 取用户当前 `StationCN`；`trainingresult` 每次练习交卷一条，看板练习场次/合格率/明细直接查它。

## 运行与验证
- 启动：`streamlit run etest.py --server.port 8501`（测试实例常用 8502）。
- 备份/恢复：`python -X utf8 db_tool.py backup` / `python -X utf8 db_tool.py restore <时间戳>`；无需密码，需本机 `.fernet.key`。
- 本地模型：`D:/Local_LLM/start_local_llm.bat`；重启 Streamlit 才会加载新 Python 模块，llama-server 不必因提示词改动重启。
- 校验脚本：旧文档提到 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py`，当前仓库不存在，不能依赖。最低限度用 `python -X utf8 -m py_compile etest.py` 与 agent API 冒烟。
- 本地知识库服务：`python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`，`GET /health` 看索引状态；建索引 `python -m local_rag.tools.build_index`，详见 `mem:local_rag`。
- 前端交互：用户明确要求不用 Playwright 浏览器测试。优先按 Streamlit 官方 skill 的 `references/testing.md` 用 agent API 或 `st.testing.v1.AppTest` 驱动；纯逻辑用 Python 脚本验证。

## 注意事项
- Windows 能跑不代表 Linux 正常：`questionAff`/`questionaff` 大小写混用仍需留意。
- 页面刷新会登出（依赖 session_state，仅登录态有 8 小时 token 兜底）。备份文件是加密压缩 `.sql.enc`，不能当普通 SQL 查看；它与同名 `.sha256` 已纳入 Git 追踪。
- 作答路径对性能敏感：避免在答题 fragment 内新增 SQL/文件 IO。
- `dlib/*.dat` 与 `dlib/*.whl` 已取消追踪，本地保留。
- Git push 失败优先判断 VPN/代理节点异常，提示用户换节点，不要反复改 git 配置。
