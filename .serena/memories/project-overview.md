# ETest-MySQL 项目概览

> 本文件随代码一起版本化（`.serena/memories/`）。结构或约定变更后必须同步更新再 push，其他电脑 clone/pull 后即可获得最新项目认知。
> 最近一次全面核对：2026-12-16（本地 RAG 程序迁入项目 `local_rag/`，配置/模型/索引留本机；docs_root 相对路径；空壳标题块切片侧过滤；新增 `Test/rag_evals/`）。此前 12-14 全面核对：本地知识库多来源改造、source_catalog 主表、--rebuild CLI、取消版本号、QuesRefer 移出 Git、qAnswer 0-based 规则。

## 用途
调控中心安全生产业务考培系统（E-Test）。Streamlit Web 应用，提供账号/人脸登录、考试、普通与智能练习、题库管理与审核、错题/关注题集、规章学习、A.I. 出题与解析、学习画像、排行/证书徽章、培训看板、系统管理、数据库备份、知识库 Q&A。
- `etest.py`：入口（1321 行），只保留主脚本、`ROUTES` 路由表、答题簇与 4 个 `page_*` 路由目标；练习解析区已接入本地知识库 + 盲测存疑。
- `README.md`：对外说明；`Handout.md`：**本地知识库多来源改造的交接文档**（目的/上下文/进程），2026-12-14 重写，勿再当空文件忽略。

## 技术栈
Python 3.11+ / Streamlit 1.68；版本锁定见 `requirements.txt`，摘要见 `mem:tech_stack`。

## 代码结构（2026-12 拆分后）
### 入口与基础设施
- `etest.py`（1321 行）：登录门禁 → 侧边栏 `sac.menu` → `ROUTES` 映射到页面函数。答题簇为最后未拆的大块：`exam`、`renderExamArea`、`submit_dialog`、`calcScore`、`updateAnswer`、`flushPendingAnswer`、倒计时与缓存辅助。作答先写内存缓存，切题/交卷才落库；练习交卷额外写 `trainingresult`。练习解析区 `retrieve_context()` 检索本地 RAG、`save_doubt_analysis()` 存疑入库，详见 `mem:local_rag`。
- `app/config.py`：应用名/版本常量、评分 `EMOJI`、登录令牌 `LOGIN_TOKEN_KEY` / `LOGIN_TOKEN_TTL=8h`。改 token key 会使已登录浏览器失效。
- `app/paths.py`：资源路径单一来源；静态、数据、根文件、敏感文件常量集中；写目录前 `ensure_dir()`。
- `app/state.py`：所有 `st.session_state` 键名唯一来源，类 `K` 的属性名与键值一致。
- `app/db.py`：`session()` 返回 `(conn, cur)`；连接挂会话跨 rerun 复用，游标每次新建；`_alive()` 每 5 秒节流 `ping(reconnect=True)`；CLI 环境退化为新建连接。`close_session()` 登出归还连接。
- `app/audit.py`（26 行）：`updateKeyAction()` 写 `keyactionlog`。

### app/ui/ 页面模块
| 文件 | 行数 | 职责 |
|---|---:|---|
| `common.py` | 303 | localStorage、登录令牌、表名校验、访问计数徽章、时钟、表格高亮、版本信息 |
| `login.py` | 423 | token 恢复、登录/登出、人脸录入与比对、用户画像、密码校验 |
| `query.py` | 423 | 信息查询、用户状态管理、答题记录/成绩查询 |
| `demo.py` | 426 | A.I. 判题演示、练习评测演示、知识库 Q&A（RAG） |
| `questions.py` | 706 | 题库录入（Word/AI）、试题修改与审核（含 doubtFlag 存疑复核）、章节权重 |
| `account.py` | 233 | 用户编码查询、改密、重置密码、加密 |
| `settings.py` | 816 | 参数设置（含 RAG检索背景材料 开关）、数据录入、站室/用户管理、AI 模型配置、数据库运维与备份 |
| `study.py` | 809 | 学习信息、排行、证书、徽章、错题集、画像展示（2026-12-18 已删地理热力图与登录热度图） |
| `training.py` | 824 | 一键练习、推荐题单、专项练习、组卷、培训看板、练习结果表 `trainingresult` 建表/写入 |

`page_home` / `page_reg_learn` / `page_reg_admin` / `page_exam` 留在 `etest.py`，是 `ROUTES` 落点。

### app/services/
- `export.py`（446 行）：考试成绩 Excel、题库 Word、答题记录 Excel 导出。
- `ai_judge.py`（675 行）：A.I. JSON 判分/解析簇，对外 `*_Json_AI`、`is_answer_consistent`、`save_question_analysis`/`save_doubt_analysis`、解析持久化；含盲测 prompt `AI_ANALYSIS_BLIND_PROMPT`、选项映射 `_map_answer_to_option_letter`。
- `ability_profile.py`（311 行）：用户能力画像簇（规范化、渲染、持久化、读取）。
- `rag_client.py`：本地知识库检索 HTTP 客户端 `retrieve_context(question, chapter, top_k, source, mode)` + `index_status()`，服务由项目内 `local_rag/` 提供，超时/不可用降级；详见 `mem:local_rag`。

### 根目录模块
- `commFunc.py`（941 行）：AES 加解密与密钥、A.I. 出题调用、组卷/自适应组卷、动态考试表 `CreateExamTable`、SQL helper、共享 helper `_toText`/`_toNumber` 等。业务簇不要继续堆回此文件。
- `commModules.py`（244 行）：`getVerInfo`、表清理/去重、题目规范化、站室列表、`get_update_content`。
- `regFunc.py`（672 行）/ `regUI.py`（505 行）：规章学习模块，自动建表 `reg_category`/`regulations`/`reg_points`/`reg_questions`；通过参数接收 `conn, cur`，自身不建连接。
- `face_login.py`（281 行）：摄像头/WebRTC 人脸比对登录与录入，照片 SHA256 去重，写 `users_face_data`。
- `project_rag.py`：两套 RAG 并存——①项目/软件文档在线 RAG `rag_answer()`（text-embedding-v4 + numpy 余弦 + qwen-max，语料 README/CHANGELOG/requirements/使用手册/智能练习 + `Demo/project_qa_kb.json` 的 25 条稳定问答，2026-12-14 起共 74 切片，产物在 `Demo/`），重建调用 DashScope embedding（付费）；②本地知识库问答 `local_rag_answer()`（走 rag_client 检索 + qwen-max 生成带引用）。命名/prompt 无 SOP/北京站字样。详见 `mem:local_rag`。
- `mysql_pool.py`（24 行，已被 .gitignore 忽略但历史曾跟踪）：PooledDB 连接池，本机 MySQL 3001，库 `etest-mysql`；密码硬编码，勿提交。
- `db_tool.py`（399 行）：备份/恢复 CLI（`init`/`backup`/`restore`），mysqldump → gzip(6) → AES-256-CBC，输出 `DB/MySQL_Backup/*.sql.enc`。备份密码从 `aikeys.bskey` 自动读取（由 `.key.salt` 主密钥加密）；`restore` 仍提示手工输入该密码。按 gzip 魔数兼容旧版未压缩备份。CLI 直接 `mysql_pool.get_connection()`，不经 `app.db.session()`，裸 Python/计划任务无 Streamlit `missing ScriptRunContext` 警告；网页端 `do_backup()` 也用独立池连接读 `bskey`，用完关闭，不动会话连接。备份产物 `.sql.enc` 与同名 `.sha256` 校验文件纳入 Git 追踪，随代码提交。
- `gen_badges.py`（117 行）：pybadges 生成 SVG 徽章到 `Images/badges/`，用 `package_info` 去重。
- 天气模块 `gd_weather.py`、`hf_weather.py` 与 `commFunc.gen_jwt()` 已于 2026-12-18 全部删除，不再恢复；`folium`/`pydeck`/`streamlit_folium`/`streamlit-nivo` 依赖同步移除。

### 本地知识库服务（2026-12-16 迁入项目）
- `local_rag/`（顶层包，随项目 Git 同步）：`app/`（config/ingest/main/models/search/__init__，检索服务本体）、`tools/`（build_index.py 建索引 CLI、evaluate.py 离线评测、audit_chunks.py 切片审计）。import 一律 `local_rag.app.*`，避免与项目已有 `app/` 包撞名。
- 配置/词表/`models/`/`data/` 留本机 `D:\Local_RAG\`，**不进 Git、不进 OneDrive**；`docs_root: "QuesRefer"` 为相对路径按项目根解析。启动用 `D:\Local_RAG\start_local_rag.bat`（通过 junction `D:\Local_RAG\project` 切到项目根）。详见 `mem:local_rag`。

### 资源与测试目录
- `MyComponentsScript/*.txt`：嵌入 Streamlit 的 HTML 片段。`Clock-Big-Circle.txt` 已删除，旧的大小写路径坑不再存在。
- 其他目录：`DB/MySQL_Backup/`、`Demo/`、`Documents/`、`ExamResult/`、`Fonts/`、`ID_Photos/`、`Images/`、`InputQues/`、`QuesDoc/`、`QuesRefer/`、`Test/`（`Audio/` 已删）。
- `QuesRefer/`：**企业文档与知识库语料，仅本地保留，已从 Git 追踪移除**（`.gitignore` 排除）；多来源文献目录——`北京站SOP/`、`天津站SOP/`、`武清站SOP/`、`总控室SOP/`、`调控中心体系/`、`国家标准/`、`公司体系/`（文件均无"修订版"版本号，内容变更靠清索引重建）；另有体系规章/、规程/、知识点/。来源映射见本地服务 `settings.yaml` 的 `source_catalog`。规章上传不再写入项目目录，改用系统临时目录解析后即删（原 RegWord/ 备份机制已取消）；目标规范 `Local_RAG_Deployment.md` 已迁至 `Documents/` 并去除版本号。
- `Documents/`：规范文档 `Local_RAG_Deployment.md`（入库）；`人员名单.xlsx` 为敏感文件，已 `.gitignore` 排除。
- `Test/`：5 个 `_test_*.py` 手工场景脚本（`_test_alloc.py`/`_test_gener*.py`，无 pytest/unittest `def test_`），pytest 默认不收集；涉及组卷/答题时手动运行。保留追踪用于多电脑同步。`Test/rag_evals/`：本地 RAG 评测脚本（judge / eval_questions / make_bj_sample + `data/` 样例），2026-12-16 从 `D:\Local_RAG\reports` 迁入，详见 `mem:local_rag`。
- `.streamlit/`、`.playwright-mcp` 为本机缓存，已忽略。`.codebuddy/` 现用于项目 Skill：`.codebuddy/skills/changelog-updater/`（SKILL.md + references/ + scripts/）。2026-12-18 调整 `.gitignore` 为 `.codebuddy/*` + `!.codebuddy/skills/`，仅同步 Skills 目录，其余本地文件仍忽略。
- **Streamlit 官方 agent skill（v1.68）**：权威内容在项目根 `.claude/skills/developing-with-streamlit/`（真实目录，SKILL.md + references/ 30 篇，约 960KB），是改 Streamlit 代码的标准参考；`.agents/skills/developing-with-streamlit` 是指向不存在 K 盘的失效文本指针，忽略（见 `mem:conventions`）。
- ~~本地知识库服务在 `本地知识库服务目录/`~~ 已过时：2026-12-16 程序迁入项目 `local_rag/`，仅配置/模型/索引仍在 `D:\Local_RAG\`；FastAPI 8765 + ritrieve_zh_v1(1792维) + Qwen3-Reranker-0.6B。详见 `mem:local_rag`。

## 版本号机制
- 常量在 `app/config.py`（`APP_VERSION = "1.15"`）。`getVerInfo()` 返回 `(verinfo, verLM, likeCM)` = (`SUM(pyMC)`, `MAX(pyLM)`, 平均评分)；**building = `SUM(pyMC)`**（第一个返回值），不是三者相加。`updatePyFileinfo()` 按文件 mtime 变化给 `pyMC` +1。
- 展示唯一入口 `app.ui.common.getAppVerInfo()`，模块级 `_APP_VER_CACHE` 每次脚本重跑只刷新一次；新增展示位不要再直接调 `getVerInfo()`。
- 展示 4 处：侧边栏、关于页、badge、README。当前主版本 `1.15`，完整版本 `1.15.<building>`；`CHANGELOG.md` 标题格式 `### 版本 1.15.<building> (YYYY-MM-DD)`。
- CHANGELOG 当前最新 `1.15.5134`（2026-12-17）；README badge 已同步为 `1.15.5134`。更新 CHANGELOG 必须用项目 skill `.codebuddy/skills/changelog-updater/`：版本取 `APP_VERSION + SUM(pyMC)`，由 `scripts/next_version.py` 计算，文案通俗面向使用者，六类标签固定。`get_update_content()` 只扫前 30 行，新条目必须放在前 30 行内。

## 首页统计徽章
- `displayVisitCounter_static()`（`@st.fragment`）渲染访问次数与在线人数两个徽章。
- 在线口径：登录置 `activeUser=1`，只有登出才置 0；刷新/关页面不清零，人数会偏高。考试模式登录要求 `activeUser=0`。

## 数据库约定
- 业务连接统一 `app.db.session()`；命令行工具（`db_tool.py`）直接用 `mysql_pool.get_connection()`，避免裸 Python 访问 `st.session_state`。MCP 用 `.mcp.json`，备份 CLI 可用 `.mysql.cnf`。不要记录或提交明文密码。
- 主要表：`users`、`users_face_data`、`aikeys`、`verinfo`、`keyactionlog`、`login_rec`、`questions`、`commquestions`、`morepractise`、`favques`、`studyinfo`、`trainingresult`、`questionaff`、`stations`、`setup_<站名>`/`setup_默认`、`examidd`、`examresult`、动态 `exam_*`/`exam_final_*`、`user_ability_profile`、`package_info`、`练习评测样本`、规章表。2026-12-18 已删除 `hf_cn_city` 表和 `stations.location_id` 列，代码与数据库均无引用；天气/热力图相关依赖与模块一并移除。
- `verinfo` 双重用途：版本/building 统计与杂项状态，故 `SUM(pyMC)` 含这些计数。
- 多处运行时自动迁移/补列（如 questions.py 的 `_ensure_question_doubt_column()`）。新题默认 `未审核`，组卷只取 `已审核`。
- `questions`/`commquestions` 有 `doubtFlag TINYINT(1)`（AI 盲测存疑标记，默认 0）+ 索引 `idx_doubtFlag`；存疑题保持 `auditStatus='已审核'`，正常参与出题，同时进入审核复核列表。审核通过/保存时清 0。详见 `mem:local_rag`。设置参数 `RAG检索背景材料` 存在 setup_默认 + 5 个站室表（2026-12-14 起 param=1 默认打开）。
- 用户编码为整数，时间多为 INT 秒级时间戳，时区 UTC+8。值一律 `%s` 参数绑定；表名/列名仍 f-string 拼接但须先校验并反引号包裹。
- 题库 `questions`/`commquestions` 等表 `qAnswer`：单选/多选为 **0-based 选项下标**（多选分号分隔如 `0;2`，`2`=选项 C），判断题 `0`/`1`，填空题为文本；展示用 `chr(65+int(i))`（见 `etest.py` 答题区、`getStandardAnswer`、`regUI.py` 的 `_fmt_answer`），不是 1-based 序号。改答案/写解析前先按此解读，勿误判（曾把 `2` 误当第 2 个选项）。
- 培训看板口径：`studyinfo` 无站室字段，按 `JOIN users` 取用户当前 `StationCN`，只记题目首次学习且重练不刷新 `startTime`；`trainingresult` 每次练习交卷一条（含 `StationCN`/`examDate`/分数/合格标记，按 `trainingID + userName` 去重），看板练习场次/合格率/明细直接查它，不依赖 `studyinfo.startTime`。老题重练时「近30天学习记录」仍可能为 0，但「练习场次」正常。

## 运行与验证
- 启动：`streamlit run etest.py --server.port 8501`（测试实例常用 8502）。
- 备份/恢复：`python -X utf8 db_tool.py backup` / `python -X utf8 db_tool.py restore <时间戳>`。
- 校验脚本：旧文档提到 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py`，当前仓库不存在，不能依赖。最低限度用 `python -X utf8 -m py_compile etest.py` 与 `python -X utf8 -c "import etest"`。
- 本地知识库服务（项目根启动）：`python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`，`GET /health` 看索引状态；建索引用 CLI `python -m local_rag.tools.build_index`（`--status`/`--rebuild <目录|缩写>`/`--reset`），HTTP `POST /v1/reindex` 也可用但会全量重建。程序在项目 `local_rag/` 内，运行中外部 CLI 重建须重启服务。详见 `mem:local_rag`。
- 前端交互：用户明确要求**不用 Playwright 浏览器测试**。优先按 Streamlit 官方 skill 的 `references/testing.md` 用 agent API（`POST /_stcore/agent/interact`）或 `st.testing.v1.AppTest` 驱动；纯逻辑用 Python 脚本验证。测试账号：11255 朱红曼 / 总控室 / 密码 1234。

## 注意事项
- Windows 能跑不代表 Linux 正常：`questionAff`/`questionaff` 大小写混用仍需留意。
- 页面刷新会登出（依赖 session_state，仅登录态有 8 小时 token 兜底）。备份文件是加密压缩 `.sql.enc`，不能当普通 SQL 查看；它与同名 `.sha256` 校验文件已纳入 Git 追踪。
- 作答路径对性能敏感：避免在答题 fragment 内新增 SQL/文件 IO。
- `dlib/*.dat` 与 `dlib/*.whl` 已取消追踪，本地保留。
- `.serena/`（含 `project.yml` 与 `memories/`）随代码版本化；`.serena/.gitignore` 排除 `cache/` 与 `project.local.yml`。结构/约定变更后更新本文件再 push。
