# 技术栈

- Python 3.11–3.15（README 标注；开发机实际 3.11，`K:\Python311`）。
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
