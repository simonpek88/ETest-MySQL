# -*- coding: utf-8 -*-
"""项目资源路径（单一来源）。

所有资源访问统一以项目根目录为基准，避免依赖启动时的工作目录：
原先代码里的 "./Images/..." 等相对路径在从其他目录启动 streamlit 时会找不到文件。

用法：
    from app.paths import IMAGES, QUES_DOC
    icon_file = f"{IMAGES}/etest-logo.png"
"""
from pathlib import Path

# 项目根目录（app/ 的上一层）
ROOT = Path(__file__).resolve().parent.parent

# 静态资源（只读）
IMAGES = ROOT / "Images"
CERT_IMAGES = IMAGES / "Certificate"  # 证书图片输出目录
COMPONENTS = ROOT / "MyComponentsScript"
FONTS = ROOT / "Fonts"
PRAC_ROOT = ROOT / "static" / "prof_PRAC"
DLIB_DIR = ROOT / "dlib"
PROJECT_OVERVIEW = ROOT / "Project_Overview"

# 数据目录（读写，运行期产生内容）
ID_PHOTOS = ROOT / "ID_Photos"
INPUT_QUES = ROOT / "InputQues"
QUES_DOC = ROOT / "QuesDoc"
QUES_REFER = ROOT / "QuesRefer"
EXAM_RESULT = ROOT / "ExamResult"
BACKUP_DIR = ROOT / "DB" / "MySQL_Backup"
RAG_INDEX_META = ROOT / "local_rag" / "data" / "index_meta.json"

# 根目录下的独立文件
CHANGELOG_FILE = ROOT / "CHANGELOG.md"
LICENSE_FILE = ROOT / "LICENSE"

# 本机敏感配置（不入版本库）
SALT_FILE = ROOT / ".key.salt"
FERNET_KEY_FILE = ROOT / ".fernet.key"
MYSQL_CNF = ROOT / ".mysql.cnf"


def ensure_dir(path) -> str:
    """确保目录存在（写文件前调用），返回路径字符串。

    运行期才产生的目录（如 ID_Photos、ExamResult）在全新部署时并不存在，
    写入前统一调用本函数，避免 FileNotFoundError。
    """
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return str(target)
