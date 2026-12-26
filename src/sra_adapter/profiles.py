"""MAS 存档与本机 Default 工作目录。只处理方案身份和登录分区，其余配置透传。"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4

import psutil
from auto_mas_core import ConfigRestorePool, RestoreContext
from auto_mas_core.host.utils_common_config import archive

from . import cli
from .cli import SRACliError
from .config import SRAConfig, SRASchedule, SRAUserConfig
from .schedule import Profile

DEFAULT = "Default"
FILES = {"main": "Default.json", "echo": "Echo.json"}
DEFAULT_SELECTION = {
    "ConfigNames": [DEFAULT],
    "CurrentConfigName": DEFAULT,
    "CurrentConfigIndex": 0,
}


def read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        raise SRACliError(f"SRA 配置损坏，已停止覆盖：{path.name}") from None
    if not isinstance(data, dict):
        raise SRACliError(f"SRA 配置格式无效：{path.name}")
    return data


def write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


# 仅公开的非身份字段随基础来源切换。未知启动字段保持账号私有，不进入共享和预览。
START_FIELDS = {
    "enabled",
    "game.channel",
    "game.server",
    "game.path",
    "game.useGlobalPath",
    "game.launchDelay",
    "autologin",
    "relogin",
    "loginMethod",
}
OVERLAY_FIELDS = {
    "info": ("if_quick_config", "server"),
    "schedule": tuple(SRASchedule.model_fields),
}


def split(data: dict) -> tuple[dict, dict]:
    body = dict(data)
    start = body.pop("startGame", body.pop("StartGame", {}))
    body.pop("Name", None)
    body["name"] = DEFAULT
    if not isinstance(start, dict):
        raise SRACliError("SRA 启动配置无效，已停止写入")
    public = {key: value for key, value in start.items() if key in START_FIELDS}
    if public:
        body["startGame"] = public
    return body, {key: value for key, value in start.items() if key not in START_FIELDS}


class Profiles:
    def __init__(self, script: SRAConfig, user: SRAUserConfig | None):
        root = Path.cwd() / "data" / str(script.uid)
        # 托管级 default 只持有基础文件，没有可借用的账号或凭据。
        self.base = user.info.mode if user else "shared"
        identity = str(user.uid) if user else DEFAULT
        owner = DEFAULT if self.base == "shared" else identity
        # WebUI 的凭据与令牌绑定，地址或令牌变化后不能重用旧密文。
        channel = "local"
        if script.instance.run_mode == "server":
            url = script.server.url.strip().rstrip("/")
            token = script.server.access_token.strip()
            channel = hashlib.sha256(f"{url}\0{token}".encode()).hexdigest()[:16]
        self.user = user
        self.directory = root / owner / "ConfigFile" / channel
        self.backups = root / identity / "Backup" / channel
        self.login = root / identity / "Login" / f"{channel}.json" if user else None
        self.lock = root / owner / ".sra.lock"

    def has_main(self) -> bool:
        return (self.directory / FILES["main"]).is_file()

    def files(self) -> dict[str, Path | str]:
        files: dict[str, Path | str] = {
            name: self.directory / name
            for name in FILES.values()
            if (self.directory / name).is_file()
        }
        if files and self.user is not None:
            overlay = {
                group: {key: getattr(getattr(self.user, group), key) for key in keys}
                for group, keys in OVERLAY_FIELDS.items()
            }
            files[archive.OVERLAY_SIDECAR_NAME] = json.dumps(
                {"base": self.base, **overlay}, ensure_ascii=False
            )
        return files

    def snapshot(self, *, force: bool = False) -> None:
        if files := self.files():
            dest = archive.archive_files(files, self.backups, force=force)
            if dest:
                archive.write_backup_base(dest, self.base)

    def load(self, profile: Profile, *, seed: dict | None = None) -> dict:
        path = self.directory / FILES[profile]
        if path.exists():
            body, _ = split(read(path))
        elif seed is not None:
            main = self.directory / FILES["main"]
            body, _ = split(read(main) if main.exists() else seed)
        else:
            label = {"main": "SRA", "echo": "历战余响"}[profile]
            raise SRACliError(f"请先在账号页编辑并保存{label}配置")
        if self.user is None or self.login is None:
            return body
        login = {}
        if self.login.exists():
            # 旧版把整个启动区保存在 Login 中。新来源的显式设置优先。
            login = read(self.login)
        elif (
            profile == "main"
            and seed
            and not path.exists()
            and not (self.user.info.id or self.user.info.password)
        ):
            login = split(seed)[1]
        if login:
            body["startGame"] = {**login, **body.get("startGame", {})}
        return body

    def save(self, profile: Profile, data: dict) -> None:
        if not data:
            raise SRACliError("SRA 未保存有效配置")
        body, login = split(data)
        path = self.directory / FILES[profile]
        if (
            self.login is not None
            and profile == "main"
            and login != (read(self.login) if self.login.exists() else {})
        ):
            write(self.login, login)
        if not path.exists() or read(path) != body:
            self.snapshot()
            write(path, body)
            self.snapshot()


def _profiles(ctx: RestoreContext) -> Profiles:
    if ctx.user_id is None:
        raise ValueError("请选择要恢复的 SRA 账号")
    return Profiles(ctx.script_config, ctx.script_config.users[UUID(ctx.user_id)])


async def _files(ctx: RestoreContext):
    return _profiles(ctx).files()


async def _backup_root(ctx: RestoreContext):
    return _profiles(ctx).backups


async def _set_base(ctx: RestoreContext, base: str) -> None:
    user = _profiles(ctx).user
    await user.update(SRAUserConfig.model_validate({"info": {"mode": base}}))


async def _restore_profile(ctx: RestoreContext, ts: str) -> None:
    await _restore_store(_profiles(ctx), ts)


async def _restore_store(store: Profiles, ts: str) -> None:
    with exclusive(store.lock):
        source = archive.get_backup_dir(store.backups, ts)
        if source is None:
            raise ValueError("未找到 SRA 备份")
        overlay = archive.read_overlay_sidecar(source)
        update = None
        if (source / archive.OVERLAY_SIDECAR_NAME).exists():
            if store.user is None or not overlay or overlay.get("base") != store.base:
                raise ValueError("SRA 备份的配置来源或覆写数据异常")
            update = SRAUserConfig.model_validate(
                {
                    group: {
                        key: overlay[group][key]
                        for key in keys
                        if key in overlay.get(group, {})
                    }
                    for group, keys in OVERLAY_FIELDS.items()
                }
            )
        store.snapshot(force=True)
        archive.restore_dir(store.backups, ts, store.directory)
        (store.directory / archive.OVERLAY_SIDECAR_NAME).unlink(missing_ok=True)
        if update is not None and store.user is not None:
            await store.user.update(update, check_visibility=False)


# 登录文件排除在通用预览和共享恢复之外。
RESTORE = ConfigRestorePool(
    key="mas",
    kind="user",
    editor_scope="user",
    files=_files,
    backup_root=_backup_root,
    restore=_restore_profile,
    mas_base="tri_state",
    set_base=_set_base,
)


# 托管编辑器使用独立的共享备份目录，不附带任何账号的覆写数据。
async def _shared_files(ctx: RestoreContext):
    return Profiles(ctx.script_config, None).files()


async def _shared_root(ctx: RestoreContext):
    return Profiles(ctx.script_config, None).backups


async def _restore_shared(ctx: RestoreContext, ts: str) -> None:
    await _restore_store(Profiles(ctx.script_config, None), ts)


SHARED_RESTORE = ConfigRestorePool(
    key="shared",
    kind="script",
    editor_scope="script",
    files=_shared_files,
    backup_root=_shared_root,
    restore=_restore_shared,
)


@contextmanager
def exclusive(path: Path):
    """跨进程互斥，进程异常退出后由系统释放锁。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SRACliError("SRA 正在编辑或运行，请稍后重试") from None
        yield


def _restore(root: Path, backup: Path) -> None:
    # 原目录改名成功才允许替换工作目录。异常中断时下一次接管仍可恢复。
    configs = root / "configs"
    no_configs = backup / "no-configs"
    if (backup / "configs").exists() or no_configs.exists():
        if configs.exists():
            if any(configs.iterdir()):
                configs.rename(backup / f"work-{uuid4().hex}")
            else:
                configs.rmdir()
        if no_configs.exists():
            no_configs.unlink()
        else:
            (backup / "configs").rename(configs)
    cache = root / "cache.json"
    if (backup / "cache.json").exists():
        (backup / "cache.json").replace(cache)
    elif (backup / "no-cache").exists():
        cache.unlink(missing_ok=True)
        (backup / "no-cache").unlink()
    for work in backup.glob("work-*"):
        # 编辑时额外创建的方案或崩溃现场不能当临时文件删除。
        work.rename(root / f".mas-saved-{work.name}")
    backup.rmdir()


def _editor_running() -> bool:
    return any(
        (p.info["name"] or "").lower() == "sra.exe"
        for p in psutil.process_iter(["name"])
    )


def current_plan(root: Path) -> tuple[dict, dict, dict]:
    cache = root / "cache.json"
    index = read(cache) if cache.exists() else {}
    files = {
        file.stem: file for file in (root / "configs").glob("*.json") if file.is_file()
    }
    return files, index, _current(files, index)


def _current(files: dict[str, Path], index: dict) -> dict:
    """优先导入 Default。缺少时按当前名称或索引选取，不猜其他账号。"""
    active = index.get("CurrentConfigName")
    if not active:
        names = index.get("ConfigNames")
        pos = index.get("CurrentConfigIndex")
        if isinstance(names, list) and type(pos) is int and 0 <= pos < len(names):
            active = names[pos]
    source = files.get(DEFAULT)
    if source is None and isinstance(active, str):
        source = files.get(active)
    if source is None and files:
        raise SRACliError("无法确认当前 SRA 方案，请先在桌面端保存一次")
    return read(source) if source else {}


@contextmanager
def desktop_workspace(*, view_only: bool = False, running: bool = False):
    root = cli.app_data_directory()
    if not root.is_absolute():
        raise SRACliError("无法定位当前 Windows 用户的 SRA 目录")
    with exclusive(root / ".mas.lock"):
        if _editor_running():
            raise SRACliError("请先退出已打开的 SRA 桌面端，再编辑或运行")
        backup = root / ".mas-original"
        if backup.exists():
            _restore(root, backup)
        configs = root / "configs"
        cache = root / "cache.json"
        files, index, seed = current_plan(root)
        normalize = (
            not running
            and not view_only
            and bool(files)
            and (
                set(files) != {DEFAULT}
                or any(index.get(k) != v for k, v in DEFAULT_SELECTION.items())
            )
        )
        originals = {f"configs/{p.name}": p for p in files.values()}
        if cache.exists():
            originals["cache.json"] = cache
        if originals and not view_only:
            archive.archive_files(originals, root / ".mas-backups")
        backup.mkdir()
        try:
            if cache.exists():
                cache.rename(backup / "cache.json")
            else:
                (backup / "no-cache").touch()
            if configs.exists():
                configs.rename(backup / "configs")
            else:
                (backup / "no-configs").touch()
            configs.mkdir()
            index.update(DEFAULT_SELECTION)
            write(cache, index)
            working = configs / FILES["main"]
            try:
                yield working, seed
            except BaseException:
                # 只移除本次创建的 Default 工作副本。额外方案和未退出窗口仍由恢复逻辑保全。
                if not _editor_running():
                    working.unlink(missing_ok=True)
                raise
            if normalize:
                # 首次编辑成功后只留下原始 Default，其他方案连同原索引移到备份。
                # 不把最后一次执行的账号或历战余响副本留作下次导入来源。
                if any(p != working for p in configs.iterdir()):
                    configs.rename(backup / "work-extra")
                    configs.mkdir()
                seed.pop("Name", None)
                write(working, {**seed, "name": DEFAULT})
                write(cache, index)
                backup.rename(root / f".mas-before-{uuid4().hex}")
            else:
                working.unlink(missing_ok=True)
        finally:
            # 用户取消时管理员窗口可能尚未退出，下一次接管再恢复，避免覆盖打开的文件。
            if backup.exists() and not _editor_running():
                _restore(root, backup)
