<!-- auto-mas:i18n
{
  "display_name_i18n": {
    "zh_CN": "SRA 专项",
    "en": "SRA",
    "ja": "SRA"
  },
  "description_i18n": {
    "zh_CN": "按上游方案调度 StarRailAssistant（纯直控）",
    "en": "Run a saved StarRailAssistant plan (direct control)",
    "ja": "保存済みの StarRailAssistant プランを実行（直接制御）"
  },
  "tags_i18n": {
    "zh_CN": ["星穹铁道", "SRA"],
    "en": ["Honkai: Star Rail", "SRA"],
    "ja": ["崩壊:スターレイル", "SRA"]
  }
}
-->

# auto-mas-sra-adapter

AUTO-MAS 的 StarRailAssistant（SRA）纯直控插件。参照 [issue #2425](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues/2425) 的方向：AUTO-MAS 只负责调度与调用，不再管理游戏路径、账号密码和玩法细项。

## 职责边界

| 能力 | 归属 |
| --- | --- |
| 游戏路径、启游、切号、云游戏 | SRA（在 SRA 桌面端中配置） |
| 日常、差分宇宙、货币战争等玩法 | SRA 方案（`%APPDATA%\SRA\configs\<方案名>.json`） |
| 跨游戏定时调度、队列编排 | AUTO-MAS |
| 调用方案、退出码/状态判定、超时停止 | 本插件 |
| 看门狗、重试、通知推送 | `auto-mas-core` / AUTO-MAS 底座 |

## 使用

1. 在 SRA 桌面端或服务端 WebUI 中配置好账号与玩法，保存为一个方案。
2. 插件中心启用 `sra_adapter`。
3. 新建 `SRA` 托管，在「运行方式」中选择控制方式：
   - **命令行（默认）**：填写本机 SRA CLI 程序，如 `sra-cli.exe`；打包版可填 `python.exe`，并在「程序参数」中填写 `main.py`。
   - **服务端（第二种方式）**：填写 SRA Server 地址（默认 `http://127.0.0.1:5073`），需要时启用自动启动（复用上面的命令行程序拉起 `serve`）。
4. 新建账号：只选择 **方案名**（下拉读取 `%APPDATA%\SRA\cache.json` 的 `ConfigNames`）。
5. 建调度任务运行。

账号页的「打开 SRA 配置界面」按钮按运行方式打开对应界面：命令行方式启动与命令行程序同目录的 `SRA.exe` 桌面端，服务端方式在服务就绪后用浏览器打开 WebUI。

- 命令行方式在任务进程内执行 `run <方案名>+task status --json`，按 SRA 自己输出的最终状态判定完成/失败/停止；用户停止或超时会终止该命令行进程。
- 服务端方式调用 `POST /api/task/run {"configName": "<方案名>"}`，轮询 `/api/task/status`；用户停止或超时会调用 `/api/task/stop`。
- 两种方式都只使用 SRA 的公开入口，不读写、不覆写 SRA 配置文件。

## 说明

- 命令行方式依赖 SRA CLI 输出结果，方案名会先与本机 `cache.json` 校验，避免方案写错时被当成“已完成”。
- 服务端方式在未运行且填写了命令行程序路径时自动拉起（默认 `serve --no-admin`），插件停用/应用退出时回收自己启动的实例。
- SRA 与本插件需在同一台 Windows 机器上；方案中的凭据由 SRA 自己用 DPAPI 管理，插件不接触账密。
- 方案下拉读取本机 `cache.json`；服务端部署在其他机器时仍可手动填写方案名（下拉可能为空）。
- “跑完不关游戏”等收尾行为在 SRA 方案里设置，插件不做二次覆写。

## 发布

发布标签与包版本一致时，GitHub Actions 在 `pypi` 环境构建并发布 `auto-mas-sra-adapter`。


## 从旧 HSR 托管升级

支持拆分迁移的宿主按原任务分工生成 SRA 或三月七托管，并同步调整队列。没有账号或未选择任何任务时，两份托管都会保留。迁移账号初始停用。请在上游确认账号和玩法，再回到托管选择对应方案后启用。原件保存在宿主的 `config/legacy-hsr-plugin/`，旧登录凭据不会写入上游。

## 失败回放

安装并启用 OBS 回放工具后，可在托管设置中开启失败回放。新托管默认关闭。桌面分身不会录制主桌面。
