"""Configuration belongs to this module, never the legacy Agent directory."""
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/chat/completions"


class AgentError(Exception):
    """A message safe to show to the user; never contains a raw HTTP body."""


@dataclass
class Config:
    api_key: str = field(repr=False)
    root: Path = ROOT
    model: str = MODEL


def load_config(root=ROOT):
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        path = root / ".runtime" / "api-key"
        if path.is_symlink() or path.parent.is_symlink():
            raise AgentError("密钥配置不能是符号链接。")
        if path.is_file():
            if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise AgentError("密钥文件权限过宽，需要设为 600。")
            key = path.read_text(encoding="utf-8").strip()
    if not key or len(key) > 512 or any(c.isspace() for c in key):
        raise AgentError("未配置有效密钥，请先运行 ./run.sh --configure。")
    return Config(key, root)


def store_key(key, root=ROOT):
    key = key.strip()
    if not key.startswith("sk-") or len(key) > 512 or any(c.isspace() for c in key):
        raise AgentError("密钥格式不正确，未保存。")
    directory = root / ".runtime"
    if directory.is_symlink():
        raise AgentError("配置目录不能是符号链接。")
    directory.mkdir(mode=0o700, exist_ok=True)
    if os.name == "posix":
        directory.chmod(0o700)
    path = directory / "api-key"
    # Exclusive creation prevents accidental overwrites and follows no symlinks.
    try:
        descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise AgentError("密钥配置已存在，本命令不会覆盖。") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(key + "\n")
