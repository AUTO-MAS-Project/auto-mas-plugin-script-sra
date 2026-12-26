"""注册 SRA 专项类型。"""

from __future__ import annotations

from auto_mas_core import (
    ScriptAdapterPlugin,
    ScriptTypeDecl,
    TaskMode,
)

from .config import SRAConfig, SRAUserConfig
from .expander import SRAExpander
from .profiles import RESTORE, SHARED_RESTORE
from .server import shutdown_server
from .session import session_reason
from .stages import SRAPluginConfig, StageService, router


class SRAAdapterPlugin(ScriptAdapterPlugin):
    """注册共享与独立配置的 SRA 托管。"""

    config_class = SRAPluginConfig
    api_router = router
    provides_services = {"sra.stages": "stage_options"}
    wants = ("obs.save_replay",)
    script_type_key = "SRA"
    decl = ScriptTypeDecl(
        activity_game="starrail",
        script_type=SRAConfig,
        user_type=SRAUserConfig,
        expander_class=SRAExpander,
        supported_modes=(
            TaskMode.AUTO_PROXY,
            TaskMode.SCRIPT_CONFIG,
            TaskMode.SCRIPT_VIEW,
        ),
        execution_session_check=session_reason,
        restore_pools=(RESTORE, SHARED_RESTORE),
    )

    async def on_enable(self) -> None:
        assert isinstance(self.config, SRAPluginConfig)
        self.stages = StageService(self.config)

    async def stage_options(self, script: SRAConfig, refresh: bool):
        return await self.stages.read(script, refresh)

    async def on_disable(self) -> None:
        """停用插件时回收由插件启动的 SRA Server。"""
        await shutdown_server()

    async def on_unload(self) -> None:
        """卸载插件时回收由插件启动的 SRA Server。"""
        await shutdown_server()

    async def on_teardown(self) -> None:
        """应用退出时回收由插件启动的 SRA Server。"""
        await shutdown_server()
