"""按需拉起 SRA Server，并在插件停用/退出时回收由本插件启动的进程。"""

from __future__ import annotations

import asyncio

from auto_mas_core.utils import ProcessManager, get_logger

from .cli import SRACliError, resolve_program, split_arguments
from .client import SRAClient, SRARequestError
from .config import SRAInstanceFields, SRAServerFields

logger = get_logger("SRA 服务端")

_start_lock = asyncio.Lock()
# 按服务地址区分：不同托管可能连接不同端口的 SRA Server
_managers: dict[str, ProcessManager] = {}


async def _probe(config: SRAServerFields) -> bool:
    client = SRAClient(config.url, config.access_token, float(config.request_timeout))
    try:
        await client.status()
        return True
    except SRARequestError as error:
        if error.status_code in (401, 403):
            raise SRARequestError(
                f"SRA Server 拒绝访问（HTTP {error.status_code}），请检查访问令牌是否与 SRA 配置一致",
                error.status_code,
            ) from error
        return False


async def _wait_ready(config: SRAServerFields) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.start_timeout
    while loop.time() < deadline:
        if await _probe(config):
            logger.info(f"SRA Server 已就绪：{config.url}")
            return
        await asyncio.sleep(1)
    raise SRARequestError(
        f"SRA Server 启动后 {config.start_timeout} 秒内未就绪（{config.url}），"
        "请检查命令行程序路径与启动参数"
    )


async def ensure_server_running(
    instance: SRAInstanceFields, config: SRAServerFields
) -> None:
    """服务端不可达时按托管配置自动启动并等待就绪。"""
    if await _probe(config):
        return

    if not config.auto_start:
        raise SRARequestError(
            f"无法连接 SRA Server（{config.url}），且托管设置未启用自动启动"
        )

    exe_path = instance.exe_path.strip()
    if not exe_path:
        raise SRARequestError(
            f"无法连接 SRA Server（{config.url}）。请先运行 sra serve，"
            "或在运行方式中填写 SRA 命令行程序路径以启用自动启动"
        )

    key = config.url.strip().rstrip("/").lower()
    async with _start_lock:
        # 等锁期间可能已被其它账号启动
        if await _probe(config):
            return

        manager = _managers.get(key)
        if manager is None or not await manager.is_running():
            try:
                exe = resolve_program(exe_path)
            except SRACliError as error:
                raise SRARequestError(str(error)) from error
            arguments = [
                *split_arguments(instance.arguments),
                *split_arguments(config.start_arguments),
            ]
            logger.info(f"启动 SRA Server：{exe} {' '.join(arguments)}")
            manager = ProcessManager()
            # owned=False：服务端跨任务常驻，由插件停用时显式回收
            await manager.open_process(exe, *arguments, cwd=exe.parent, owned=False)
            _managers[key] = manager

        await _wait_ready(config)


async def shutdown_server() -> None:
    """停止由本插件启动的 SRA Server；外部启动的实例不受影响。"""
    managers = dict(_managers)
    _managers.clear()
    for manager in managers.values():
        try:
            if await manager.is_running():
                logger.info("停止由插件启动的 SRA Server")
                await manager.kill()
        except Exception as error:  # noqa: BLE001 - 收尾失败不应阻断插件停用
            logger.warning(f"停止 SRA Server 失败：{error}")
