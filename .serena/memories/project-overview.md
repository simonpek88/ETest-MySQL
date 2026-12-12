# ETest-MySQL 项目概览

## 用途
调控中心安全生产业务考培系统（E-Test）。Web 端提供账号与人脸登录、考试、普通/智能练习、题库管理与审核、错题/关注题集、规章学习、AI 出题与解析、学习画像、排行/证书徽章、培训看板、系统管理。入口 `etest.py`（Streamlit 单页应用，2026-12 拆分后约 1265 行，只保留主脚本/路由/答题簇），`README.md` 为对外说明，`Handout.md` 为答题流程改造的交接文档（含行号与踩坑清单）。

## 技术栈
Python 3.11+ + Streamlit 1.68；`streamlit_antd_components`（菜单/分段控件）、`streamlit_extras`、`streamlit_folium`、`streamlit-nivo`、`streamlit_javascript`、`streamlit_vis_timeline`、`streamlit-pdf`(固定 1.0.8)、folium/pydeck、PyMySQL + dbutils 连接池、openai/dashscope/requests（AI）、pycryptodome（AES）、face_recognition/dlib/opencv（人脸）、python-docx/openpyxl/pandas/xlsxwriter、plotly、pybadges。依赖见 `requirements.txt`。

## 版本号机制（2026-12 起）
- 常量集中在 `app/config.py`：`APPNAME_CN` / `APPNAME_EN = 'E-Test'` / `APP_VERSION = "1.0"`。
- `building` 沿用原算法：`commModules.getVerInfo()` 返回 `verinfo = SELECT SUM(pyMC) FROM verinfo`（即所有 py 文件被改动次数总和）、`verLM = MAX(pyLM)`（更新时间）、`likeCM`（评分）。`commFunc.updatePyFileinfo()` 在登录时按文件 mtime 变化给 `pyMC` 加 1，因此每改一个 `.py` 文件 building +1。
- **取数必须走 `app.ui.common.getAppVerInfo()`**（已随关于/版本簇从 etest.py 迁入，etest.py 从 common 导入）：内部用 common 的模块级 `_APP_VER_CACHE` 在每次脚本重跑内只做一次 `updatePyFileinfo()` + `getVerInfo()` 并缓存，侧边栏、主页、关于页、badge、README 全部复用它。2026-12-12 修复过「侧边栏与主页 building 差 1」：侧边栏先读、主页随后 `updatePyFileinfo()` 自增，同一次重跑出现两个数字；主页那次重复调用已删除。新增展示位时不要再直接调 `getVerInfo()`。
- 版本号展示 4 处，格式需保持一致：侧边栏 `Ver.1.0.<building>`（`st.caption`）、关于页 `软件版本: 1.0 building <building>`（`displayAppInfo_static` 与 HTML 模板 `displayAppInfo`）、badge 与 README 用 `1.0.<building>`（`gen_badge` / `aboutReadme` 自动重写 `README.md` 的 `![E-Test ver]`）。
- `CHANGELOG.md` 标题统一为 `### 版本 1.0.<building> (YYYY-MM-DD)`，`xxx` 与界面 building 对应；历史 0.4x 条目保留不改。`commModules.get_update_content()` 只扫前 30 行，取第一条 `- `（类型）与第一条 `  - `（内容）渲染到关于页，所以新条目必须放在文件前 30 行内。

## 首页统计徽章
- `displayVisitCounter_static()`（`@st.fragment`）渲染两个 pybadges 徽章并排、整体居中缩放 1.3：左「访  问  次  数」= `verinfo.pyLM where pyFile='visitcounter'`（每次登录 +1），右「在  线  人  数」= `SELECT COUNT(*) FROM users WHERE activeUser = 1`（2026-12-12 新增）。
- 在线口径与「用户状态 → 在线用户状态」一致：登录置 `activeUser=1`，只有点「登出」走 `logout()` 才置 0。刷新/直接关页面/断网不会清零，因此人数会偏高（曾出现 2 人在线实为 1 人 + 1 条残留）；管理员可用「重置所有用户状态」清零，考试模式登录还要求 `activeUser = 0`。
- 旧的动画版 `displayVisitCounter()`（FlipNumber 模板）仍在文件里但主页已注释未用。

## 核心文件
- `etest.py`：主入口（约 1265 行），保留主脚本/路由 `ROUTES`/答题簇；登录门禁（含 8 小时 token 持久化）→ 侧边栏 `sac.menu` 分发页面；大量逻辑依赖 `st.session_state`。答题区封装为 `renderExamArea()` fragment，作答先走内存缓存，切题/交卷由 `flushPendingAnswer` → `updateAnswer` 落库。组卷按章节权重分配（`commFunc.allocateChapterQuota`）。
- `app/config.py`：应用名/版本常量、会话键约定；`app/paths.py`：资源路径；`app/state.py`：session_state 键名；`app/db.py`：`session()` 每会话一条连接、游标每次新建，统一连接入口。
- `app/ui/`：页面模块，2026-12 从 etest.py 陆续拆出。`common.py`（通用组件/关于/版本）、`login.py`（登录/人脸/登出）、`query.py`（信息查询）、`demo.py`（演示页）、`questions.py`（题库录入/审核）、`account.py`（改密/重置）、`settings.py`（参数/数据录入/运维）、`study.py`（学习统计/画像/证书）、`training.py`（练习/组卷/看板）。`exam` 答题簇是最后未拆的大块。
- `app/services/export.py`：Excel/Word 导出；`app/audit.py`：`updateKeyAction` 操作日志。
- `commFunc.py`：公共能力——AES 加解密、AI 调用（DeepSeek/通义千问/Kimi，两级子模型）与判分、能力画像、组卷/自适应组卷、动态考试表、`updatePyFileinfo`、SQL helper。SQL 值绑定已改为 `%s` 参数化，表名/列名仍拼接。
- `commModules.py`：`getVerInfo`、表清理/去重、题目规范化、站室列表、`get_update_content`。
- `regFunc.py` / `regUI.py`：独立规章学习模块（Word 抽取、约 6000 字分片/200 字重叠、AI 抽知识点与出题、审核、CRUD、练习），自动建表 `reg_category/regulations/reg_points/reg_questions`。
- `face_login.py`：摄像头/WebRTC 人脸比对登录与录入，照片 SHA256 去重，写 `users_face_data`。
- `project_rag.py`：项目知识库 RAG（`text-embedding-v4` 向量 + numpy 余弦检索 + `qwen-max` 生成），语料来自 `README.md`/`CHANGELOG.md`/`requirements.txt`/`Demo/智能练习.txt`，产物 `Demo/rag_chunks.json`、`Demo/rag_vectors.npy`；另有离线兜底 `Demo/project_qa_kb.json`。
- `mysql_pool.py`：PooledDB 连接池（`get_connection()`），本机 MySQL，端口 3001，库 `etest-mysql`，`init_command` 固定 UTC+8，autocommit；账号密码硬编码在文件内（已在 `.gitignore` 声明但历史上已被跟踪，改动时注意别把明文提交进新仓库）。
- `db_tool.py`：备份/恢复 CLI（`init/backup/restore`），mysqldump → gzip → AES-256-CBC，输出 `DB/MySQL_Backup/*.sql.enc`，恢复密码取 `aikeys.bskey`（由本地 `.key.salt` 主密钥解密）。
- `gen_badges.py`：pybadges 生成 SVG 徽章到 `Images/badges/`（该目录被忽略），用 `package_info` 表去重，附带 GitHub commit 徽章。
- `gd_weather.py`：首页高德实时天气（主程序使用）；`hf_weather.py` 未被引用，备用。
- `html/`、`JS/`、`CSS/`、`MyComponentsScript/*.txt`：嵌入 Streamlit 的时钟/倒计时/发光文字 HTML 片段与静态资源。
- `Test/`：`_test_alloc.py`（章节权重分配单测+压测）、`_test_gener*.py`（端到端出卷场景）。`Demo/`：架构图 `etest.drawio`/`etest-tables.drawio`、使用手册 docx/pdf、RAG 语料。`.agents/skills/developing-with-streamlit`：仅空目录（预留）。

## 数据库约定
- 业务连接统一走 `app/db.py session()`（底层 `mysql_pool.py`）；备份 CLI 也改用 `app.db.session()`，用 `.mysql.cnf`；MCP 用 `.mcp.json`。**不要记录或提交明文密码。**
- 主要表：`users`、`users_face_data`、`aikeys`、`verinfo`、`keyactionlog`、`login_rec`、`questions`、`commquestions`、`morepractise`、`favques`、`studyinfo`、`questionaff`、`stations`、`setup_<站名>`/`setup_默认`、`examidd`、`examresult`、动态 `exam_*`/`exam_final_*`、`user_ability_profile`、`package_info`、`练习评测样本`、`hf_cn_city`、规章表。
- `verinfo` 表双重用途：既是版本/building 统计（每个 py 文件一行），也存杂项状态（`visitcounter`、`chapterChosenType`、`thumbs-up-stars` 等），所以 `SUM(pyMC)` 含这些计数。
- 多处运行时自动迁移/补列（审核列、能力画像表、规章表）。新题默认 `未审核`，组卷只取 `auditStatus='已审核'`。
- 用户编码为整数语义，时间多为 INT 秒级时间戳，时区固定 UTC+8。2026-12 起**值一律用 `%s` 参数绑定**（`execute_sql`/`execute_sql_and_commit` 第三参数），表名/列名仍 f-string 拼接；动态表名先经 `is_valid_table_name`/`quote_identifier` 校验。`.git/check_sql.py` 可静态校验占位符与实参数量。

## 运行与验证
- 启动：`streamlit run etest.py --server.port 8501`（本机另一实例常用 8502，日志落在 `.codebuddy/s*.log`，该目录与 `*.log` 已忽略）。
- 改完主文件最低限度校验：`python -X utf8 .git\check.py`（导入/未用导入/未解析名）、`python -X utf8 .git\check_sql.py`（SQL 占位符/参数匹配）、`python -m py_compile etest.py`；涉及组卷/答题的改动跑 `Test/` 下脚本。搬迁函数后可用 `.git\verify_move.py <基准备份> <目标模块...>` 校验逐行等价。含中文路径时用 `python -X utf8`。
- 前端交互问题用 Playwright MCP 观察 `[data-stale="true"]` 分布，可判断是整页重跑还是 fragment 局部重绘。

## 注意事项
- Windows 上可运行不代表 Linux 正常：`questionAff`/`questionaff` 大小写混用；`MyComponentsScript/Clock-Big-Circle.txt` 引用 `./css/circle-style.css` 而实际目录为 `CSS/`。
- 页面刷新会登出（依赖 `st.session_state`，仅登录态有 8 小时 token 兜底）；备份文件是加密压缩的 `.sql.enc`，不能当普通 SQL 查看。
- 作答路径对性能敏感：避免在答题 fragment 内新增 SQL/文件 IO，否则会重新引入统计滞后与闪烁问题。
- 培训看板统计口径：`studyinfo` 没有站室字段，站室靠 `JOIN users` 取用户当前 `StationCN`，所以「站室」按用户账号归属而不是练习时所在站；上方指标按站室+时间范围过滤，下方「员工培训概览」表只按站室过滤（时间口径不一致，2026-12-12 用户确认暂不修改）。`morepractise` 无时间字段，错题类指标无法按时间过滤。
- `.serena/`（含 `project.yml` 与 `memories/`）随代码一起版本化：每次改动结构/约定后同步更新本文件再 push，其他电脑 clone 后即可获得最新项目认知。校验脚本 `.git/check.py` / `.git/check_sql.py` / `.git/verify_move.py` 位于忽略目录，不会入库。
