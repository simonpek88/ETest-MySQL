# 技术栈

- Python 3.11–3.15（README 标注；开发机实际 3.11，`Python 安装目录`）。
- Streamlit 1.68.0（主框架）。
- MySQL 8.4.9；PyMySQL 1.2.4；dbutils 3.2.0（PooledDB 连接池）。
- 人脸识别：dlib 20.0.0、face_recognition 1.3.0、opencv-python 4.11.0.86。
- 可视化：folium 0.20.0、pydeck 0.9.3、plotly 6.9.0、streamlit-folium、streamlit-nivo、streamlit_vis_timeline。
- 文档/表格：python-docx 1.2.0、openpyxl 3.1.5、xlsxwriter 3.3.5。
- 数据：pandas 2.3.3、numpy 2.3.5。
- 加密：pycryptodome 3.24.1（AES）。
- UI 组件：streamlit-antd-components 0.3.2、streamlit-extras、streamlit_javascript。
- 完整锁定依赖见 `requirements.txt`。

## AI 集成
- 出题调用仍在 `commFunc.py`，走 openai 1.109.1 兼容接口：deepseek（`deepseek-flash`）、通义千问（`qwen-plus`）、kimi（`kimi-k3.1-pro`）。
- 判分/评测/画像的结构化 JSON 调用已迁至 `app/services/ai_judge.py` 与 `app/services/ability_profile.py`，核心为 `_callAIModelJson` + `extractJsonObject`，再渲染 Markdown；不要只按旧记忆在 `commFunc.py` 找判分簇。
- 文生图：阿里云 dashscope `ImageSynthesis`（通义万相）。

## 本地知识库（项目外服务，2026-12-13 新增，12-14 升级多来源）
- 服务在 `本地知识库服务目录/`（不入 git/OneDrive）：Python + FastAPI + uvicorn，模型 Qwen3-Embedding-0.6B + Qwen3-Reranker-0.6B（safetensors，SentenceTransformer/CrossEncoder，GPU float16 或 CPU，GTX 1660 Ti 不支持 bf16）；检索 = 向量 + jieba/BM25 + RRF + 来源加权/过滤（+ 可选 rerank，默认关）。
- 依赖：sentence-transformers、rank-bm25、jieba、fastapi、uvicorn、python-docx、numpy、pyyaml、httpx（见 `本地知识库服务的 requirements.txt`），**不在本项目 requirements.txt**。
- 项目侧只通过 httpx 调 `http://127.0.0.1:8765`（`app/services/rag_client.py`），无本地模型依赖；知识库来自 `QuesRefer/` 下 7 个来源目录（BJ/TJ/WQ/ZKS/DKZX/GJBZ/GSTX，见 `source_catalog`），无 GPU 环境把 `device` 设 `cpu`。完整设计见 `mem:local_rag`。
- 注意：safetensors 不能用 llama.cpp 直接加载（llama 只读 GGUF）；模型本机已下载，别再找 llama 运行命令。
