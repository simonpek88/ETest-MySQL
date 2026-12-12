# ETest-MySQL 项目概览

> 本文件随代码一起版本化（`.serena/memories/`）。结构或约定变更后必须同步更新再 push，其他电脑 clone/pull 后即可获得最新项目认知。
> 最近一次全面核对：2026-12-13（拆分重构后）。

## 用途
调控中心安全生产业务考培系统（E-Test）。Streamlit Web 应用，提供账号/人脸登录、考试、普通与智能练习、题库管理与审核、错题/关注题集、规章学习、A.I. 出题与解析、学习画像、排行/证书徽章、培训看板、系统管理、数据库备份、知识库 Q&A。
- `etest.py`：入口（1266 行 / 38 个顶层函数），只保留主脚本、`ROUTES` 路由表、答题簇（考试作答、判分、交卷）与 4 个 `page_*` 路由目标。
- `README.md`：对外说明；`Handout.md`：答题流程改造交接文档（含行号与踩坑清单）。

## 技术栈
Python 3.11+ / Streamlit 1.68；`streamlit_antd_components`（侧边栏菜单/分段控件）、`streamlit_extras`、`streamlit_folium`、`streamlit-nivo`、`streamlit_javascript`、`streamlit_vis_timeline`、`streamlit-pdf`（固定 1.0.8）、folium / pydeck、PyMySQL + dbutils 连接池、openai / dashscope / requests（A.I.）、pycryptodome（AES）、face_recognition / dlib / opencv（人脸）、python-docx / openpyxl / pandas / xlsxwriter、plotly、pybadges。依赖见 `requirements.txt`。

## 代码结构（2026-12 拆分后）

### 入口与基础设施
- `etest.py`（1266 行）：登录门禁（8 小时 localStorage token）→ 侧边栏 `sac.menu` → `ROUTES`（L1225 起）映射到页面函数。答题簇为最后未拆的大块：`exam`、`renderExamArea`、`submit_dialog`、`calcScore`、`updateAnswer`、`flushPendingAnswer`、各类 `update*Answer` 回调、倒计时与缓存辅助。作答先写内存缓存，切题/交卷才由 `flushPendingAnswer` → `updateAnswer` 落库。
- `app/config.py`：应用名/版本常量（`APPNAME_CN` / `APPNAME_EN='E-Test'` / `APP_VERSION='1.0'`）、评分 `EMOJI`、登录令牌 `LOGIN_TOKEN_KEY` / `LOGIN_TOKEN_TTL=8h`。修改 `LOGIN_TOKEN_KEY` 会使已登录浏览器令牌失效。
- `app/paths.py`：资源路径单一来源（`ROOT` 为 app/ 的上一层）。静态：`IMAGES`、`CERT_IMAGES`、`COMPONENTS`、`FONTS`、`DLIB_DIR`、`DEMO`；数据：`ID_PHOTOS`、`INPUT_QUES`、`QUES_DOC`、`QUES_REFER`、`EXAM_RESULT`、`BACKUP_DIR`；根文件：`README_FILE`、`CHANGELOG_FILE`、`LICENSE_FILE`；敏感：`SALT_FILE`（`.key.salt`）、`MYSQL_CNF`。`ensure_dir()` 写目录前调用。
- `app/state.py`：所有 `st.session_state` 键名的唯一来源，类 `K` 的属性名与键值一致。新增会话状态先在此登记，再用 `K.<name>` 引用。含 `db_conn`（会话级连接）、答题缓存、登录令牌、人脸、审核、备份等键。
- `app/db.py`：`session()` 返回 `(conn, cur)`。连接挂在会话 state 跨 rerun 复用，游标每次新建；`_alive()` 每 5 秒节流 `ping(reconnect=True)` 自愈；非 Streamlit 环境（CLI）退化为每次新建连接。`close_session()` 登出归还连接。改造前模块级 `cur2`/`cur3` 单例游标曾导致串包。

### app/ui/ 页面模块（2026-12 从 etest.py 拆出）
| 文件 | 行数/函数数 | 职责 |
|---|---|---|
| `common.py` | 303 / 24 | localStorage 读写、登录令牌编解码、表名校验、天气、访问计数徽章、时钟、表格高亮、关于/版本展示、`getAppVerInfo`、答题控件状态清理 |
| `login.py` | 423 / 10 | token 恢复、登录/登出、人脸录入与比对、用户画像、密码校验 `verifyUserPW` |
| `query.py` | 423 / 8 | 信息查询、用户状态管理、答题记录/成绩查询 |
| `demo.py` | 426 / 12 | A.I. 判题演示、练习评测演示、知识库 Q&A（RAG） |
| `questions.py` | 681 / 11 | 题库录入（Word/AI）、试题修改与审核、章节权重 |
| `account.py` | 233 / 5 | 用户编码查询、改密、重置密码、加密 |
| `settings.py` | 810 / 24 | 参数设置、数据录入、站室/用户管理、AI 模型配置、数据库运维与备份 |
| `study.py` | 809 / 15 | 学习信息、热力图、排行、证书、徽章、错题集、画像展示 |
| `training.py` | 729 / 12 | 一键练习、推荐题单、专项练习、组卷、培训看板 |

`etest.py` 中的 `page_home` / `page_reg_learn` / `page_reg_admin` / `page_exam` 是 `ROUTES` 的落点，留在入口文件。

### app/services/ 与 app/audit.py
- `export.py`（446 行 / 5 函数）：考试成绩 Excel、题库 Word、答题记录 Excel 导出。
- `ai_judge.py`（575 行 / 20 函数）：A.I. JSON 判分/解析簇。对外 `*_Json_AI`、`is_answer_consistent`、题目解析持久化；内部以 `_callAIModelJson` 为核心。复用 commFunc 的 SQL helper 与 `_toText` 等共享 helper。
- `ability_profile.py`（311 行 / 8 函数）：用户能力画像簇（规范化、渲染、持久化、读取）。复用 commFunc 共享 helper 与 SQL helper。`ai_judge` 从本模块导入 `_normalizeInsightItems`。
- `app/audit.py`（26 行 / 1 函数）：`updateKeyAction` 关键操作日志写入 `keyactionlog`。

### 根目录模块
- `commFunc.py`（941 行 / 35 函数）：AES 加解密与密钥（`pad`/`unpad`/`bytes_to_key`/`encrypt`/`decrypt`/`getEncryptKeys`/`getUserEDKeys`/`gen_jwt`）、A.I. 出题调用、组卷/自适应组卷（`GenerExam`/`GenerAdaptiveExam`/`allocateChapterQuota`）、动态考试表 `CreateExamTable`、`updatePyFileinfo`、SQL helper `execute_sql`/`execute_sql_and_commit`/`getParam`、跨模块共享 helper `_toText`/`_toNumber`/`_clamp`/`_normalizeEnum`。2026-12 清理 10 个无调用者的旧 AI 函数，判分簇迁 `ai_judge.py`，画像簇迁 `ability_profile.py`。**不要再把业务簇往此文件堆。**
- `commModules.py`（244 行 / 6 函数）：`getVerInfo`、表清理/去重、题目规范化、站室列表、`get_update_content`。
- `regFunc.py`（672 行）/ `regUI.py`（505 行）：独立规章学习模块（Word 抽取、约 6000 字分片/200 字重叠、A.I. 抽知识点与出题、审核、CRUD、练习），自动建表 `reg_category`/`regulations`/`reg_points`/`reg_questions`。两模块通过参数接收 `conn, cur`，自身不建立连接。
- `face_login.py`（281 行）：摄像头/WebRTC 人脸比对登录与录入，照片 SHA256 去重，写 `users_face_data`。
- `project_rag.py`（325 行）：知识库 RAG（`text-embedding-v4` 向量 + numpy 余弦检索 + `qwen-max` 生成），语料来自 `README.md`/`CHANGELOG.md`/`requirements.txt`/`Demo/智能练习.txt`，产物 `Demo/rag_chunks.json`、`Demo/rag_vectors.npy`，离线兜底 `Demo/project_qa_kb.json`。
- `mysql_pool.py`（24 行，已被 `.gitignore` 忽略但历史曾跟踪）：PooledDB 连接池 `get_connection()`，本机 MySQL 端口 3001，库 `etest-mysql`，`init_command` 固定 UTC+8，autocommit。**账号密码硬编码在文件内，勿提交明文。**
- `db_tool.py`（399 行）：备份/恢复 CLI（`init`/`backup`/`restore`），mysqldump → gzip → AES-256-CBC，输出 `DB/MySQL_Backup/*.sql.enc`。2026-12 起连接改走 `app.db.session()`；恢复密码取 `aikeys.bskey`（由 `.key.salt` 主密钥解密）。命令行运行时会有 Streamlit 的 `missing ScriptRunContext` / `Session state does not function` 警告，**可忽略**。
- `gen_badges.py`（117 行）：pybadges 生成 SVG 徽章到 `Images/badges/`（已忽略），用 `package_info` 表去重，附带 GitHub commit 徽章。
- `gd_weather.py`（122 行）：首页高德实时天气（在用）；`hf_weather.py`（384 行）未被引用，备用。

### 资源与测试目录
- `MyComponentsScript/*.txt`：嵌入 Streamlit 的 HTML 片段（时钟 `Clock-Number.txt`/`Clock-Small.txt`、倒计时 `Countdown-Circle.txt`/`Countdown-NoFlip.txt`/`FlipNumber.txt`、发光文字 `glowintext.txt`）。**注意**：`Clock-Big-Circle.txt` 引用的 `./css/circle-style.css` 与实际目录 `CSS/` 大小写/路径不一致（Linux 会出问题）。
- 其他目录：`Audio/`、`DB/MySQL_Backup/`（加密备份）、`Demo/`（架构图、使用手册 docx/pdf、RAG 语料）、`dlib/`（模型与 whl 已不追踪）、`ExamResult/`、`Fonts/`、`ID_Photos/`、`Images/`、`InputQues/`、`QuesDoc/`、`QuesRefer/`、`Test/`。
- `Test/`：`_test_alloc.py`（章节权重分配单测+压测，用 AST 从源码提取 `_safeChapterRatio` 等）、`_test_gener*.py`（端到端出卷场景，import `GenerExam` 等）。
- `.agents/skills/developing-with-streamlit`：空目录（预留）。`.codebuddy/`、`.streamlit/`、`.playwright-mcp`：本机运行时缓存，已忽略。

## 版本号机制
- 常量在 `app/config.py`。`building` = `commModules.getVerInfo()` 的 `SUM(pyMC) FROM verinfo`（每个 py 文件被改动次数）+ `MAX(pyLM)`（更新时间）+ `likeCM`（评分）。`commFunc.updatePyFileinfo()` 按文件 mtime 变化给 `pyMC` +1，因此改一个 `.py` 文件 building +1。
- **取数唯一入口 `app.ui.common.getAppVerInfo()`**：模块级 `_APP_VER_CACHE` 在每次脚本重跑内只做一次 `updatePyFileinfo()` + `getVerInfo()` 并缓存，侧边栏、主页、关于页、badge、README 全部复用。2026-12-12 修过「侧边栏与主页 building 差 1」；新增展示位不要再直接调 `getVerInfo()`。
- 展示 4 处：侧边栏 `Ver.1.0.<building>`、关于页 `软件版本: 1.0 building <building>`（`displayAppInfo_static` 与 `displayAppInfo`）、badge 与 README 的 `![E-Test ver]`（`gen_badge`/`aboutReadme` 自动重写）。
- `CHANGELOG.md` 标题格式 `### 版本 1.0.<building> (YYYY-MM-DD)`。注意：**当前 CHANGELOG 与 README badge 停留在 `1.0.5034`，落后于实际提交（已到 `1.0.5042`）**。下一轮版本维护时需补齐 5035/5042 等条目。`get_update_content()` 只扫前 30 行，取第一条 `- `（类型）和 `  - `（内容）渲染到关于页，新条目必须放在前 30 行内。

## 首页统计徽章
- `displayVisitCounter_static()`（`@st.fragment`，common.py L101）渲染两个并排徽章（缩放 1.3）：左「访问次数」= `verinfo.pyLM where pyFile='visitcounter'`（每次登录 +1），右「在线人数」= `SELECT COUNT(*) FROM users WHERE activeUser = 1`。
- 在线口径：登录置 `activeUser=1`，只有点「登出」走 `logout()` 才置 0；刷新/关页面/断网不清零，人数会偏高，管理员可用「重置所有用户状态」清零。考试模式登录要求 `activeUser = 0`。
- 旧动画版 `displayVisitCounter()`（FlipNumber 模板）仍在 common.py，主页已注释未用。

## 数据库约定
- 业务连接统一 `app.db.session()`（底层 `mysql_pool.py`）；`db_tool.py` 也改走此入口。MCP 用 `.mcp.json`，备份 CLI 可用 `.mysql.cnf`。**不要记录或提交明文密码。**
- 主要表：`users`、`users_face_data`、`aikeys`、`verinfo`、`keyactionlog`、`login_rec`、`questions`、`commquestions`、`morepractise`、`favques`、`studyinfo`、`questionaff`、`stations`、`setup_<站名>`/`setup_默认`、`examidd`、`examresult`、动态 `exam_*`/`exam_final_*`、`user_ability_profile`、`package_info`、`练习评测样本`、`hf_cn_city`、规章表。
- `verinfo` 双重用途：版本/building 统计（每 py 文件一行）与杂项状态（`visitcounter`、`chapterChosenType`、`thumbs-up-stars` 等），故 `SUM(pyMC)` 含这些计数。
- 多处运行时自动迁移/补列（审核列、能力画像表、规章表）。新题默认 `未审核`，组卷只取 `auditStatus='已审核'`。
- 用户编码为整数语义，时间多为 INT 秒级时间戳，时区 UTC+8。**值一律 `%s` 参数绑定**（`execute_sql`/`execute_sql_and_commit` 第三参数），表名/列名仍 f-string 拼接；动态表名先经 `is_valid_table_name`/`quote_identifier` 校验。`.git/check_sql.py` 静态校验占位符与实参数量。
- 培训看板口径：`studyinfo` 无站室字段，站室靠 `JOIN users` 取**用户当前** `StationCN`（记录不随练习时站室留存）；上方指标按站室+时间范围过滤，下方「员工培训概览」表只按站室过滤，时间口径不一致（2026-12-13 用户确认暂不修改）。`morepractise` 无时间字段，错题类指标无法按时间过滤。

## 运行与验证
- 启动：`streamlit run etest.py --server.port 8501`（测试实例常用 8502）。日志放 `.codebuddy/s*.log`（已忽略）。
- 校验脚本（位于 `.git/`，不入库，可从备份或历史恢复）：
  - `.git/check.py`：所有模块实际 import、未用导入、函数内未解析名。当前 `RESULT: PASS`，仅剩两处既有闭包误报（`addRows`、`submit_project_qa`）。
  - `.git/check_sql.py`：SQL `%s` 占位符与实参数量匹配。当前 0 处问题。
  - `.git/verify_move.py <基准备份> <目标模块...>`：搬迁函数逐行等价（允许新增 `session()` 行）。
  - `.git/calltest.py`：导入全部模块、解析 import 符号、调用纯函数。
- 命令统一加 `-X utf8`（中文路径）。最低限度：`python -X utf8 .git\check.py`、`python -X utf8 .git\check_sql.py`、`python -X utf8 -m py_compile etest.py`。涉及组卷/答题跑 `Test/` 下脚本。
- 前端交互用 Playwright MCP 观察 `[data-stale="true"]` 判断整页重跑还是 fragment 局部重绘。测试账号：11255 朱红曼 / 总控室 / 密码 1234。
- 备份 CLI 手工验证命令输出 `备份完成：...sql.enc（xxx KB）` 即成功；其中的 Streamlit 警告可忽略。

## 注意事项
- Windows 能跑不代表 Linux 正常：`questionAff`/`questionaff` 大小写混用；`Clock-Big-Circle.txt` 的 CSS 路径与实际 `CSS/` 目录不一致。
- 页面刷新会登出（依赖 `st.session_state`，仅登录态有 8 小时 token 兜底）。备份文件是加密压缩 `.sql.enc`，不能当普通 SQL 查看。
- 作答路径对性能敏感：避免在答题 fragment 内新增 SQL/文件 IO，否则重新引入统计滞后与闪烁。
- `dlib/*.dat` 与 `dlib/*.whl` 已取消追踪（本地文件保留），体积大不入库；`.gitignore` 已加规则。
- `.serena/`（含 `project.yml` 与 `memories/`）随代码版本化，`.serena/.gitignore` 继续排除 `cache/` 与 `project.local.yml`。每次结构/约定变更后更新本文件再 push。
