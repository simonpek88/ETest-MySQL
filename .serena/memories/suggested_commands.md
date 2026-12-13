# 常用命令

Windows PowerShell / cmd，工作目录 = 项目根；中文路径建议加 `-X utf8`。

- 运行应用：`python -X utf8 -m streamlit run etest.py --server.port 8501`（默认端口见 `.streamlit/config.toml`，测试实例常用 8502）。
- 安装依赖：`pip install -r requirements.txt`。
- 初始化备份密码：`python -X utf8 db_tool.py init`（密码用主密钥加密后写入 `aikeys.bskey`）。
- 备份：`python -X utf8 db_tool.py backup`（mysqldump → gzip → AES，输出 `DB/MySQL_Backup/ETest-MySQL_Backup_<时间戳>.sql.enc`，完成会打印 KB 大小）。
- 恢复：`python -X utf8 db_tool.py restore <时间戳>`（会提示手工输入备份密码；旧版未压缩备份也可直接恢复）。
- 生成 README 徽章：`python -X utf8 gen_badges.py`。
- 本地 RAG 服务（项目外）：`D:\Local_RAG\start.bat` 启动（uvicorn 8765，首次约 5 秒预热加载模型）；`GET http://127.0.0.1:8765/health`（看 index_exists/chunks/dimension）；`POST http://127.0.0.1:8765/v1/reindex` 重建索引（文档换版后必做）；`POST /v1/search` body `{"question":...,"chapter":...,"top_k":8}`。详见 `mem:local_rag`。
- 最低语法校验：`python -X utf8 -m py_compile etest.py`；导入冒烟：`python -X utf8 -c "import etest"`。

注意：
- 本地 RAG 服务相关 Python 依赖装在 `D:\Local_RAG`（sentence-transformers/rank-bm25/jieba/fastapi 等），不在项目 requirements.txt；模型已下载，不要重复下载。
- 测试一律不用 Playwright：本地 RAG 逻辑用 Python 脚本（建临时题→验 doubtFlag/文案/审核闭环→删题），前端按 Streamlit skill 的 agent API 或 AppTest（见 `mem:conventions`）。
- 正常 CLI 备份不应出现 Streamlit `missing ScriptRunContext` / `Session state does not function` 警告；出现说明有代码经 `app.db.session()` 访问了 `st.session_state`，CLI 路径应直接 `mysql_pool.get_connection()`。
- 旧脚本 `DBBackup.ps1`、`restoredb.bat` 已不存在，勿再引用。
- 旧文档提到 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py`，当前仓库中不存在，不能依赖。
- MySQL：库 `etest-mysql`，端口 3001；`.mysql.cnf` / `mysql_pool.py` / `.key.salt` 含本机敏感信息，不入 git。
- `mysqldump`、`mysql` 需在 PATH 中。详见 `mem:project-overview`。
