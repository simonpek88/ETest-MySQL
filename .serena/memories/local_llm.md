# 本地大模型（llama-server.exe）

- 模型：`D:\Local_LLM\models\Qwen3.5-4B-Q4_K_M.gguf`，通过 WinGet 安装的 `llama-server.exe`（已在 PATH，无需 pip 包/Ollama）常驻服务，端口 **8766**。启动脚本只在用户本机 `D:\Local_LLM\start_local_llm.bat`，项目内不保留副本、不进 Git；脚本含 `-c 8192 -n 1536 -np 1 --n-gpu-layers 0`（有 NVIDIA 可把 `NGL` 改为 35）。目录两台电脑一致，模型与脚本不入 Git。
- 范围：仅练习解析可选 + 企业知识库的「知识库+本地大模型」问答；不出题、不审规章、不参与正式判分、不做能力画像。默认不开启、不写入任何 `setup_*` 表，只在用户当次会话主动选择时生效；默认模型仍由 `setup_*` 决定。
- 探活：登录成功那一刻用 socket TCP 连接一次（0.3s，结果存 `K.local_llm_available`），不要在 rerun/每道题重复探活；httpx.Client 构造约 1.4s，不能用。检测到服务才把本地选项加入 UI，否则禁用。
- `app/services/ai_local.py`：`get_local_config()`、`local_server_available()`、`strip_think()`；地址可用环境变量 `ETEST_LOCAL_LLM_URL` 覆盖，模型别名用 `ETEST_LOCAL_LLM_MODEL`。
- 请求：`app/services/ai_judge.py::_callAIModelJson()` 对本地模型用缓存客户端（`make_cached_openai_client`）、`chat_template_kwargs={"enable_thinking": false}` 关闭思考、`max_tokens=1024`、本地路径不重试。正文末尾 `/no_think` 对 Qwen3.5 模板无效（实测 content 为空、reasoning 占满 token），必须用 `chat_template_kwargs`。
- 本地解析提示词：`LOCAL_AI_ANALYSIS_PROMPT` / `LOCAL_AI_ANALYSIS_BLIND_PROMPT` 是专用短提示词，强制固定 JSON、`analysisMarkdown` ≤120 汉字、禁止逐项展开；在线模型继续用长提示词，不要混用。最早复用在线长提示词导致输出超过 1024、JSON 截断，实测短提示词约 12.7 秒完成。
- 原始返回：本地模型每次调用把 content 写入 `D:\Local_LLM\last_raw.txt`（可用 `ETEST_LOCAL_RAW_DUMP` 覆盖）；解析失败先看该文件。
- 企业知识库：三模式为「项目问答」「知识库+Qwen」「知识库+本地大模型」。本地问答走 `project_rag.local_model_rag_answer()`：8765 检索 + 8766 生成，`max_tokens=1024`，会话键 `K.project_local_llm_messages`，服务未启动时选项禁用。旧「Qwen RAG 问答」模式已从 UI 删除；`rag_answer()` 代码保留但无入口。
- 登录时探活后可用；本地服务在登录之后启动，需要重新登录才会重新检测。
