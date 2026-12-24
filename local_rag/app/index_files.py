"""在本机构建目录与项目目录之间同步完整索引。"""
import hashlib
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from filelock import FileLock

from .config import DATA_ROOT, PUBLISHED_INDEX_ROOT, data_path

# 最后替换元数据，校验切片和向量的读取端会拒绝混合版本。
INDEX_KEYS = ("manifest", "table_parents", "chunks", "vectors", "index_meta")


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def index_build_lock():
    if DATA_ROOT.resolve() == PUBLISHED_INDEX_ROOT.resolve():
        raise ValueError("构建目录必须与项目索引目录分开")
    return FileLock(str(DATA_ROOT / ".index-build.lock"), timeout=0)


def sync_index(*, publish):
    """发布构建结果，或用项目快照初始化局部构建。"""
    sources = {key: data_path(key, published=not publish) for key in INDEX_KEYS}
    if not publish and not any(path.exists() for path in sources.values()):
        return None  # 第一次构建可以基于原有本机索引。

    target_root = PUBLISHED_INDEX_ROOT if publish else DATA_ROOT
    target_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".index-sync-", dir=target_root) as temp_dir:
        staging = Path(temp_dir)
        staged = {key: staging / key for key in INDEX_KEYS}
        for key, source in sources.items():
            copyfile(source, staged[key])

        meta = json.loads(staged["index_meta"].read_text(encoding="utf-8"))
        if not meta.get("index_id"):
            raise ValueError("索引缺少 index_id，请全量重建")
        for key in ("chunks", "vectors"):
            if sha256_file(staged[key]) != meta.get(f"{key}_sha256"):
                raise ValueError(f"{sources[key]} 与索引元数据不符，请确认文件已同步完成")

        # 保留现有文件，替换失败时恢复已变动的部分。
        replaced = []
        try:
            for key in INDEX_KEYS:
                target = data_path(key, published=publish)
                target.parent.mkdir(parents=True, exist_ok=True)
                backup = staging / f"{key}.old"
                if target.exists():
                    target.replace(backup)
                replaced.append((target, backup))
                staged[key].replace(target)
        except OSError:
            for target, backup in reversed(replaced):
                if backup.exists():
                    backup.replace(target)
                else:
                    target.unlink(missing_ok=True)
            raise
    return meta
