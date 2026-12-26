"""从托管指定的 SRA 读取公开副本列表，缓存只归当前插件所有。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from auto_mas_core import (
    Config,
    ConfigGroup,
    JsonDictString,
    Plugin,
    PluginConfig,
    UiVisibility,
    ui,
)
from auto_mas_core.host.models_schema import OutBase
from fastapi import APIRouter
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .cli import SessionCommand, SRACliError, session_command
from .config import SRAConfig


class Level(BaseModel):
    id: int
    name: str = Field(min_length=1)
    result: str = ""


class Category(BaseModel):
    name: str = Field(min_length=1)
    cost: int = Field(ge=0)
    max_count: int = Field(ge=1)
    levels: list[Level] = Field(min_length=1)


class Strategy(BaseModel):
    """仅缓存 SRA 公开的名称及文件标识，不留存攻略码或阵容。"""

    file: str = Field(min_length=1)
    title: str


class Catalog(BaseModel):
    checked_at: float
    stages: dict[str, Category] = Field(min_length=1)
    strategies: list[Strategy] | None = None


_cache = TypeAdapter(dict[str, Catalog])


class StageCache(ConfigGroup):
    content: JsonDictString = Field(
        default="{}", description="各安装目录的开拓力关卡与货币战争攻略"
    )


class SRAPluginConfig(PluginConfig):
    stage_cache: Annotated[StageCache, ui(visibility=UiVisibility.HIDE)] = Field(
        default_factory=StageCache
    )


class StageQuery(BaseModel):
    script_id: UUID
    refresh: bool = False


class StageResult(OutBase):
    data: dict[str, Category] = Field(default_factory=dict)
    stale: bool = False
    strategies: list[Strategy] = Field(default_factory=list)


# 部分整合包没有自动注册副本命令。显式加载 SRA 自带命令集，调用公开的关卡和攻略列表命令。
_QUERY = """
import os, sys
sys.path.insert(0, os.getcwd())
import tasks.taskcli
from SRACore.__main__ import main
main()
"""


async def fetch_catalog(command: SessionCommand) -> Catalog:
    with TemporaryDirectory(prefix="mas-sra-stages-") as temp:
        options = replace(command, app_data=Path(temp)).options()
        process = await asyncio.create_subprocess_exec(
            str(command.program),
            "-B",
            "-X",
            "utf8",
            "-c",
            _QUERY,
            "--inline",
            "--no-admin",
            **options,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(30):
                output, _ = await process.communicate(
                    b"tpconfig --json\nstrategy list --json\nquit\n"
                )
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode:
        raise SRACliError("SRA 关卡查询失败")
    return parse_catalog(output)


def parse_catalog(output: bytes) -> Catalog:
    stages, strategies = None, None
    for line in output.splitlines():
        if not line.startswith(b"{"):
            continue
        try:
            response = json.loads(line)
        except ValueError:
            continue
        if not isinstance(response, dict) or response.get("success") is not True:
            continue
        data = response.get("data")
        if isinstance(data, dict) and data:
            stages = data
        elif isinstance(data, list):
            strategies = data
    if not stages:
        raise SRACliError("SRA 未返回关卡列表")
    return Catalog(checked_at=time.time(), stages=stages, strategies=strategies)


def _result(catalog: Catalog, *, stale: bool = False) -> StageResult:
    return StageResult(
        data=catalog.stages, strategies=catalog.strategies or [], stale=stale
    )


class StageService:
    def __init__(self, config: SRAPluginConfig):
        self.config = config
        self.lock = asyncio.Lock()

    async def read(self, script: SRAConfig, refresh: bool) -> StageResult:
        command = session_command(script.runtime)
        key = os.path.normcase(str(command.main_py.resolve()))
        requested = time.time()
        async with self.lock:
            try:
                entries = _cache.validate_json(self.config.stage_cache.content)
            except ValidationError:
                entries = {}
            cached = entries.get(key)
            if (
                cached
                and cached.strategies is not None
                and (
                    cached.checked_at >= requested
                    or (
                        not refresh
                        and requested - cached.checked_at < 86400
                        and command.main_py.stat().st_mtime <= cached.checked_at
                    )
                )
            ):
                return _result(cached)
            try:
                fresh = await fetch_catalog(command)
            except (OSError, SRACliError, ValidationError):
                if cached:
                    return _result(cached, stale=True)
                raise
            if fresh.strategies is None and cached and cached.strategies is not None:
                # 部分命令失败时不能用空响应抹掉上次成功获取的攻略。
                return _result(cached, stale=True)
            entries[key] = fresh
            self.config.stage_cache.content = _cache.dump_json(entries).decode()
            await self.config.commit()
            return _result(fresh, stale=fresh.strategies is None)


router = APIRouter(prefix="/api/plugin/sra_adapter", tags=["SRA"])


@router.post("/stages", response_model=StageResult)
async def stage_options(body: StageQuery) -> StageResult:
    """只接受宿主中的托管 ID，不接收页面提供的程序路径或命令。"""
    script = Config.ScriptConfig.get(body.script_id)
    if not isinstance(script, SRAConfig):
        return StageResult(code=404, status="error", message="SRA 托管不存在")
    try:
        return await Plugin.services.require("sra.stages")(script, body.refresh)
    except (OSError, SRACliError, ValidationError):
        return StageResult(code=503, status="error", message="无法获取 SRA 关卡")
