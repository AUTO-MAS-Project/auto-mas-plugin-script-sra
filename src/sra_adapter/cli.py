"""SRA 命令行方式：直接运行本机 SRA CLI，并读取它公开的标准输出。

命令行一次进程对应一轮任务，single 阻塞到任务结束，随后
``task status --json`` 输出最终状态。AUTO-MAS 只读取这两条公开命令的结果，
不解析 SRA 的方案内部字段。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from auto_mas_core.utils import ProcessManager, get_logger

from .config import SRAInstanceFields
from .schedule import TERMINAL_STATES, Outcome, Task

logger = get_logger("SRA 命令行")

# 一轮任务结束后的状态查询命令，与 ``single`` 用 '+' 串联在同一次 CLI 进程内执行
STATUS_COMMAND = "task status --json"
# SRA 桌面端程序名，与命令行程序、服务端装在同一个目录
DESKTOP_PROGRAM = "SRA.exe"
# 输出是管道时 SRA 不写颜色，这里只兜底用户自定义启动参数带来的转义码
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_LOG_LINE = re.compile(r"^\d{2}:\d{2}:\d{2} \| (\w+)\s*\| (.*)$")
_UNIT_LINE = "running task: "
_UNIT_REPR = re.compile(r"^<.+\.(\w+) object at 0x[0-9a-fA-F]+>$")

POLL_INTERVAL = 1.0


class SRACliError(RuntimeError):
    """命令行方式启动或读取结果失败。"""


@dataclass
class _RunState:
    """运行期间收集的公开输出。"""

    status: dict[str, Any] = field(default_factory=dict)
    decode_error: bool = False


def split_arguments(raw: str) -> list[str]:
    """拆分参数串，保留 Windows 路径中的反斜杠并支持引号包裹。"""
    return [
        quoted or bare
        for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', raw.strip())
        if quoted or bare
    ]


def display_unit(raw: str) -> str:
    """把 ``str(task)`` 形式的任务对象压成类名，便于日志阅读。"""
    text = raw.strip()
    match = _UNIT_REPR.match(text)
    return match.group(1) if match else text


def app_data_directory() -> Path:
    """SRA 应用数据目录，与上游 SRACore.util.const.AppDataDir 一致。"""
    if sys.platform == "win32":
        return Path(os.getenv("APPDATA", "")) / "SRA"
    return Path.home() / ".config" / "SRA"


def build_run_arguments(
    instance: SRAInstanceFields,
    *,
    task: Task,
    include_prefix: bool = True,
) -> list[str]:
    """所有托管步骤只运行 Default，禁用上游自我提权以便跟踪退出状态。"""
    action = "run" if task == Task.RUN else f"single {task.value} --config"
    command = f'{action} "Default"+{STATUS_COMMAND}'
    prefix = split_arguments(instance.arguments) if include_prefix else []
    return [
        *prefix,
        "--no-admin",
        "-c",
        command,
    ]


def resolve_program(raw: str | Path | None) -> Path:
    """解析 CLI 程序路径；支持 PATH 中的命令名（如 pip 安装的 sra-cli）。"""
    raw = str(raw or "")
    candidate = Path(raw.strip().strip('"'))
    if candidate.is_dir() and raw.strip():
        candidate = candidate / "SRA-cli.exe"
    elif candidate.name.lower() == "sra.exe":
        candidate = candidate.with_name("SRA-cli.exe")
    if candidate.is_file():
        return candidate.resolve()
    located = shutil.which(str(candidate))
    if located is not None:
        return Path(located)
    raise SRACliError("未找到 SRA-cli.exe，请在托管设置中选择完整的 SRA 安装目录")


def desktop_program(raw: str | Path | None) -> Path:
    """按命令行程序定位同目录的 SRA 桌面端。

    完整发行包的 ``SRA.exe``（图形界面）、``SRA-cli.exe`` 与
    ``SRA-server.exe`` 装在同一个目录；方案与账号都在桌面端配置。
    """
    program = resolve_program(raw)
    desktop = program.parent / DESKTOP_PROGRAM
    if desktop.is_file():
        return desktop
    raise SRACliError(
        f"未找到 SRA 桌面端（{desktop}），请确认 SRA.exe 与「高级启动设置」中的"
        "命令行程序在同一目录"
    )


@dataclass(frozen=True)
class SessionCommand:
    program: Path
    main_py: Path
    app_data: Path | None = None

    @property
    def cwd(self) -> Path:
        return self.main_py.parent

    def options(self) -> dict[str, Any]:
        # 官方 launcher 同样禁用用户 site；不能把宿主 PYTHONPATH 注入 SRA。
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["PYTHONNOUSERSITE"] = "1"
        if self.app_data is not None:
            env["APPDATA"] = str(self.app_data)
        return {"cwd": self.cwd, "env": env}


def _bundled_command(launcher: Path) -> SessionCommand | None:
    # 官方启动器只等待内嵌 Python。直接持有任务进程才能在取消和超时时终止它。
    interpreter = launcher.parent / "python/python.exe"
    main = launcher.parent / "main.py"
    if interpreter.is_file() and main.is_file():
        return SessionCommand(interpreter, main)
    return None


def session_command(instance: SRAInstanceFields) -> SessionCommand:
    launcher = resolve_program(instance.exe_path)
    args = split_arguments(instance.arguments)
    name = launcher.name.lower()
    if name == "sra-cli.exe" and not args:
        if command := _bundled_command(launcher):
            return command
        raise SRACliError(
            "需要完整原版 SRA 安装目录（SRA-cli.exe、python/python.exe 和 main.py）"
        )
    if (
        name in {"python.exe", "python3.exe", "python"}
        and len(args) == 1
        and Path(args[0]).name.lower() == "main.py"
    ):
        raw_main = Path(args[0])
        main = raw_main if raw_main.is_absolute() else launcher.parent / raw_main
        if main.is_file():
            return SessionCommand(launcher, main.resolve())
        raise SRACliError(f"未找到 SRA 入口脚本：{main}")
    raise SRACliError(
        "请选择完整原版 SRA 目录（SRA-cli.exe，无附加参数）"
        "或直接配置 python.exe + main.py"
    )


async def run_plan(
    instance: SRAInstanceFields,
    *,
    timeout_minutes: int,
    is_cancelled: Callable[[], bool],
    on_unit: Callable[[str], Awaitable[None]],
    command: SessionCommand | None = None,
    task: Task,
) -> Outcome:
    """运行一轮方案并等待 CLI 进程结束。

    Raises:
        SRACliError: 程序缺失、启动失败、超时或未拿到可读取的任务状态
        asyncio.CancelledError: 用户停止任务（已终止 CLI 进程）
    """
    program = command.program if command else resolve_program(instance.exe_path)
    if (
        command is None
        and program.name.lower() == "sra-cli.exe"
        and not instance.arguments.strip()
    ):
        command = _bundled_command(program)
        if command:
            program = command.program
    arguments = build_run_arguments(instance, task=task, include_prefix=command is None)
    if command:
        arguments.insert(0, str(command.main_py))
    # SRA 2.28.1 以 Python 默认编码读取 settings.json，嵌入式 Python 可能忽略环境变量。
    if command or program.name.lower() in {"python.exe", "python3.exe", "python"}:
        arguments[:0] = ["-X", "utf8"]
    manager = ProcessManager()
    state = _RunState()

    try:
        logger.info(f"启动 SRA 命令行：{task}")
        await manager.open_process(
            program,
            *arguments,
            **(command.options() if command else {"cwd": program.parent}),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (OSError, RuntimeError) as error:
        raise SRACliError(f"启动 SRA 命令行失败：{error}") from error

    process = manager.launched_process
    deadline = None if timeout_minutes == 0 else time.monotonic() + timeout_minutes * 60
    timed_out = False
    try:
        # 读者随本轮进程存活：进程退出或任务终止后一起结束，不遗留后台任务
        async with asyncio.TaskGroup() as readers:
            streams = [
                readers.create_task(
                    _read_stdout(getattr(process, "stdout", None), state)
                ),
                readers.create_task(
                    _read_stderr(getattr(process, "stderr", None), on_unit, state)
                ),
            ]
            try:
                while await manager.is_running():
                    if is_cancelled():
                        await manager.kill()
                        raise asyncio.CancelledError
                    if deadline is not None and time.monotonic() > deadline:
                        await manager.kill()
                        timed_out = True
                        break
                    await asyncio.sleep(POLL_INTERVAL)
            finally:
                await _finish_readers(streams)
        # 在 TaskGroup 外报告超时，避免业务错误被包装为 ExceptionGroup。
        if timed_out:
            raise SRACliError(
                f"SRA 任务超过 {timeout_minutes} 分钟未结束，已终止命令行进程"
            )
        return _outcome(state, getattr(process, "returncode", None))
    except asyncio.CancelledError:
        # 外部 task.cancel() 没有设置轮询标志时仍须停止本轮 CLI，之后才能释放配置读锁。
        if await manager.is_running():
            await manager.kill()
        raise
    finally:
        await manager.clear()


async def _finish_readers(streams: list[asyncio.Task[None]]) -> None:
    """先给读者读完管道剩余输出，再取消尚未结束的读取。

    SRA 拉起的游戏会继承标准输出句柄：CLI 退出后管道可能迟迟不关闭，
    不能一直等 EOF，否则任务会在游戏结束时才收尾。
    """
    _, pending = await asyncio.wait(streams, timeout=1.0)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _outcome(state: _RunState, exit_code: int | None) -> Outcome:
    """把 ``task status --json`` 的结果映射成本插件的用户状态。"""
    status = state.status.get("status")
    error = str(state.status.get("error") or "")
    if status in TERMINAL_STATES:
        return Outcome(str(status), error)
    if exit_code not in (None, 0):
        if state.decode_error:
            raise SRACliError(
                f"SRA 命令行解码失败，请检查配置文件编码（代码 {exit_code}）"
            )
        raise SRACliError(f"SRA 命令行异常退出（代码 {exit_code}）")
    raise SRACliError("未读取到 SRA 任务结果，请检查 SRA 日志确认任务是否执行")


async def _read_stdout(stream: Any, state: _RunState) -> None:
    """收集 ``--json`` 状态响应；其余普通输出不进入任务日志。"""
    if stream is None:
        return
    while True:
        line = await _readline(stream)
        if line is None:
            return
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and "status" in data:
            state.status = data


async def _read_stderr(
    stream: Any, on_unit: Callable[[str], Awaitable[None]], state: _RunState
) -> None:
    """仅读取进度和已知异常类型，避免将可能含凭据的堆栈写入日志。"""
    if stream is None:
        return
    while True:
        line = await _readline(stream)
        if line is None:
            return
        if line.startswith("UnicodeDecodeError:"):
            state.decode_error = True
            continue
        match = _LOG_LINE.match(line)
        message = match.group(2) if match else line
        if message.startswith(_UNIT_LINE):
            unit = display_unit(message[len(_UNIT_LINE) :])
            if unit:
                await on_unit(unit)


async def _readline(stream: Any) -> str | None:
    """读一行并解码；管道关闭或解码失败时按结束处理。"""
    try:
        raw = await stream.readline()
    except (ValueError, OSError):
        return None
    if not raw:
        return None
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw)
    return _ANSI.sub("", text).rstrip()
