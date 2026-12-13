# 代码约定

- 文件头 `# coding utf-8`（个别 `# -*- coding: utf-8 -*-`）；注释/文档字符串中文为主。CSpell 忽略正则头 + 自定义字典 `CSC-Project-CustomDict.txt` / `CSC-Common-CustomDict.txt`。
- 命名混合：旧代码 camelCase（`getVerInfo`、`GenerExam`），新代码 snake_case（`execute_sql`、`session`、`normalizeAbilityProfile`）。新增代码优先 snake_case。
- DB 访问：业务统一 `app.db.session()`（每 Streamlit 会话一条连接存 `st.session_state[K.db_conn]`，跨 rerun 复用，游标每次新建）；CLI 工具（`db_tool.py`）直接用 `mysql_pool.get_connection()`，不要在裸 Python 进程里访问 `st.session_state`。不要恢复模块级 `cur2`/`cur3` 单例游标。
- SQL 参数：值一律 `%s` 绑定（`execute_sql` / `execute_sql_and_commit` 第三参数）；表名/列名用 `quote_identifier()` 反引号包裹；动态表名先 `is_valid_table_name` 校验。
- SQL helper 在 `commFunc.py`：`execute_sql` / `execute_sql_and_commit`；业务簇不要继续堆回该文件，优先放 `app/services/` 或 `app/ui/`。
- AES：主密钥从 `.key.salt` 读取（`_read_master_key`）；用户密码走 `getUserEDKeys(userStr, "enc"/"dec")`；备份密码存 `aikeys.bskey`（由主密钥加密）。
- AI 结构化输出统一 `*Json_AI` + `extractJsonObject` → Markdown；判分/评测/画像在 `app/services/ai_judge.py` 与 `app/services/ability_profile.py`，出题调用仍在 `commFunc.py`。
- 人脸照片目录 `ID_Photos/`（gitignore），路径统一从 `app.paths` 取。
- Streamlit fragment 只写自身内部创建的元素，不写外部 `st.empty()` 占位，否则 `StreamlitInvalidLayoutContextError`。
- 会话键统一在 `app/state.py` 的 `K` 中登记，再用 `K.<name>` 引用；路径统一用 `app/paths.py` 常量。
- 版本号展示统一 `app.ui.common.getAppVerInfo()`，带 `_APP_VER_CACHE`，避免侧边栏/主页 building 差 1；主版本 `1.10`，CHANGELOG/README 徽章格式 `1.10.<building>`。
- 练习交卷写 `trainingresult`，每次交卷一条（`trainingID + userName` 唯一）；`studyinfo` 仅记录首次学题覆盖，不因重练刷新 `startTime`。看板练习统计只查 `trainingresult`。
