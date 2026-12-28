# 本地大模型（llama-server.exe）

- 模型：`D:\Local_LLM\models\Qwen3.5-4B-Q4_K_M.gguf`，通过 WinGet 安装的 `llama-server.exe`（已在 PATH，无需 pip 包/Ollama）常驻服务，端口 **8766**。启动脚本只在用户本机 `D:\Local_LLM\start_local_llm.bat`，项目内不保留副本、不进 Git；脚本含 `-c 8192 -n 1536 -np 1 --n-gpu-layers 0`（有 NVIDIA 可把 `NGL` 改为 35）。目录两台电脑一致，模型与脚本不入 Git。
- 范围：仅练习解析可选 + 企业知识库的「知识库+本地大模型」问答；不出题、不审规章、不参与正式判分、不做能力画像。默认不开启、不写入任何 `setup_*` 表，只在用户当次会话主动选择时生效；默认模型仍由 `setup_*` 决定。
- 练习解析探活：登录成功时用 socket TCP 连接一次，结果存 `K.local_llm_available`，用于显示练习解析的本地模型选项。企业知识库选项始终可见，命中历史答案可直接显示，需要实时生成时再检查本地模型服务。
- `app/services/ai_local.py`：`get_local_config()`、`local_server_available()`、`strip_think()`；地址可用环境变量 `ETEST_LOCAL_LLM_URL` 覆盖，模型别名用 `ETEST_LOCAL_LLM_MODEL`。
- 请求：`app/services/ai_judge.py::_callAIModelJson()` 对本地模型用缓存客户端（`make_cached_openai_client`）、`chat_template_kwargs={"enable_thinking": false}` 关闭思考、`max_tokens=1024`、本地路径不重试。正文末尾 `/no_think` 对 Qwen3.5 模板无效（实测 content 为空、reasoning 占满 token），必须用 `chat_template_kwargs`。
- 本地解析提示词：`LOCAL_AI_ANALYSIS_BLIND_PROMPT` 是本地解析唯一短提示词，强制固定 JSON、`analysisMarkdown` ≤120 汉字、禁止逐项展开；在线模型继续用 `AI_ANALYSIS_BLIND_PROMPT` + 逐项 schema，不要混用。最早复用在线长提示词导致输出超过 1024、JSON 截断，实测短提示词约 12.7 秒完成。
- 原始返回：本地模型每次调用把 content 写入 `D:\Local_LLM\last_raw.txt`（可用 `ETEST_LOCAL_RAW_DUMP` 覆盖）；解析失败先看该文件。
- 企业知识库本地实时问答走 `project_rag.local_model_rag_answer()`，8765 检索 + 8766 生成，`max_tokens=1024`，会话键 `K.project_local_llm_messages`。历史复用与站室开关见 `mem:knowledge_qa`。
- 本地服务在登录之后启动时，练习解析需重新登录才会刷新探活结果。
