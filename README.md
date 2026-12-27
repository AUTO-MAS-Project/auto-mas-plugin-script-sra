<!-- auto-mas:i18n
{
  "display_name_i18n": {
    "zh_CN": "SRA 专项",
    "en": "SRA",
    "ja": "SRA"
  },
  "description_i18n": {
    "zh_CN": "按账号管理 SRA 共享和独立配置，编排切号、日常与周常任务",
    "en": "Manage shared and individual SRA settings, sign-in, daily tasks and weeklies",
    "ja": "SRA の共有・個別設定とアカウント切替、日課、週課を管理"
  },
  "tags_i18n": {
    "zh_CN": [
      "星穹铁道",
      "SRA"
    ],
    "en": [
      "Honkai: Star Rail",
      "SRA"
    ],
    "ja": [
      "崩壊:スターレイル",
      "SRA"
    ]
  }
}
-->

<h1 align="center">AUTO-MAS · SRA 专项</h1>

<p align="center">通过 StarRailAssistant 安排《崩坏：星穹铁道》的日常和周常任务。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-script-sra?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-script-sra?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-script-sra?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-script-sra?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-script-sra/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-sra-adapter/"><img alt="PyPI" src="https://img.shields.io/pypi/v/auto-mas-sra-adapter?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-script-sra?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Shasnow](https://github.com/Shasnow)
<!-- maintainers:end -->

## 功能介绍

为各账号选择共享或独立的 SRA 基础配置，分别保存登录设置、任务和周常进度。可以在本机运行，也可以连接 SRA Server。SRA 使用 Default 方案执行登录和游戏任务，AUTO-MAS 按账号记录运行结果。

## 首次使用

在插件中心启用 SRA 专项，新建托管后按以下步骤配置。

1. 在托管页选择 **SRA 所在目录**。官方完整包会自动识别命令行、内置 Python 和桌面程序。使用源码版时，目录留空，在「高级启动设置」中填写 Python 程序和 main.py 路径。
2. 本机运行时，在「游戏管理」添加 Windows 进程客户端，指定星穹铁道的游戏程序。先在托管页选择游戏和设备，再为每个账号选择「继承托管」或单独指定另一套游戏和设备。
3. 在账号页选择游戏服务器、填写账号 ID 和密码。旧账号缺少区服记录时默认国服，B 服和国际服账号请在首次运行前改为实际区服。两项均留空时沿用 SRA 的登录设置。选择「共享配置」或「独立配置」，两种来源分别保存。共享配置共用基础玩法与启动设置，登录凭据、任务配置和周常进度始终按账号隔离。
4. 关闭已打开的 SRA。托管卡片的「前往配置」编辑共享方案，账号页的配置入口按当前来源编辑。请先在 SRA 保存 Default，再回到 MAS 点击「保存并关闭」。下拉菜单中的「查看配置」不会回写，普通关闭或超时也不会保存。
5. 开启「覆写常规配置」时，在账号页选择任务。关闭时由 SRA 执行 Default 中启用的玩法。两种模式都按账号启动和退出游戏。按 Ctrl+S 保存。

本机 CLI 启动前，插件在内存中合并基础配置和账号覆写，用当前 Windows 用户的 DPAPI 加密新填的账号 ID 和密码，再一次性替换运行用的 `Default.json`。加密失败会在写入前停止。独立运行的 SRA Server 请使用包含上游修复的版本。

### 调度规则

MAS 在托管触发时按派发顺序逐账号执行。未启用或剩余天数为 0 的账号直接跳过。每次进入账号时，以该账号所选区服的 04:00 为分界确定本轮所属游戏日和周。跨过重置时间时，本轮仍按进入账号时的日期结算。

- 每日代理次数上限只拦截队列任务。直接运行可以绕过次数上限，成功后同样计入当天次数。默认 0 表示不限。
- 整轮成功才累计一次代理。每个游戏日第一次成功时，剩余天数大于 0 才扣一天。-1 表示无限。跳过、失败和取消不扣天数。
- 开启常规覆写时，按「启动与切号 → 历战余响 → 开拓力 → 日常与奖励 → 旷宇纷争 → 退出游戏」执行，略过关闭或未到期的玩法。没选出任何玩法时整轮跳过。页面把周常放在一起，执行时先让历战余响使用开拓力。
- 关闭常规覆写时，SRA 整套运行 Default。MAS 不拆分玩法，不按 MAS 的周常排期筛选，也不更新 MAS 的周常完成标记。
- 单账号总时限默认 180 分钟，包含准备、切号、重试和退出。分项模式下，周常每次尝试默认限时 90 分钟，其余步骤每次 30 分钟。时限为 0 表示取消对应限制。
- 最大尝试次数默认 3，包含首次执行。已保存的次数保持不变，设为 1 时不重试。只有 SRA 明确返回失败才重试。每次重试先退出游戏，再重新启动并登录。分项模式只重跑失败项，整套模式重新执行 Default。重登失败也占用一次尝试，退出失败则停止。

**本机 CLI 任务只临时使用 Default。** 启动前保留原始配置目录与方案索引，任务结束、失败、超时或取消后原样放回。若进程意外中断，下次主桌面接管会先恢复原件。编辑和运行期间请不要另开 SRA。只有通过 MAS 首次编辑并保存时才会整理多方案列表，优先使用 Default，没有时采用当前方案，原有多方案目录和索引保存在 %APPDATA%\SRA\.mas-before-*。无法确认当前方案时会停止。

MAS 玩法存档位于 `data/<托管 ID>/<Default 或账号 ID>/ConfigFile/`。托管页的「配置恢复」只恢复共享基础方案。账号页的「配置恢复」可恢复基础玩法和该账号的区服、任务设置，恢复共享配置会影响使用它的所有账号。登录凭据单独保存在账号目录，不参与共享和恢复预览。请妥善保管本机数据和备份。

### 配置生效顺序

1. **配置来源**决定编辑和运行的基础文件。共享来源读取托管的 Default，独立来源读取当前账号的副本。首次使用可从 SRA 当前的 Default 初始化。另一个来源已有的配置不随切换改变。
2. **基础覆写**只作用于运行副本。本机运行始终使用当前账号实际取得的设备路径，忽略 SRA 全局路径。填写账号 ID 和密码后，MAS 会覆写登录信息。两者均未填写时沿用本账号保存的登录信息。启动和退出游戏始终启用，原方案中的关机、注销、休眠、登出和退出应用选项在本次运行中关闭。
3. **常规覆写**开启时按账号选择的任务逐项运行。「任务配置」中各项设置直接生效，包括未勾选的选项。关闭「覆写常规配置」后，按所选 SRA 基础配置执行，MAS 保存的选项仍然保留。
4. **运行结束**后丢弃工作副本。只有首次导入和显式编辑会保存基础配置。账号备份记录来源、基础文件、常规覆写开关和任务选项。跨来源恢复会切换来源，恢复共享基础文件会影响其他共享账号。恢复不会替换登录凭据、游戏绑定或周常进度。

#### 游戏绑定的范围

- 本机 CLI 与本机 SRA Server 都要选择游戏和设备。托管未选时整轮无法派发，账号「未选择」时该账号无法执行。切换共享或独立配置、关闭常规覆写，都不会改变游戏绑定。
- 「继承托管」跟随托管的游戏和设备。托管改为账号已独立选择的游戏时，该账号自动改为继承。SRA 直接启动游戏，不使用 MAS 启动器参数。游戏服务器属于账号基础覆写，国服、B 服、国际服亚洲、欧洲、美洲、台港澳均由 MAS 指定。关闭常规覆写仍会按账号选服。
- 使用异机 SRA Server 时，托管和账号均需取消本机绑定，在远端配置游戏路径。
- 同一任务不能同时占用两个互斥客户端。本机托管开始前请退出已打开的游戏。SRA 按进程名识别游戏，不能指定已有窗口。若检测到残留游戏进程，插件会阻止账号交接，以免串号。

正常执行时，同一账号的各项玩法复用一次启动的游戏。账号结束后由 SRA 退出游戏，下一个账号重新启动，最后一个账号结束后同样退出。任务明确失败且重试耗尽时会尝试退出。手动停止、超时或连接中断时不追加退出命令。

### 日常与周常

| 顺序 | 设置 |
| --- | --- |
| 历战余响 | 在「任务配置 → 历战余响」选择关卡、挑战次数和是否使用支援角色。只在执行该周常时临时切换关卡。 |
| 开拓力、日常与奖励 | 开启常规覆写后，在「任务配置 → 开拓力」中添加关卡、调整顺序并设置每轮次数和轮数。自动模式由 SRA 按剩余开拓力分配次数。启用历战余响周常后，日常列表中已有的历战余响会自动跳过。 |
| 旷宇纷争 | 按需启用差分宇宙、货币战争，分别设置模式、次数和积分已满时是否跳过。差分宇宙可选秘技速刷，货币战争可选难度和攻略。两项共用一个周常完成记录。 |

开启常规覆写时，两项周常按账号分别记录，所选区服每周一 04:00 重置。起始日是本周最早可执行的日期。例如选周三，周三没触发托管，周五首次运行仍会执行。每项周常收到 SRA 的完成结果后立即保存，后续步骤失败、切换配置来源也不会重复执行。需要重跑时可在该账号重置对应周常进度。

关卡和攻略分别来自托管目录内 SRA 的 `tpconfig --json` 和 `strategy list --json`。列表按安装目录在插件配置中缓存一天，可手动刷新。刷新失败时保留已有列表。服务端模式也需要本机 SRA 目录，请保持本机与服务端的关卡和攻略一致。

开启常规覆写后，不再读取旧版的 `Echo.json`，原文件会保留。请在 MAS 里重新选择历战余响关卡。到期的历战余响未选关卡或货币战争未选攻略时，会在启动游戏前提示。关闭常规覆写则按原 SRA 方案执行。

常规覆写启用后仅运行 MAS 列表中的指定关卡，空列表不沿用原方案的关卡。培养目标与多倍活动仍由 SRA 按设置处理。

### 服务端

在「高级启动设置」切换至服务端，填写 SRA Server 地址和访问令牌，默认地址为 http://127.0.0.1:5073。自动拉起需要选择本机 SRA 目录。服务端接口无法确认桌面当前方案，需预先存在 Default。插件只操作远端 Default，保留其他方案。编辑时请在 WebUI 保存 Default 后，回到 MAS 点击「保存并关闭」。托管运行需要启用鉴权。远程交接以 SRA 的退出结果为准，无法确认时会阻止本轮后续账号执行。更换地址或令牌后需要重新保存配置。

### 桌面分身与本地多用户

运行桌面由 MAS 托管或队列指定。子会话和本地多用户支持原版 SRA 本地命令行或 Python + main.py，支持游戏绑定、账号登录、切号、历战余响与失败重启。HTTP 服务和云游戏不能用于非主会话。

非主会话在目标 Windows 用户的临时目录运行 Default，结束时清理。已有 MAS 存档优先。首次导入基础玩法时不复制该桌面原方案的登录凭据，切号请在 MAS 账号页设置。目标用户原有方案与设置保持不变。

SRA 按进程名查找游戏，同一台电脑不能跨桌面并行运行星穹铁道。启动前检测到游戏仍在运行，或任务交接时发现其他会话、多个游戏进程或绑定路径不符，插件会停止派发命令。执行期间请勿手动在其他桌面启动游戏。

### 重试与报告

本地命令行在运行副本中关闭 SRA 内置重试。整套运行 SRA Server 时，若服务端已开启内置重试，插件通过设置接口临时关闭并在结束时恢复。服务端断连或进程异常中断后请核对该设置。

账号结束后，LogFlow 将完成、跳过、重试与失败节点汇总为完成详情和统计通知。任务成败以 SRA 命令行或服务端返回的状态为准。日志分析不可用时保留任务摘要。

### 从旧 HSR 托管升级

支持拆分迁移的宿主按原任务分工生成 SRA 或三月七托管，并同步调整队列。迁移账号初始停用。请在账号页编辑 SRA 配置并确认登录和玩法后再启用。原件保存在宿主的 `config/legacy-hsr-plugin/`，旧登录凭据不会写入上游。

### 失败回放

安装并启用 OBS 回放工具后，可在托管设置中开启失败回放。新托管默认关闭。桌面分身不会录制主桌面。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。插件源码位于 [src](https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/tree/main/src)，SDK 和第三方依赖见 [pyproject.toml](https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/blob/main/pyproject.toml)。历次更新见[更新日志](https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/blob/main/CHANGELOG.md)。

<details>
<summary>开发、测试与发布说明</summary>

### 开发

账号页使用宿主动态表单，仅任务区域由插件绘制。在 frontend 目录依次运行 `npm ci`、`npm run typecheck`、`npm run build` 和 `npm test`，将产物与清单一起打包。托管页由宿主按字段声明自动生成。

### 发布

发布标签与包版本一致时，GitHub Actions 在 `pypi` 环境构建并发布 `auto-mas-sra-adapter`。

</details>

## 关于

### 特别鸣谢

- 感谢 StarRailAssistant 开发者维护桌面程序、命令行和服务端接口。

### 贡献者

感谢以下贡献者对本项目做出的贡献

<a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-script-sra/graphs/contributors">

  <img src="https://contrib.rocks/image?repo=AUTO-MAS-Project/auto-mas-plugin-script-sra" />

</a>

### Star History

[![仓库 Star 趋势](https://api.star-history.com/chart?repos=AUTO-MAS-Project/auto-mas-plugin-script-sra&type=date)](https://www.star-history.com/?repos=AUTO-MAS-Project/auto-mas-plugin-script-sra&type=date)

### 官方社区

欢迎加入 AUTO-MAS 项目组官方社群！

- QQ 交流群：[957750551](https://qm.qq.com/q/bd9fISNoME)
- QQ 开发者交流群：[1094208135](https://qm.qq.com/q/MJYbfjwScM)
- Telegram：[@AUTO_MAS_top](https://t.me/AUTO_MAS_top)
