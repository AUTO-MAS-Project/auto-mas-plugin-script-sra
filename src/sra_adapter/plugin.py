"""注册 SRA 专项类型。"""

from __future__ import annotations

from auto_mas_core import ScriptAdapterPlugin, ScriptTypeDecl, TaskMode, plugin_route
from auto_mas_core.host.models_schema import ComboBoxItem, ComboBoxOut

from .cli import cached_config_names
from .config import SRAConfig, SRAUserConfig
from .expander import SRAExpander
from .server import shutdown_server
from .session import session_reason


class SRAAdapterPlugin(ScriptAdapterPlugin):
    """纯直控：按账号绑定的 SRA 方案名调用上游执行。"""

    wants = ("obs.save_replay",)
    script_type_key = "SRA"
    decl = ScriptTypeDecl(
        activity_game="starrail",
        script_type=SRAConfig,
        user_type=SRAUserConfig,
        expander_class=SRAExpander,
        supported_modes=(TaskMode.AUTO_PROXY,),
        execution_session_check=session_reason,
    )

    @plugin_route("/options/sra_configs")
    def list_configs(self) -> ComboBoxOut:
        """从 SRA 缓存列出方案名，供账号页下拉选择。"""
        names = cached_config_names()
        return ComboBoxOut(
            data=[ComboBoxItem(value=name, label=name) for name in names]
        )

    async def on_disable(self) -> None:
        """停用插件时回收由插件启动的 SRA Server。"""
        await shutdown_server()

    async def on_unload(self) -> None:
        """卸载插件时回收由插件启动的 SRA Server。"""
        await shutdown_server()

    async def on_teardown(self) -> None:
        """应用退出时回收由插件启动的 SRA Server。"""
        await shutdown_server()
