# 交接任务（2026-12-22 等保二级三项）

> 执行前先写步骤再动手；每完成一项在本文件勾选。

## 任务 1：核对审计日志覆盖度并补缺 ✅ 已完成

**调查结论**：`keyactionlog` 已覆盖成功登录、改密码/重置、权限变更、用户新增、试题导入/AI 出题、场次新建、参数更新、知识库设置、成绩下载等 21 处；`qa_log` 记知识库问答。缺口：登录失败、登出、题库增删改/移库、试卷导出、考试提交、数据库备份未记；审计记录无事件类型/结果/IP 字段；操作日志页仅需本人密码即可看全员日志（无角色校验）。项目自评文档 `Documents/等保说明及措施说明.md` 已自认部分缺口。

**执行步骤**：
1. 补记登录失败：`app/ui/login.py` 的失败分支（约 434/448 行）写 `updateKeyAction`。
2. 补记登出：`app/ui/login.py` 的 `logout()`（约 472-499 行）写 `updateKeyAction`。
3. 补记题库增删改/移库：`app/ui/questions.py` 的 720/745/756/797 行附近。
4. 补记试卷导出：`app/services/export.py` 的 Word 导出（158-357 行）。
5. 补记考试提交：`etest.py` 交卷逻辑（262/1221/1272 行附近）。
6. `updateKeyAction` 只记 `userAction` 文本，无独立类型/结果/IP 字段——本次不重构表结构，仍按现有格式追加文本（如「登录失败(原因:密码错误)」「登出」）。

**未做（本次范围外）**：加字段/防篡改/角色校验。

## 任务 2：起草上线前安全性测试报告框架 ✅ 已完成

**执行步骤**：
1. 新建 `Documents/上线前安全性测试报告.md`。
2. 填入 ZAP 2.17.1 基线扫描（0 告警）与 Schemathesis v4.36.5 两轮结果。
3. 每轮记录：测试时间、目标、工具版本、范围、用例数、发现、修复、复测结论。
4. 附截图/报告文件路径（`.schemathesis/reports/`）。
5. 结论写"符合上线前安全性测试要求"，注明第三方测评仍需另行委托。

## 任务 3：核对并实现会话超时退出 ✅ 已完成

**实际落地**（与上方计划略有调整）：
- `app/config.py` 新增 `SESSION_IDLE_TIMEOUT`，2026-12-22 用户最终定为 **180*60（3小时）**（初版 30 分钟，因担心考试中误退出而调长）。
- `app/state.py` 新增 `K.last_activity`。
- `app/ui/login.py` 新增 `check_session_timeout()`（超时调 `logout(timeout=True)`）、`touch_session()`；`logout()` 加 `timeout` 参数，超时时审计记"会话超时自动登出"；登录成功与 token 恢复均初始化 `last_activity`。
- `etest.py` 主脚本登录态恢复后调用 `check_session_timeout()`；`recordAnswer()`（所有答题回调的统一入口）调 `touch_session()` 避免持续答题被误判空闲。
- 未加"超时提示文案"（等保只要求自动退出，保持改动最小）；未启新 Streamlit 实例做 agent API 验证（涉及登录/数据库写入，留用户在 8501 实测）。


**现状**：无空闲超时自动登出。仅有 `LOGIN_TOKEN_TTL=8h` 绝对过期（`app/config.py:26` + `app/ui/common.py:49-70`，只在 token 恢复时检查）和考试时长倒计时（`etest.py:1121-1158`）。

**执行步骤**：
1. `app/state.py` 登录鉴权分组新增 `K.last_activity`。
2. `app/ui/login.py` 登录成功（约 268 行）与 token 恢复（约 69 行）初始化/刷新 `last_activity`。
3. 新增 `check_session_timeout()` 在 `app/state.py` 或 `app/ui/common.py`：比较 `time.time() - last_activity` 与阈值（会话超时 30 分钟），超时调用 `logout()`。
4. `etest.py:1299` 登录态恢复后、菜单渲染前调用检查。
5. 答题 fragment（`etest.py:1193-1277`）的回调里刷新 `last_activity`，避免持续答题被误判空闲。
6. 阈值写入 `app/config.py` 常量（如 `SESSION_IDLE_TIMEOUT = 30*60`），便于按站室调整。

## 任务 4：未开知识库背景检索时不要登记知识缺口 ✅ 已完成

**实际落地**：写入路径本就受 `useRAG` 保护无需改动；只修正误导文案。
- `app/services/ai_judge.py`：`render_option_analysis_markdown()` 新增 `use_rag=False` 参数；关 RAG 时显示"知识库材料未覆盖该考点；如需补充材料，请开启知识库背景检索后重新解析"，不再谎称已登记。
- `etest.py:907`：调用处传 `use_rag=useRAG`。
- 验证：lint 无错；逻辑测试关 RAG 不出现"已登记知识缺口"、开 RAG 正常出现。

**调查结论**：写入路径本身已受保护，`etest.py:880/882/891` 三分支全部以 `useRAG and` 开头，关 RAG 时 `upsert_gap` 不会执行。真正问题是误导性文案：`ai_judge.py:385-387` 只要 `missing_basis=true` 就显示"已登记知识缺口"，而关 RAG 时在线模型仍可能返回该字段。

**执行步骤**：
1. `app/services/ai_judge.py` 的 `render_option_analysis_markdown()` 增加 `use_rag=False` 参数。
2. `385-387` 改为：仅 `use_rag=True` 时显示"已登记知识缺口"，否则显示中性文案（如"材料未覆盖该考点"，不提登记）。
3. `etest.py:907` 调用处传入 `useRAG`。
4. 其它调用方若存在，检查是否需传参（默认 False 保持兼容）。
