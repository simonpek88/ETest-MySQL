# 代码约定

- 文件头 `# coding utf-8`（个别 `# -*- coding: utf-8 -*-`）；注释/文档字符串中文为主。CSpell 字典 `CSC-Project-CustomDict.txt` / `CSC-Common-CustomDict.txt` 随 Git 跟踪；全大写缩写忽略、忽略正则头等 IDE 设置放各机 `.vscode/settings.json`（本机文件，不入库，换机自行配置）。
- 命名统一 camelCase（用户明确偏好）：变量、函数用驼峰（`getVerInfo`、`GenerExam`、`execute_sql` 例外保留旧名）。代码审查/静态分析中命名规则视为例外：Ruff 不启用 N 规则；SonarQube 的 S117（局部变量/参数命名）不计入阻塞，新代码按项目现状用驼峰。
- DB 访问：业务统一 `app.db.session()`（每 Streamlit 会话一条连接存 `st.session_state[K.db_conn]`，跨 rerun 复用，游标每次新建）；CLI 工具（`db_tool.py`）直接用 `mysql_pool.get_connection()`，不要在裸 Python 进程里访问 `st.session_state`。不要恢复模块级 `cur2`/`cur3` 单例游标。
- SQL 参数：值一律 `%s` 绑定（`execute_sql` / `execute_sql_and_commit` 第三参数）；表名/列名用 `quote_identifier()` 反引号包裹；动态表名先 `is_valid_table_name` 校验。
- 题库 `qAnswer` 编码：单选/多选存 **0-based 选项下标**（多选分号分隔，如 `0;2`），`2` 即选项 C；展示时 `chr(65+int(i))`，判分按数字下标比对，不是第几个选项的 1-based 序号。判断题存 `0`/`1`。填空题为文本，`commFunc.answers_equal()` 做 NFKC/空格/分号/标点规范化后匹配，不用 AI。改题库答案前先按此解读，勿误判。
- SQL helper 在 `commFunc.py`：`execute_sql` / `execute_sql_and_commit`；业务簇不要继续堆回该文件，优先放 `app/services/` 或 `app/ui/`。
- 加密标准见 `mem:crypto`：aikeys 用 Fernet（`.fernet.key`），用户密码用 Argon2id 哈希，备份用 `.fernet.key` 派生子密钥；不要再引 AES 可逆密码、`getUserEDKeys()`、`aikeys.bskey`、备份密码或 `db_tool.py init`。`.mysql.cnf` / `mysql_pool.py` / `.key.salt` / `.fernet.key` 仍不提交。
- AI 结构化输出统一 `*Json_AI` + `extractJsonObject` → Markdown；判分/评测/画像在 `app/services/ai_judge.py` 与 `app/services/ability_profile.py`，出题调用仍在 `commFunc.py`。练习解析的盲测 prompt（`AI_ANALYSIS_BLIND_PROMPT`）、选项映射、存疑入库也在 `ai_judge.py`。本地模型有专用短提示词，见 `mem:local_llm`。
- 练习解析本地知识库：项目侧只经 `app/services/rag_client.py` 的 `retrieve_context()` 走 HTTP 调本地知识库服务（127.0.0.1:8765），服务不可用时降级为无背景解析；不要在 etest.py 内直接读文献或引本地模型。练习解析传当前站室 `source` + `mode=rank`，公共题库传空走默认；企业知识库全开放不传。开 RAG 即盲测（不给标准答案），以代码 `is_answer_consistent` 判定；不一致写 `save_doubt_analysis()` 置 doubtFlag，不改审核状态。详见 `mem:local_rag`。
- 绝对路径禁令：Git 跟踪文件不得含机器绝对路径；资源路径统一从 `app/paths.py` 的 `ROOT` 派生，提示文字用「本地知识库服务」等通用说法而非具体路径。例外：用户明确要求的本机脚本 `D:\Local_LLM\start_local_llm.bat` 不入库；`mem:local_llm` 中记录的 D 盘路径仅作为本地运行口径。
- 跨机路径口径：随 Git 同步的记忆/规则不写死机器专属路径或本机配置状态；`D:\Local_RAG`、`D:\Local_LLM` 两台电脑目录一致，可直接写；其他可能因机器不同的路径按本机实际（必要时用占位符注明）。本机差异只放非跟踪文件（`.mcp.json`、`.vscode/`、`.streamlit/`、`.claude/`、`mysql_pool.py`、`.mysql.cnf`、`.fernet.key`、本机启动脚本/junction）与 CodeBuddy 本机记忆（不随 Git 同步）。
- 人脸照片目录 `ID_Photos/`（gitignore），路径统一从 `app.paths` 取。
- Streamlit fragment 只写自身内部创建的元素，不写外部 `st.empty()` 占位，否则 `StreamlitInvalidLayoutContextError`。
- 会话键统一在 `app/state.py` 的 `K` 中登记，再用 `K.<name>` 引用；路径统一用 `app/paths.py` 常量。
- 版本号展示统一 `app.ui.common.getAppVerInfo()`，带 `_APP_VER_CACHE`，避免侧边栏/主页 building 差 1；主版本 `1.15`，CHANGELOG/README 徽章格式 `1.15.<building>`，`building = SUM(pyMC)`（`getVerInfo()` 第一个返回值，非三项相加）。CHANGELOG 更新必须用项目 skill `.codebuddy/skills/changelog-updater/`，版本由 `scripts/next_version.py` 计算，不得手工编造；该 skill 已随 Git 同步。用户已永久授权：版本脚本因 `pyMC` 未计入阻塞时，可直接更新计数（含为 `app/services/` 改动手工补 `verinfo` 行）。
- 练习交卷写 `trainingresult`，每次交卷一条（`trainingID + userName` 唯一）；`studyinfo` 仅记录首次学题覆盖，不因重练刷新 `startTime`。看板练习统计只查 `trainingresult`。
- Streamlit 官方 agent skill（v1.68，Apache-2.0）是本项目改 Streamlit 代码的标准参考：随 Git 同步的权威副本是 `.codebuddy/skills/streamlit-docs/`（81 文件，SKILL.md 约 40KB，`use_skill("streamlit-docs")` 加载）。`.claude/` 已被 `.gitignore` 忽略，其中 `skills/developing-with-streamlit/` 是各机本地的 SymbolicLink（指向本机 Streamlit 安装目录），台式机与笔记本的存在情况可能不同，不要写死成全局事实。`SKILL.md` 是路由索引，改代码前必须按其中「Reference routing table」读对应的 `references/<主题>.md` 全文。关键规则：`use_container_width` 已废弃用 `width=stretch/content`；session_state 集中初始化、widget `value` 与 `key` 不可同时传、key 在单次运行内唯一；测试优先 `references/testing.md` 的 agent API（`POST /_stcore/agent/interact`）或 `st.testing.v1.AppTest`，不用浏览器（用户明确要求不跑 Playwright）。新图表用 `st.echarts_chart`。
- Git push 失败时优先判断 VPN/代理节点异常，提示用户换节点，不要反复改 git 配置或代理设置。
