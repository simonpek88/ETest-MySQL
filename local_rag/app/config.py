# -*- coding: utf-8 -*-
"""本地 RAG 配置加载。

配置文件每台电脑各自维护，不进项目、不随 Git 同步：
  - 优先读环境变量 LOCAL_RAG_CONFIG 指向的 yaml
  - 未设置时回退 D:/Local_RAG/config/settings.yaml

构建目录（data.root）与模型路径来自 yaml；服务读取项目内发布的索引。
docs_root 支持相对于项目根的路径。
"""
import os
from pathlib import Path

import yaml

# local_rag/app/config.py -> parents[0]=app, parents[1]=local_rag, parents[2]=项目根
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = Path(r"D:\Local_RAG\config\settings.yaml")


def _config_path():
    value = os.environ.get("LOCAL_RAG_CONFIG", "").strip()
    return Path(value).expanduser() if value else DEFAULT_CONFIG


def load_settings():
    path = _config_path()
    with open(path, "r", encoding="utf-8") as f:
        settings = yaml.safe_load(f)
    if not isinstance(settings, dict):
        raise ValueError(f"RAG 配置不是有效映射: {path}")
    settings["_config_path"] = str(path)
    return settings


def _resolve_project_path(value):
    """相对路径按项目根解析；绝对路径原样返回。"""
    p = Path(str(value or "")).expanduser()
    return (p if p.is_absolute() else (PROJECT_ROOT / p)).resolve()


SETTINGS = load_settings()
DATA_ROOT = Path(SETTINGS["data"]["root"]).expanduser()
PUBLISHED_INDEX_ROOT = PROJECT_ROOT / "local_rag" / "data"
# 词表（synonyms/userdict/stopwords/protected_terms）与 yaml 同目录，均在本机
CONFIG_DIR = Path(SETTINGS["_config_path"]).resolve().parent


def _derive_views(settings):
    """从 source_catalog 主表派生扫描映射、代码表和排序优先级。"""
    docs_root = settings["data"].get("docs_root", "")
    if docs_root:
        settings["data"]["docs_root_resolved"] = str(_resolve_project_path(docs_root))

    catalog = settings.get("source_catalog", [])
    settings["data"]["docs_dirs"] = {
        item["dir"]: item["code"] for item in catalog
    }
    codes = {item["code"]: item["name"] for item in catalog}
    codes.update(settings.get("extra_sources", {}))
    settings["sources"] = codes

    ordered = sorted(catalog, key=lambda x: x.get("rank", 99))
    global_order = [i["code"] for i in ordered if i.get("type") in ("org", "global")]
    settings["source_rank"] = {"default": global_order}
    for item in catalog:
        if item.get("type") == "station":
            others = [c for c in global_order if c != item["code"]]
            settings["source_rank"][item["name"]] = [item["code"]] + others
        elif item.get("type") == "org":
            settings["source_rank"][item["name"]] = global_order
    return settings


SETTINGS = _derive_views(SETTINGS)


def data_path(key, *, published=False):
    root = PUBLISHED_INDEX_ROOT if published else DATA_ROOT
    return root / SETTINGS["data"][key]


def docs_root():
    """返回解析后的源文档根目录（绝对路径）。"""
    resolved = SETTINGS["data"].get("docs_root_resolved")
    if resolved:
        return Path(resolved)
    return _resolve_project_path(SETTINGS["data"].get("docs_root", ""))
