# 技术栈

## 本机服务端口（2026-12-22 确认，跨机一致）
- **8501**：Streamlit 主应用（`streamlit run etest.py --server.port=8501`，`.streamlit/config.toml` 也设 port=8501）。
- **8765**：本地知识库 RAG 检索服务（FastAPI，`uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`）。
- **8766**：本地大模型 llama-server（`D:\Local_LLM\start_local_llm.bat`，OpenAI 兼容接口）。
- 三端口用途不同、互不冲突；DAST/排障时勿把 8766 误当 RAG 服务占用，也勿停止用户已在跑的服务。

- Python 3.11–3.15（README 标注；开发机实际 3.11，`Python 安装目录`）。
- Streamlit 1.68.0（主框架）；MySQL 8.4.9；PyMySQL 1.2.4；dbutils 3.2.0（PooledDB 连接池）。
- 人脸识别：dlib 20.0.0、face_recognition 1.3.0、opencv-python 4.11.0.86。
- 可视化：plotly 6.9.0、streamlit_vis_timeline。2026-12-18 移除 folium / pydeck / streamlit-folium / streamlit-nivo。
- 文档/表格：python-docx 1.2.0、openpyxl 3.1.5、xlsxwriter 3.3.5。
- 数据：pandas 2.3.3、numpy 2.3.5。
- 加密：cryptography 45.0.4 升级到 **51.0.1**（Fernet/HKDF）；argon2-cffi 25.1.0（用户密码 Argon2id）。pycryptodome 3.24.1 仍锁定但业务配置/密码已不再用 AES。详见 `mem:crypto`。
- UI 组件：streamlit-antd-components 0.3.2、streamlit-extras、streamlit_javascript。
- 完整锁定依赖见 `requirements.txt`。

## AI 集成
- 出题调用仍在 `commFunc.py`，走 openai 1.109.1 兼容接口：deepseek（`deepseek-flash`）、通义千问（`qwen-max`）。Kimi 已移除，不要再写进模型列表；AI 相关 secrets 从 aikeys 读取，现为 Fernet 加密。
- 判分/评测/画像的结构化 JSON 调用在 `app/services/ai_judge.py` 与 `app/services/ability_profile.py`，核心为 `_callAIModelJson` + `extractJsonObject`，再渲染 Markdown；不要只按旧记忆在 `commFunc.py` 找判分簇。
- 本地模型：llama.cpp `llama-server.exe` 常驻 8766，模型 `Qwen3.5-4B-Q4_K_M.gguf`；仅练习解析与企业知识库本地问答可选；短提示词、关闭思考、`max_tokens=1024`、原始返回落盘 `D:\Local_LLM\last_raw.txt`。详见 `mem:local_llm`。
- 文生图：阿里云 dashscope `ImageSynthesis`（通义万相）。

## 本地知识库（2026-12-16 程序迁入项目 `local_rag/`）
- 服务程序在项目内 `local_rag/app/`（随 Git 同步）：Python + FastAPI + uvicorn，import 用 `local_rag.app.*`；配置、词表、模型和构建目录在本机 `D:\Local_RAG\`，发布索引在项目 `local_rag/data/`，通过 GitHub 和 Git LFS 同步。台式机模型 ritrieve_zh_v1（1792 维）+ Qwen3-Reranker-0.6B（safetensors，SentenceTransformer/CrossEncoder，GPU float16，GTX 1660 Ti 不支持 bf16）；检索 = 向量 + jieba/BM25 + RRF + 来源加权/过滤 + rerank。
- 依赖：torch/transformers/sentence-transformers/rank-bm25/jieba/fastapi/uvicorn/python-docx/numpy/pyyaml/httpx 装在共用 `K:\Python311`（台式机 3.11、笔记本 3.13），**不在本项目 requirements.txt，无独立 requirements、不用 venv**。
- 项目侧只通过 httpx 调 `http://127.0.0.1:8765`（`app/services/rag_client.py`）；知识库来自 `QuesRefer/` 下 7 个来源目录（BJ/TJ/WQ/ZKS/DKZX/GJBZ/GSTX，见 `source_catalog`）。完整设计见 `mem:local_rag`。
- 注意：safetensors 不能用 llama.cpp 直接加载（llama 只读 GGUF）；本地大模型是独立的 GGUF 文件，与本地知识库检索模型不是一回事。
