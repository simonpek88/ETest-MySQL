# E-Test 项目核心地图

安全生产业务学习考试系统（E-Test）。Streamlit 单页应用；MySQL `etest-mysql`（端口 3001）。

## 权威详细记忆
完整模块表、行数、路由、数据库约定与验证口径见 `mem:project-overview`。本文件只保留跨模块不变量和入口图。

## 入口与分层
- `etest.py`（1569 行）：登录门禁 → 侧边栏 `sac.menu` → `ROUTES` 映射页面；答题簇与 7 个 `page_*` 落点仍在此文件。练习解析区已接入本地 RAG + 盲测存疑 + 本地大模型可选。
- `app/config.py`：应用名/版本常量、评分 EMOJI、登录 token 键与 TTL。
- `app/paths.py`：所有资源路径单一来源；新增 `FERNET_KEY_FILE = ROOT/.fernet.key`，写目录前 `ensure_dir()`。
- `app/state.py`：`K` 类集中登记 `st.session_state` 键名（含 `local_llm_available`、`project_local_llm_messages`、`project_hy4_messages`、`project_ds_messages`）。
- `app/db.py`：`session()` 返回 `(conn, cur)`；每会话一条连接跨 rerun 复用，游标每次新建；非 Streamlit 环境退化为新建连接（CLI 工具应直接用 `mysql_pool.get_connection()`，不经过此入口）。禁止模块级共享游标。
- `app/audit.py`：`updateKeyAction()` 写 `keyactionlog`（依赖 session_state）；`logKeyAction(userName, userCName, stationCN, action)` 是底层函数，不依赖 session_state，供未登录场景（如登录失败）写审计。
- `app/ui/`：12 个页面模块（含从 demo 拆出的 `knowledge_qa.py`、`knowledge_gaps.py`、`rag_settings.py`）；`app/services/`：`export.py`、`ai_judge.py`、`ai_local.py`、`ai_http.py`、`crypto.py`、`ability_profile.py`、`rag_client.py`、`ai_mode.py`、`auto_audit.py`、`knowledge_gap.py`、`qa_log.py`。
- 根目录：`commFunc.py`（加密/AI 出题/组卷/SQL helper）、`commModules.py`（版本与题库维护）、`regFunc.py`/`regUI.py`（规章学习）、`face_login.py`、`project_rag.py`、`db_tool.py`、`gen_badges.py`、`mysql_pool.py`（本地配置，不入 git）。天气模块 `gd_weather.py` / `hf_weather.py` 与 `commFunc.gen_jwt()` 已于 2026-12-18 删除，不要恢复；一次性迁移脚本 `migrate_crypto.py` 已完成并删除。
- 项目 Skill：`.codebuddy/skills/` 下 `changelog-updater`、`streamlit-docs`、`rag-eval-workflow`（均已纳入 Git）。更新 CHANGELOG 必须先读 `changelog-updater/SKILL.md` 并按流程算版本，不得手工编造；RAG 评测按 `rag-eval-workflow/SKILL.md`。
- 项目规则：`.codebuddy/rules/项目约定.md`（手动 `@` 引用）、`.codebuddy/rules/push前更新记忆.md`（`alwaysApply: true` 自动生效，push 前更新 Serena 与 CodeBuddy 记忆）；`.gitignore` 已放行 `.codebuddy/rules/`。
- `local_rag/`：检索服务程序和发布索引 `data/` 随项目 Git 同步，`vectors.npy`、`chunks.json`、`table_parents.json` 使用 Git LFS；配置、模型和构建目录留本机 `D:\Local_RAG\`。`tools/set_aikey.py` 加密写入 `aikeys`（`--list` 只列 keyname）。**重建/重载索引由用户自己执行**，助手不跑 `--rebuild`/`--reload`。`Test/rag_evals/` 是 RAG 评测脚本目录。详见 `mem:local_rag`。
- 检索解析链路（2026-12-24 汇总，细节见 `mem:local_rag`）：`search.py` 含选项级补充召回 `options`/`option_recall`、候选池满额补齐 `_fill_rerank_pool`、父表归并 `_parent_merge_final`、Reranker 专用指令 `_build_rerank_instruction`（默认关闭，47 题复测净负面）；`rag_client.py` 含 `build_context` 统一实际引用与校验依据、`missing_targets_from_result`/`retrieve_supplement` 证据不足二次检索；`etest.py` 解析流程接二次检索并把 `_structCheck` 纳入存疑判定；`auto_audit.py` 多选题要求 Top 结果覆盖全部正确选项。当前线上参数：`chapter_weight: 0.1`、`option_recall: true`、`expand_table_parents: true`、`rerank_instruction: false`。

## 不变量
- 业务 DB 访问统一 `app.db.session()`；CLI 工具直接用 `mysql_pool.get_connection()`；值一律 `%s` 绑定；动态表名/列名先校验并反引号包裹。
- 加密标准见 `mem:crypto`：aikeys 用 Fernet（`.fernet.key`），用户密码用 Argon2id，备份用 `.fernet.key` 派生子密钥；`.mysql.cnf`、`mysql_pool.py`、`.key.salt`、`.fernet.key` 不提交。
- 版本号唯一入口 `app.ui.common.getAppVerInfo()`；主版本 `1.16`（`app/config.py` 的 `APP_VERSION`），完整版本 `1.16.<building>`；不要直接调 `getVerInfo()` 做展示。`updatePyFileinfo()` 只扫根目录 `.py`，`app/services/` 改动需手工补 `verinfo` 计数（用户已永久授权）。
- qOption 统一约定（2026-12-25）：分号 `;` 分隔、无字母前缀；选项文本内部的分号由 `commModules.normalize_q_option()` 在写入口替换为中文逗号；所有选项切分统一走 `rag_client.choice_options()`，绝不按逗号切；背景材料头带所属规程/表格名，`displayifyText()` 处理 `<br>` 与引用号显示转换。
- 练习交卷写 `trainingresult`（一次交卷一条，`trainingID + userName` 去重）；`studyinfo` 只记题目首次学习、重练不刷新时间。培训看板练习指标查 `trainingresult`，不要再用 `studyinfo.startTime` 推断近期练习。
- 填空/简答判卷由 `commFunc.answers_equal()` 按题库标准答案规范化匹配，不用大模型；详见 `mem:crypto`。
- 本地大模型仅练习解析 + 企业知识库问答可选，不进正式流程；详见 `mem:local_llm`。
- 知识库在线问答：`project_rag.local_rag_answer` 默认 `thinking=False`；2026-12-25 起 `knowledge_qa.py` 传入 `thinking=client_type == "hy4"`（Hy4 开启思考、DeepSeek/Qwen 关闭），空正文返回 `error=True` 提示重试。检查表类追问走 `retrieve_open_checklist`/`checklist_context` 专用上下文。详见 `mem:local_rag`。
- DB 连接失效兜底（2026-12-25）：`execute_sql_and_commit` 在 `autocommit=True` 下 `commit()` 遇连接已关闭（`read of closed file`）视为 SQL 已自动提交，丢弃会话缓存连接（`app.db.invalidate_session()`）不报错；非 autocommit 仍抛出。`etest.py` 与 `local_rag/app/main.py` 均调用 `_patchProactorConnReset()` 过滤 Windows asyncio WinError 10054 日志。
- 菜单：考试模式一级目录「考试」；练习模式一级目录「练习与培训」（含生成题库、题库练习、规章学习、职鉴理论学习、职鉴实操模拟、企业知识库）；不新增 Demo 菜单；旧「密码加密」入口已删除。
- 会话空闲超时：`app/config.py` 的 `SESSION_IDLE_TIMEOUT = 180*60`（3 小时，2026-12-22 用户定）；`K.last_activity` 记录最后活动时间，`check_session_timeout()` 在主脚本登录态恢复后检查、超时调 `logout(timeout=True)`；答题经 `recordAnswer()` 内 `touch_session()` 刷新活动时间，避免持续答题误判。等保二级身份鉴别要求，审计记「会话超时自动登出」。
- 审计补缺（2026-12-22 等保）：登录失败（密码/人脸/别处登录）、登出、题库增删改/移库、试卷导出、考试提交均已写 `keyactionlog`；缺口登记只在开 RAG 时（`etest.py` 的 `useRAG and` 保护），关 RAG 时逐项解析文案不再谎称已登记（`render_option_analysis_markdown(..., use_rag=useRAG)`）。上线前安全性测试报告在 `Documents/上线前安全性测试报告.md`。

## 其他记忆
- 权威详细项目结构：`mem:project-overview`
- 技术栈与依赖：`mem:tech_stack`
- 代码约定：`mem:conventions`
- 常用命令：`mem:suggested_commands`
- 完成检查：`mem:task_completion`
- 本地知识库多来源检索 + 盲测存疑质检：`mem:local_rag`
- 加密标准：`mem:crypto`
- 本地大模型：`mem:local_llm`
