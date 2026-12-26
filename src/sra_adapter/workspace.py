"""编辑与运行共用同一份 Default 会话。"""

from __future__ import annotations

import asyncio
import hashlib
import webbrowser
from collections.abc import Callable
from contextlib import aclosing, asynccontextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from auto_mas_core import PluginError
from auto_mas_core.utils import ProcessInfo, ProcessManager

from . import cli
from .binding import is_remote, local_host, server_host
from .cli import SRACliError
from .client import SRAClient, SRARequestError
from .config import SRAConfig, SRAUserConfig
from .overrides import Patch, local_credential, merge_options
from .profiles import DEFAULT, Profiles, exclusive, read, write
from .schedule import Profile
from .server import ensure_server_running
from .session import local_workspace


@dataclass
class Workspace:
    profiles: Profiles
    seed: dict
    path: Path | None = None
    client: SRAClient | None = None
    command: cli.SessionCommand | None = None
    active: Profile | None = None
    options: Patch | None = None
    echo: Patch | None = None

    async def deploy(self, profile: Profile, *, editing: bool = False) -> None:
        """仅在切换配置时部署，连续的主配置步骤共用当前运行副本。"""
        if profile == self.active:
            return
        patch = None if editing else self.options
        if profile == "echo":
            if not self.echo or not patch:
                raise SRACliError("缺少历战余响的账号覆写配置")
            patch = {**patch, **self.echo}
        if self.client and (await self.client.status())["status"] == "running":
            raise SRARequestError("SRA 服务端已有任务运行")
        data = self.profiles.load("main", seed=self.seed)
        # 仅首次导入或显式编辑改变基础配置。运行副本（含登录信息）永不反写。
        if not editing and profile == "main" and not self.profiles.has_main():
            self.profiles.save("main", data)
        if self.client:
            # PUT 可能已经生效，但回执丢失。退出时仍要在确认空闲后回填原方案。
            self.active = profile
            await self.client.put_default(data, patch)
            return
        assert self.path
        if patch:
            data = merge_options(data, patch, local_credential)
            # SRA 会整份忽略版本低于 4 的配置，包括刚写入的登录信息。
            version = data.get("version", 4)
            if type(version) is not int:
                raise SRACliError("SRA 配置版本无效，请在 SRA 中重新保存方案")
            data["version"] = max(4, version)
        if not editing or self.seed or self.profiles.directory.exists():
            write(self.path, data)
        self.active = profile

    async def save_edit(self) -> None:
        assert self.active is not None
        if self.client:
            if (await self.client.status())["status"] == "running":
                raise SRARequestError("请先结束 SRA 服务端任务，再保存配置")
            result = await self.client.get_default()
        else:
            assert self.path
            if not self.path.exists():
                raise SRACliError("未找到 Default，请在 SRA 保存后退出")
            result = read(self.path)
        self.profiles.save("main", result)


@asynccontextmanager
async def workspace(
    script: SRAConfig,
    user: SRAUserConfig | None,
    *,
    view_only: bool = False,
    options: Patch | None = None,
    worker: bool = False,
):
    store = Profiles(script, user)
    # SRA 按进程名跨 Windows 会话搜索，同一 MAS 实例的本地账号不能并发启动。
    game_lock = (
        exclusive(Path.cwd() / "data" / ".sra-game.lock")
        if options and not is_remote(script)
        else nullcontext()
    )
    with game_lock, exclusive(store.lock):
        if not view_only:
            store.snapshot()
        if worker or script.instance.run_mode == "cli":
            with local_workspace(
                script,
                worker=worker,
                running=options is not None,
                has_main=store.has_main(),
                view_only=view_only,
            ) as (path, seed, command):
                yield Workspace(
                    store, seed, path=path, options=options, command=command
                )
        else:
            async with _server_workspace(script, store, options) as ws:
                yield ws


@asynccontextmanager
async def _server_workspace(script: SRAConfig, store: Profiles, options: Patch | None):
    server = script.server
    url = server.url.strip().rstrip("/")
    host = server_host(url)
    lock = (
        cli.app_data_directory() / ".mas.lock"
        if local_host(host)
        else Path.cwd()
        / "data"
        / f".sra-{hashlib.sha256(host.encode()).hexdigest()[:16]}.lock"
    )
    with exclusive(lock):
        async with aclosing(
            SRAClient(url, server.access_token, server.request_timeout)
        ) as client:
            await ensure_server_running(script.runtime, server, client)
            if DEFAULT not in await client.list_configs():
                raise SRARequestError(
                    "远程接口无法确认当前方案，请先在 SRA Server 保存 Default"
                )
            ws = Workspace(
                store,
                await client.get_default(),
                client=client,
                options=options,
            )
            try:
                full = (
                    options
                    and store.user is not None
                    and not store.user.info.if_quick_config
                )
                async with client.managed_retries() if full else nullcontext():
                    yield ws
            finally:
                if (
                    ws.active is not None
                    and (await client.status())["status"] != "running"
                ):
                    await client.put_default(ws.seed)


async def _web_editor(url: str) -> None:
    if not await asyncio.to_thread(webbrowser.open, url):
        raise SRACliError("无法打开 SRA WebUI")
    await asyncio.Event().wait()  # 由宿主的保存或关闭动作结束。


async def _desktop_editor(program: Path) -> None:
    try:
        process = await asyncio.create_subprocess_exec(str(program), cwd=program.parent)
    except OSError as error:
        if getattr(error, "winerror", None) != 740:
            raise
        # 官方桌面端声明需要管理员权限，由系统提示用户确认，并跟踪这次打开的窗口进程。
        manager = ProcessManager()
        try:
            await manager.open_process(
                program, elevated=True, target_process=ProcessInfo(exe=str(program))
            )
            while await manager.is_running():
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            await manager.kill()
            raise
        finally:
            await manager.clear()
        return
    try:
        if await process.wait():
            raise SRACliError("SRA 桌面端异常退出，未覆盖存档")
    except asyncio.CancelledError:
        if process.returncode is None:
            process.terminate()
            await process.wait()
        raise


async def edit(
    script: SRAConfig,
    user: SRAUserConfig | None,
    *,
    view_only: bool = False,
    save_requested: Callable[[], bool] | None = None,
) -> None:
    """会话在取得宿主锁后进入。只有明确保存时才回写，查看不会接管原生方案。"""
    try:
        program = (
            cli.desktop_program(script.runtime.exe_path)
            if script.instance.run_mode == "cli"
            else None
        )
        if not program and not script.server.access_token.strip():
            raise SRACliError("服务端配置会话需要访问令牌")
        async with workspace(script, user, view_only=view_only) as ws:
            await ws.deploy("main", editing=True)
            try:
                if program:
                    await _desktop_editor(program)
                else:
                    await _web_editor(script.server.url)
                if save_requested is not None and not view_only:
                    # 本体先退出，仍保留工作副本，等待宿主确认是否保存。
                    await asyncio.Event().wait()
            except asyncio.CancelledError:
                if view_only or not save_requested or not save_requested():
                    raise
            if not view_only:
                await ws.save_edit()
    except (OSError, RuntimeError, ValueError) as error:
        raise PluginError(str(error)) from error
