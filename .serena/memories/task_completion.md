# 任务完成检查

- 无 pytest/unittest/CI/lint/format 强制配置。`Test/` 下 5 个 `_test_*.py` 是手工场景脚本（无 `def test_`），不是自动化测试。
- 旧文档提到的 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py` 当前仓库中不存在，不能作为完成条件。
- 改动后最低验证：`python -X utf8 -c "import etest"`；或 `python -X utf8 -m py_compile etest.py`；本地 `streamlit run etest.py` 冒烟。改 Streamlit 代码前先按官方 skill 读对应 reference（`mem:conventions`）。
- 涉及组卷/答题时运行 `Test/` 下场景脚本；涉及备份时用 `python -X utf8 db_tool.py backup`，看到 `备份完成：...sql.enc（xxx KB）` 即成功；恢复无需密码，需 `.fernet.key`，可用临时库核对表/行数后清理，详见 `mem:crypto`。
- 涉及本地模型：确认登录时探活、请求体含 `chat_template_kwargs.enable_thinking=false` 与 `max_tokens=1024`、本地短提示词生效；解析失败先看 `D:/Local_LLM/last_raw.txt`。详见 `mem:local_llm`。
- 涉及练习解析/盲测存疑：用 Python 脚本验证逻辑（建临时题 → 验 `save_doubt_analysis` 的 doubtFlag/文案/不改审核状态 → 验审核筛选闭环 → 删临时题），**不用 Playwright**；本地知识库服务端 `GET /health` 与 `POST /v1/search` 实测；改索引/检索逻辑后用 `python -m py_compile` 校验并查来源分布；详见 `mem:local_rag`。
- 涉及解析三步校验（`verify_basis_quotes`/`verify_numbers`/`verify_option_analysis`）：用 Python 脚本喂对抗样本（编造引用号/编造数值/basis_idx 越界/判断题无选项），确认硬失败被抓、warning 不判失败、无标注不误伤；渲染层验新旧格式回退；AST 通过即止。`_structCheck` 已纳入 `etest.py` 存疑判定（`not answerOk or not basisOk or not numberOk or not structOk`），改存疑逻辑时两处（ragHit+manualExists 分支、needDoubt 分支）都要同步。
- 涉及检索改进（选项补充召回/父表归并/候选池补齐/二次检索/章节权重/重排指令）后的验证：先只读诊断（`/v1/search` 带 `debug=true` 统计 dense/bm25/rrf/pool/final 各阶段正确证据覆盖，判断瓶颈在召回还是重排），再用 `eval_answer_consistency.py` 同批 47 题（`Test/rag_evals/data/test_北京站_50.jsonl`）或随机 100 题（`test_北京站_100.jsonl`）复测；核心指标 Hit@8 + 一致率，MRR 仅参考。结果文件在 `Test/rag_evals/results/`（.gitignore 不入库）。
- 涉及知识缺口 `knowledge_gaps` 或问答留痕 `qa_log`：脚本建临时记录 → 验去重（精确+bigram 相似合并）、source 隔离、编辑后导出 md（不带题干/空章节归未分类）、查重删除 → 删临时数据；管理页用 `st.testing.v1.AppTest` 验渲染，不用 Playwright。
- 提交前 `git status` 确认：`mysql_pool.py`、`.key.salt`、`.fernet.key`、`.mysql.cnf`、`ID_Photos/`、`ExamResult/` 等敏感/生成文件未被提交；`DB/MySQL_Backup/*.sql.enc` 与 `.sha256` 可随发布提交。
- 版本徽章由 `gen_badges.py` 生成，随发布更新；发布前同步 `CHANGELOG.md` 与 README badge。版本由 `scripts/next_version.py` 计算；`app/services/` 改动可能需要手工补 `verinfo`（用户已永久授权）。
- 详细运行口径见 `mem:suggested_commands`，项目结构见 `mem:project-overview`，加密标准见 `mem:crypto`。
