"""宿主契约、目标用户文件、服务端隔离与原来的运行路径。"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from auto_mas_core.adapters.script import ExecutionSessionCheckContext
from auto_mas_core.execution_session import ExecutionSessionSpec
from auto_mas_core.utils import dpapi_decrypt

from sra_adapter import PLUGIN, cli, client, expander, session, workspace
from sra_adapter.config import SRAConfig, SRAUserConfig
from sra_adapter.profiles import Profiles
from sra_adapter.schedule import Outcome, Task, build_steps

ECHO_CHOICE = json.dumps({"id": 9, "name": "坏灭的喜剧", "category": "历战余响"})


def config(mode="cli"):
    cfg = SRAConfig.build()
    cfg.instance.exe_path = sys.executable
    cfg.instance.arguments = "main.py"
    cfg.instance.run_mode = mode
    return cfg


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["main", "child_session", "local_user"])
@pytest.mark.parametrize("mode", ["server", "cli"])
async def test_registered_host_contract(target, mode, tmp_path, monkeypatch):
    # CI 的解释器在仓库内。独立宿主工作目录使它符合外部脚本的路径校验。
    monkeypatch.chdir(tmp_path)
    spec = ExecutionSessionSpec.resolve(
        "local_user:alice" if target == "local_user" else target
    )
    expected = None if target == "main" or mode == "cli" else "unsupported_config"
    ctx = ExecutionSessionCheckContext(spec)
    cfg = config(mode)
    assert await PLUGIN.decl.execution_session_reason(cfg, ctx) == (
        None if target == "main" else "unsupported_config"
    )
    cfg.game.game_id, cfg.game.device_id = uuid4(), uuid4()
    assert await PLUGIN.decl.execution_session_reason(cfg, ctx) == expected


@pytest.mark.parametrize(
    "program,args,allowed",
    [
        ("sra-cli.exe", "", True),
        ("python.exe", "main.py", True),
        ("python.exe", '"C:\\SRA\\main.py"', True),
        ("python.exe", "-m SRACore", False),
        ("", "", False),
        ("sra-cli.exe", "serve --port 5080", False),
        ("python.exe", "-c x", False),
    ],
)
def test_non_main_modes_only_start_normal_cli(program, args, allowed, tmp_path):
    cfg = config()
    if program:
        program = tmp_path / program
        program.touch()
    cfg.instance.exe_path, cfg.instance.arguments = program, args
    assert session.cli_prefix_supported(cfg) == allowed


def worker(mode="cli"):
    script = config(mode)
    user = SRAUserConfig.build()
    owner = SimpleNamespace(
        remote_game_pending=False,
        script_config=script,
        record_user_state=AsyncMock(),
        script_info=SimpleNamespace(),
        task_info=SimpleNamespace(info=SimpleNamespace(status="running")),
        context=SimpleNamespace(with_params=lambda _: None),
    )
    info = SimpleNamespace(
        info=SimpleNamespace(params={}),
        add_log_record=AsyncMock(),
        record_log_analysis=AsyncMock(),
        set_completion_details=Mock(),
        set_state=AsyncMock(),
    )
    w = expander.SRAWorker(expander=owner, user=info, config=user)
    # 这些执行用例从 main_logic 开始，模拟账号预检已经取得的本地游戏路径。
    if mode == "cli":
        w.game_path = Path("StarRail.exe")
    return w


@pytest.mark.asyncio
async def test_worker_rejects_http_even_when_host_state_changes(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    w = worker("server")
    w.expander.script_config.server.url = "http://example.test:5073"
    w.expander.script_config.server.access_token = "test"
    assert await w.check() is None
    monkeypatch.setattr(expander, "is_worker", lambda: True)
    send = AsyncMock()
    monkeypatch.setattr(workspace, "ensure_server_running", send)
    await w.main_logic()
    send.assert_not_awaited()
    w.expander.record_user_state.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("quick", [True, False])
@pytest.mark.parametrize("cloud", [None, "cloudGame.enabled", "isCloudDirectEnabled"])
async def test_worker_isolates_login_and_uses_managed_game(
    monkeypatch, tmp_path, quick, cloud
):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    monkeypatch.setattr(expander, "is_worker", lambda: True)
    monkeypatch.setattr(expander, "check_game", lambda *a, **kw: None)
    monkeypatch.setattr(
        session,
        "session_command",
        lambda _: cli.SessionCommand(tmp_path / "python.exe", tmp_path / "main.py"),
    )
    from sra_adapter.profiles import read, write

    settings = {"general": {"isRetryOnTaskFailure": True}}
    if cloud:
        settings["general"][cloud] = True
    plan = {
        "startGame": {"enabled": True, "username": "local"},
        "missionAccomplished": {"shutdown": True},
    }
    write(root / "settings.json", settings)
    write(root / "configs/Default.json", plan)
    w = worker()
    w.script_info.info = SimpleNamespace(
        execution_session=ExecutionSessionSpec.resolve(
            "child_session" if quick else "local_user:alice"
        )
    )
    user = w.user_config
    user.info.if_quick_config = quick
    user.info.server = "america"
    user.info.id, user.info.password = "example", "dummy"
    user.schedule.power = False
    user.schedule.mail = False
    user.schedule.echo_day = "mon"
    user.schedule.echo_stage = ECHO_CHOICE
    store = Profiles(w.expander.script_config, user)

    async def invoke(instance, *, command, task, **kwargs):
        copy = Path(command.options()["env"]["APPDATA"]) / "SRA"
        assert copy.is_relative_to(root) and copy != root
        options = read(copy / "configs/Default.json")
        assert options["startGame"]["game.path"] == "StarRail.exe"
        assert options["startGame"]["game.useGlobalPath"] is False
        assert options["startGame"]["game.channel"] == 2
        assert options["startGame"]["game.server"] == 2
        assert dpapi_decrypt(options["startGame"]["username"]) == "example"
        assert dpapi_decrypt(options["startGame"]["password"]) == "dummy"
        assert options["missionAccomplished"]["exitGame"]
        assert not options["missionAccomplished"]["shutdown"]
        assert options["missionAccomplished"]["enabled"] == quick
        if quick:
            assert not options["receiveRewards"]["rewards.mail"]
        assert read(copy / "settings.json")["general"]["isRetryOnTaskFailure"] is False
        power = options.get("trailblazePower")
        assert bool(power) == (task == Task.POWER)
        if power:
            assert power["tasklist"][0]["id"] == "echo_of_war"
        return Outcome("completed")

    run = AsyncMock(side_effect=invoke)
    monkeypatch.setattr(expander, "run_plan", run)
    await w.main_logic()
    if cloud:
        assert "云游戏" in w.expander.record_user_state.await_args.kwargs["reason"]
        run.assert_not_awaited()
    else:
        w.user_info.set_state.assert_awaited_once_with(status="完成")
        assert [call.kwargs["task"] for call in run.await_args_list] == (
            [Task.START, Task.POWER, Task.REWARDS, Task.FINISH]
            if quick
            else [Task.RUN, Task.FINISH]
        )
        assert not store.login.exists()
        assert "username" not in store.load("main").get("startGame", {})
    assert read(root / "settings.json") == settings
    assert read(root / "configs/Default.json") == plan
    assert not list(root.glob(".mas-run-*"))


@pytest.mark.skipif(sys.platform != "win32", reason="真实 Windows 文件共享语义")
def test_worker_cleans_credentials_when_game_holds_cache_lock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    monkeypatch.setattr(
        session,
        "session_command",
        lambda _: cli.SessionCommand(Path(sys.executable), tmp_path / "main.py"),
    )

    with ExitStack() as handles:
        with session.local_workspace(
            config(), worker=True, running=True, has_main=True
        ) as (path, _, command):
            cache = command.app_data / "NVIDIA/ComputeCache/.gclock"
            cache.parent.mkdir(parents=True)
            handles.enter_context(cache.open("wb"))
            path.parent.mkdir(parents=True)
            path.write_text("{}", encoding="utf8")
        assert cache.exists()
        assert not path.exists()
        assert not (command.app_data / "SRA/settings.json").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="真实 Windows 文件共享语义")
def test_windows_lock_allows_upstream_read_but_refuses_changes(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text('{"version":4}', encoding="utf-8")
    with session._locked_json(path) as data:
        assert data == json.loads(path.read_text())
        with pytest.raises(OSError):
            path.write_text("{}")
        with pytest.raises(OSError):
            path.unlink()
    path.write_text("{}")


@pytest.mark.asyncio
async def test_result_and_cancel_target_only_worker_started_command(
    monkeypatch, tmp_path
):
    executable = tmp_path / "sra-cli.exe"
    executable.touch()
    cfg = config()
    cfg.instance.arguments = ""
    cfg.instance.exe_path = str(executable)
    entered = asyncio.Event()
    stdout = asyncio.StreamReader()
    stderr = asyncio.StreamReader()
    manager = SimpleNamespace(
        open_process=AsyncMock(),
        kill=AsyncMock(),
        clear=AsyncMock(),
        launched_process=SimpleNamespace(stdout=stdout, stderr=stderr, returncode=None),
    )

    async def running():
        entered.set()
        return True

    manager.is_running = running
    monkeypatch.setattr(cli, "ProcessManager", lambda: manager)
    task = asyncio.create_task(
        cli.run_plan(
            cfg.instance,
            task=Task.POWER,
            timeout_minutes=0,
            is_cancelled=lambda: False,
            on_unit=AsyncMock(),
        )
    )
    await asyncio.wait_for(entered.wait(), 2)
    stdout.feed_eof()
    stderr.feed_eof()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    manager.kill.assert_awaited_once()
    assert manager.open_process.call_args.args == (
        executable,
        "--no-admin",
        "-c",
        'single TrailblazePowerTask --config "Default"+task status --json',
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("isolated", [True, False])
async def test_real_process_manager_runs_direct_cli_in_its_environment(
    tmp_path, monkeypatch, isolated
):
    # 真子进程与 stdout/status 协议；该夹具不是实际 SRA 或 Windows 黑盒证据。
    entry = tmp_path / "main.py"
    marker = tmp_path / "observed.json"
    settings = tmp_path / "target-user/SRA/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"name":"星穹铁道"}', encoding="utf-8")
    monkeypatch.setenv("PYTHONUTF8", "0")
    entry.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "assert sys.flags.utf8_mode == 1\n"
        "settings = Path(os.environ['APPDATA']) / 'SRA/settings.json'\n"
        "assert json.loads(settings.read_text())['name'] == '星穹铁道'\n"
        "Path(os.environ['SRA_TEST_MARKER']).write_text(json.dumps([sys.argv[1:],os.environ['APPDATA']]))\n"
        "print(json.dumps({'data':{'status':'completed'}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path / "target-user"))
    monkeypatch.setenv("SRA_TEST_MARKER", str(marker))
    monkeypatch.chdir(tmp_path)
    cfg = config()
    monkeypatch.setattr(cli, "POLL_INTERVAL", 0.025)
    command = (
        cli.SessionCommand(Path(sys.executable), entry, settings.parents[1])
        if isolated
        else None
    )
    cfg.instance.arguments = f'"{entry}"'
    result = await cli.run_plan(
        cfg.instance,
        task=Task.POWER,
        timeout_minutes=1,
        is_cancelled=lambda: False,
        on_unit=AsyncMock(),
        command=command,
    )
    assert result.state == "completed"
    assert json.loads(marker.read_text()) == [
        [
            "--no-admin",
            "-c",
            'single TrailblazePowerTask --config "Default"+task status --json',
        ],
        str(tmp_path / "target-user"),
    ]


@pytest.mark.asyncio
async def test_cli_decode_failure_reports_cause_without_stderr_contents(
    tmp_path, monkeypatch
):
    entry = tmp_path / "main.py"
    entry.write_text(
        "import sys\nsys.exit('UnicodeDecodeError: sensitive-value')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "POLL_INTERVAL", 0.025)
    with pytest.raises(cli.SRACliError, match="解码失败") as error:
        await cli.run_plan(
            config().instance,
            task=Task.START,
            timeout_minutes=1,
            is_cancelled=lambda: False,
            on_unit=AsyncMock(),
            command=cli.SessionCommand(Path(sys.executable), entry),
        )
    assert "sensitive-value" not in str(error.value)


def test_resolve_real_cli_from_official_package_or_direct_python(tmp_path):
    launcher = tmp_path / "SRA-cli.exe"
    launcher.touch()
    cfg = config()
    cfg.instance.arguments = ""
    cfg.instance.exe_path = str(launcher)
    with pytest.raises(cli.SRACliError):
        cli.session_command(cfg.instance)
    bundled_python = tmp_path / "python" / "python.exe"
    bundled_python.parent.mkdir()
    bundled_python.touch()
    main = tmp_path / "main.py"
    main.touch()
    cmd = cli.session_command(cfg.instance)
    assert (cmd.program, cmd.main_py, cmd.cwd) == (bundled_python, main, tmp_path)

    cfg.info.path = tmp_path
    cfg.instance.arguments = "ignored"
    (tmp_path / "SRA.exe").touch()
    assert cli.desktop_program(cfg.runtime.exe_path) == tmp_path / "SRA.exe"
    assert cli.session_command(cfg.runtime) == cmd
    assert session.cli_prefix_supported(cfg)

    direct_cfg = config()
    direct_cfg.instance.exe_path = str(bundled_python)
    direct_cfg.instance.arguments = str(main)
    direct_cmd = cli.session_command(direct_cfg.instance)
    assert (direct_cmd.program, direct_cmd.main_py, direct_cmd.cwd) == (
        bundled_python,
        main.resolve(),
        tmp_path,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_task", [Task.POWER, Task.COSMIC])
async def test_shared_weeklies_survive_restart_but_are_per_account(
    monkeypatch, tmp_path, failed_task
):
    """周常失败后从主配置退出，重跑仅跳过已成功的周常。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "app_data_directory", lambda: tmp_path / "SRA")
    monkeypatch.setattr(expander, "check_game", lambda *args, **kwargs: None)
    # 与已有的真实进程用例互补：实际读取各轮的 CLI 参数，而非模拟步骤构造。
    marker = tmp_path / "commands"
    entry = tmp_path / "main.py"
    entry.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"data=json.loads(Path({str(tmp_path / 'SRA/configs/Default.json')!r}).read_text(encoding='utf8'))\n"
        "assert data['missionAccomplished']['exitGame'] and not data['missionAccomplished']['shutdown']\n"
        "assert data['startGame']['enabled'] and data['startGame']['username']=='opaque'\n"
        "assert data['cosmicStrife']['divergentUniverse.enabled'] and not data['cosmicStrife']['currencyWars.enabled']\n"
        "if 'trailblazePower' in data:\n"
        "    assert data['trailblazePower']['tasklist'][0]['id']=='echo_of_war'\n"
        "    data['role']='echo'\n"
        f"path = Path({str(marker)!r})\n"
        "with path.open('a',encoding='utf-8') as out: out.write(data['role']+' '+sys.argv[-1]+'\\n')\n"
        f"state = 'failed' if {failed_task.value!r} in sys.argv[-1] else 'completed'\n"
        "print(json.dumps({'data': {'status': state}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "POLL_INTERVAL", 0.025)
    w = worker()
    script = w.expander.script_config
    script.run.run_times_limit = 1
    script.instance.exe_path = sys.executable
    script.instance.arguments = f'"{entry}"'
    account = {
        "source": "shared",
        "start_game": False,
        "exit_before": True,
        "finish_game": False,
    }
    payload = {
        "account": account,
        "schedule": {
            "power": False,
            "rewards": False,
            "echo_day": "mon",
            "echo_stage": ECHO_CHOICE,
            "cosmic_day": "mon",
        },
    }
    w.user_config = SRAUserConfig.build(payload=payload)
    await w.user_config.activate()
    w.user_config.info.remained_day = 2
    await w.user_config.commit()

    store = Profiles(script, w.user_config)
    store.save("main", {"role": "main", "startGame": {"username": "opaque"}})
    ticket = await w.user_config.lock_x()
    try:
        await w.main_logic()
    finally:
        await w.user_config.unlock(ticket)
    assert w.expander.record_user_state.await_args.kwargs["status"] == "异常"
    expected = [
        'main single StartGameTask --config "Default"+task status --json',
        'echo single TrailblazePowerTask --config "Default"+task status --json',
        'main single CosmicStrifeTask --config "Default"+task status --json',
        'main single MissionAccomplishTask --config "Default"+task status --json',
    ]
    if failed_task == Task.POWER:
        expected.pop(2)
    assert marker.read_text(encoding="utf-8").splitlines() == expected
    assert w.user_config.info.remained_day == 2
    restored = SRAUserConfig.build(payload=await w.user_config.to_dict())
    await restored.activate()
    now = datetime.now().astimezone()
    retry, _ = build_steps(restored, now)
    assert [item.task for item in retry] == (
        [Task.START, Task.POWER, Task.COSMIC, Task.FINISH]
        if failed_task == Task.POWER
        else [Task.START, Task.COSMIC, Task.FINISH]
    )
    other = SRAUserConfig.build(payload=payload)
    await other.activate()
    separate, _ = build_steps(other, now)
    assert [item.profile for item in separate] == [
        "main",
        "echo",
        "main",
        "main",
    ]


def test_week_starts_at_four_and_no_launch_before_due_day():
    w = worker()
    user = w.user_config
    user.info.mode = "independent"
    user.schedule.power = user.schedule.rewards = False
    user.schedule.cosmic_day = "wed"

    def at(iso):
        return build_steps(user, datetime.fromisoformat(iso + "+08:00"))[0]

    sunday = at("2026-12-28T03:59")
    assert [s.task for s in sunday] == [
        "StartGameTask",
        "CosmicStrifeTask",
        "MissionAccomplishTask",
    ]
    user.progress.cosmic = sunday[1].stamp
    assert not at("2026-12-28T03:59")
    assert not at("2026-12-28T04:00")
    assert not at("2026-12-30T03:59")
    assert [s.task for s in at("2026-12-30T04:00")] == [
        "StartGameTask",
        "CosmicStrifeTask",
        "MissionAccomplishTask",
    ]


@pytest.fixture
def remote(monkeypatch, tmp_path):
    import httpx

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(client, "POLL_INTERVAL", 0)
    w = worker("server")
    script = w.expander.script_config
    script.server.url = "http://example.test:5073"
    script.server.auto_start = False
    script.server.access_token = "test"
    w.user_config.info.mode = "independent"
    w.user_config.schedule.power = False
    api = SimpleNamespace(
        worker=w,
        calls=[],
        stopped=[],
        started=asyncio.Event(),
        result="completed",
        exit_result="completed",
        retry=True,
        retry_writes=[],
        config={"name": "Default", "version": 4, "startGame": {"username": "original"}},
        state={"session_id": "old", "status": "completed"},
    )

    async def respond(self, request, **kwargs):
        assert request.url.host == "example.test"
        path = request.url.path
        message = "success"
        data = None
        if path == "/api/settings":
            if request.method == "PUT":
                api.retry = json.loads(request.content)["general"][
                    "isRetryOnTaskFailure"
                ]
                api.retry_writes.append(api.retry)
                data = ["general.isRetryOnTaskFailure"]
            else:
                data = {"general": {"isRetryOnTaskFailure": api.retry}}
        elif path == "/api/configs":
            data = ["Default"]
        elif path == "/api/configs/Default":
            if request.method == "PUT":
                api.config = json.loads(request.content)
                message = "updated"
            else:
                data = api.config
        elif path == "/api/task/status":
            data = api.state.copy()
            if len(api.calls) > api.state.get("count", 0):
                api.state.update(
                    session_id="ours" if len(api.calls) == 1 else str(len(api.calls)),
                    count=len(api.calls),
                    status=api.exit_result
                    if api.calls[-1][0].get("taskName") == "MissionAccomplishTask"
                    else api.result,
                    mode="run"
                    if api.calls[-1][0].get("taskName") is None
                    else "single",
                    configs=["Default"],
                    error="login failed",
                )
            elif api.state["status"] == "running":
                api.started.set()
        elif path in ("/api/task/single", "/api/task/run"):
            assert ("taskName" in json.loads(request.content)) == path.endswith(
                "/single"
            )
            if path.endswith("/run"):
                assert api.retry is False
            api.calls.append((json.loads(request.content), api.config))
        elif path == "/api/task/stop":
            api.stopped.append(api.state["session_id"])
            api.state["status"] = "stopped"
        else:
            pytest.fail(path)
        return httpx.Response(
            200, json={"success": True, "data": data, "message": message}
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)

    async def editor(url):
        assert url == script.server.url
        api.config["startGame"] = {"username": "saved"}

    monkeypatch.setattr(workspace, "_web_editor", editor)
    return api


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True])
async def test_server_edit_run_ignores_previous_result_and_restores_default(
    monkeypatch, remote, failed
):
    w = remote.worker
    w.expander.script_config.run.run_times_limit = 1
    if failed:
        remote.result = "failed"
    await workspace.edit(w.expander.script_config, w.user_config)
    assert remote.config["startGame"]["username"] == "original"
    await w.main_logic()
    assert remote.config["startGame"]["username"] == "original"
    assert [c["taskName"] for c, _ in remote.calls] == (
        ["StartGameTask", "MissionAccomplishTask"]
        if failed
        else ["StartGameTask", "ReceiveRewardsTask", "MissionAccomplishTask"]
    )
    assert all(
        c["configName"] == "Default" and cfg["startGame"]["username"] == "saved"
        for c, cfg in remote.calls
    )
    assert remote.calls[-1][1]["missionAccomplished"]["exitGame"]
    if not failed:
        w.user_info.set_state.assert_awaited_once_with(status="完成")
        return
    failure = w.expander.record_user_state.await_args.kwargs
    assert failure["status"] == "异常" and "login failed" in failure["reason"]
    w.user_info.info.name = "test"
    w.user_info.info.status = "异常"
    w.user_info.logs = {}
    w.script_info.info = SimpleNamespace(name="script")
    notify = AsyncMock()
    monkeypatch.setattr(expander, "save_history", AsyncMock())
    monkeypatch.setattr(expander.Notify, "push_statistics_report", notify)
    await w.finish()
    assert w.user_config.info.last_result == "异常"
    w.user_info.record_log_analysis.assert_awaited_once()
    report = w.user_info.record_log_analysis.await_args.args[0]
    assert report.complete
    assert [n.status for n in report.nodes] == ["success", "failed"]
    assert "启动游戏与切号" in w.user_info.set_completion_details.call_args.args[0][-1]
    assert notify.await_args.kwargs["user_config"] is w.user_config
    assert "启动游戏与切号" in notify.await_args.kwargs["payload"].text


@pytest.mark.asyncio
@pytest.mark.parametrize("replaced", [False, True])
async def test_cancel_only_stops_our_active_server_task(remote, replaced):
    w = remote.worker
    await workspace.edit(w.expander.script_config, w.user_config)
    remote.result = "running"
    task = asyncio.create_task(w.main_logic())
    await asyncio.wait_for(remote.started.wait(), timeout=3)
    if replaced:
        remote.state["session_id"] = "other"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(remote.calls) == 1
    assert remote.stopped == ([] if replaced else ["ours"])
    if not replaced:
        assert remote.config["startGame"]["username"] == "original"


@pytest.mark.asyncio
async def test_retry_limits_and_queue_limit(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "app_data_directory", lambda: tmp_path / "SRA")
    monkeypatch.setattr(expander, "check_game", lambda *args, **kwargs: None)
    w = worker()
    await w.user_config.activate()
    w.user_config.info.remained_day = 2
    w.user_config.schedule.cosmic_day = "mon"
    w.user_config.schedule.power = False
    await w.user_config.commit()
    w.task_info.is_queue_task = True
    limits = w.expander.script_config.run
    assert limits.run_times_limit == 3
    limits.routine_time_limit, limits.weekly_time_limit = 4, 17
    limits.proxy_times_limit = 1
    done = Outcome("completed")
    invoke = AsyncMock(side_effect=[done, Outcome("failed"), *([done] * 8)])
    monkeypatch.setattr(expander, "run_plan", invoke)
    await w.main_logic()
    assert w.user_config.info.remained_day == 1
    assert [call.kwargs["timeout_minutes"] for call in invoke.await_args_list] == [
        4,
        4,
        4,
        4,
        4,
        17,
        4,
    ]
    await w.main_logic()
    assert invoke.await_count == 7
    assert w.expander.record_user_state.await_args.kwargs["status"] == "跳过"
    w.task_info.is_queue_task = False
    await w.main_logic()
    assert w.user_config.info.remained_day == 1 and w.user_config.progress.count == 2
    assert [call.kwargs["task"] for call in invoke.await_args_list] == [
        Task.START,
        Task.REWARDS,
        Task.FINISH,
        Task.START,
        Task.REWARDS,
        Task.COSMIC,
        Task.FINISH,
        Task.START,
        Task.REWARDS,
        Task.FINISH,
    ]


@pytest.mark.asyncio
async def test_no_handoff_after_failed_remote_exit(remote):
    w = remote.worker
    remote.exit_result = "failed"
    await w.main_logic()
    assert [cmd["taskName"] for cmd, _ in remote.calls] == [
        Task.START,
        Task.REWARDS,
        Task.FINISH,
    ]
    w.user_config = SRAUserConfig.build()
    await w.main_logic()
    assert len(remote.calls) == 3
    assert "未确认退出" in w.expander.record_user_state.await_args.kwargs["reason"]
    w.user_info.set_state.assert_not_awaited()


@pytest.mark.asyncio
async def test_server_full_flow_forces_exit_and_restores_original(remote):
    w = remote.worker
    user = w.user_config
    user.info.id = "test-user"
    user.info.password = "dummy-secret"
    user.info.if_quick_config = False
    user.schedule.mail = False
    store = Profiles(w.expander.script_config, user)
    base = {
        "name": "Default",
        "receiveRewards": {"rewards.mail": True},
        "startGame": {"enabled": False, "game.channel": 1},
        "missionAccomplished": {
            "enabled": True,
            "shutdown": True,
            "sleep": True,
            "logoff": True,
            "logout": True,
            "exitApp": True,
        },
    }
    store.save("main", base)
    await w.main_logic()
    assert remote.retry_writes == [False, True]
    [(body, submitted)] = remote.calls
    assert body == {"configName": "Default"}
    assert submitted["receiveRewards"] == base["receiveRewards"]
    assert {k for k, v in submitted["missionAccomplished"].items() if v} == {
        "enabled",
        "exitGame",
    }
    login = submitted["startGame"]
    assert login["enabled"] and login["autologin"] and login["game.channel"] == 0
    assert login["username"] and login["password"]
    assert "dummy-secret" not in str(login) and "test-user" not in str(login)
    assert remote.config["startGame"]["username"] == "original"
    assert store.load("main") == base
    assert not store.login.exists()
    w.user_info.set_state.assert_awaited_once_with(status="完成")


@pytest.mark.asyncio
@pytest.mark.parametrize("full", [True, False])
async def test_attempt_limit_includes_first_and_restarts_after_failure(remote, full):
    w = remote.worker
    w.user_config.info.if_quick_config = not full
    remote.result = "failed"
    await w.main_logic()
    assert [cmd.get("taskName", Task.RUN) for cmd, _ in remote.calls] == [
        Task.RUN if full else Task.START,
        Task.FINISH,
    ] * 3
    assert remote.retry_writes == ([False, True] if full else [])
    assert w.user_config.progress.count == 0
    assert [status for status, _, _ in w.events].count("warning") == 2
    w.expander.record_user_state.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stop", ["login", "exit", "stopped", "unknown", "timeout", "residual", "cancel"]
)
async def test_failed_recovery_never_runs_gameplay_without_login(
    monkeypatch, tmp_path, stop
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "app_data_directory", lambda: tmp_path / "SRA")
    w = worker()
    w.user_config.schedule.power = False
    w.expander.script_config.run.run_times_limit = 2
    calls = []

    def guard(path, *, closed):
        if closed and calls and stop == "residual":
            raise cli.SRACliError("游戏仍在运行")

    monkeypatch.setattr(expander, "check_game", guard)

    async def run(_, *, task, **kwargs):
        calls.append(task)
        if task == Task.REWARDS:
            if stop == "timeout":
                raise TimeoutError
            if stop == "unknown":
                raise cli.SRACliError("无法确定执行结果")
            return Outcome("failed")
        if task == Task.FINISH:
            if stop == "cancel":
                w.task_info.info.status = "cancelled"
            if stop in ("exit", "stopped"):
                return Outcome("failed" if stop == "exit" else "stopped")
        if task == Task.START and len(calls) > 1:
            return Outcome("failed")
        return Outcome("completed")

    monkeypatch.setattr(expander, "run_plan", run)
    if stop == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await w.main_logic()
    else:
        await w.main_logic()
    expected = [Task.START, Task.REWARDS]
    if stop not in ("unknown", "timeout"):
        expected.append(Task.FINISH)
    if stop == "login":
        expected.extend([Task.START, Task.FINISH])
        assert (
            "重新登录失败" in w.expander.record_user_state.await_args.kwargs["reason"]
        )
    if stop == "stopped":
        w.user_info.set_state.assert_awaited_once_with(status="已取消")
    assert calls == expected
    assert w.user_config.progress.count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["child_session", "local_user:alice"])
async def test_non_main_cannot_fall_through_to_main(monkeypatch, tmp_path, target):
    monkeypatch.chdir(tmp_path)
    w = worker()
    w.script_info.info = SimpleNamespace(
        execution_session=ExecutionSessionSpec.resolve(target)
    )
    monkeypatch.setattr(expander, "is_worker", lambda: False)
    send = AsyncMock()
    monkeypatch.setattr(expander, "run_plan", send)
    await w.main_logic()
    send.assert_not_awaited()
    assert "桌面" in w.expander.record_user_state.await_args.kwargs["reason"]


@pytest.mark.asyncio
async def test_retry_echo_then_continue_without_replaying_weekly(monkeypatch, tmp_path):
    from sra_adapter.profiles import read

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    monkeypatch.setattr(expander, "check_game", lambda *a, **kw: None)
    w = worker()
    w.user_config.schedule.echo_day = "mon"
    w.user_config.schedule.echo_stage = ECHO_CHOICE
    w.user_config.schedule.power = False
    store = Profiles(w.expander.script_config, w.user_config)
    store.save("main", {"role": "main"})
    calls = []

    async def run(_, *, task, **kwargs):
        data = read(root / "configs/Default.json")
        assert data["role"] == "main"
        assert ("trailblazePower" in data) == (task == Task.POWER)
        calls.append(task)
        if task in (Task.POWER, Task.REWARDS) and calls.count(task) == 1:
            return Outcome("failed")
        return Outcome("completed")

    monkeypatch.setattr(expander, "run_plan", run)
    await w.main_logic()
    assert calls == [
        Task.START,
        Task.POWER,
        Task.FINISH,
        Task.START,
        Task.POWER,
        Task.REWARDS,
        Task.FINISH,
        Task.START,
        Task.REWARDS,
        Task.FINISH,
    ]
    assert w.user_config.progress.echo and w.user_config.progress.count == 1


@pytest.mark.asyncio
async def test_cancel_default_restores_server_retry_setting(remote):
    w = remote.worker
    w.user_config.info.if_quick_config = False
    remote.result = "running"
    task = asyncio.create_task(w.main_logic())
    await asyncio.wait_for(remote.started.wait(), timeout=3)
    assert remote.retry_writes == [False]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert remote.retry_writes == [False, True]
    assert len(remote.calls) == 1


@pytest.mark.asyncio
async def test_server_native_retry_disabled_needs_no_setting_write(remote):
    remote.retry = False
    remote.worker.user_config.info.if_quick_config = False
    await remote.worker.main_logic()
    assert not remote.retry_writes
    remote.worker.user_info.set_state.assert_awaited_once_with(status="完成")


@pytest.mark.asyncio
async def test_weekly_overrides_are_isolated_from_daily_power(remote):
    w = remote.worker
    s = w.user_config.schedule
    s.echo_day = s.cosmic_day = "mon"
    s.echo_stage = ECHO_CHOICE
    s.echo_count = 3
    s.echo_assistant = True
    s.power = True
    daily = {
        "id": "calyx_golden",
        "name": "拟造花萼（金）",
        "level": 15,
        "levelName": "回忆之蕾",
        "count": 3,
        "runtimes": 2,
        "autoDetect": False,
    }
    s.power_stages = json.dumps([daily, dict(daily, id="echo_of_war")])
    s.currency = True
    s.currency_strategy = '{"file":"template2","index":1}'
    s.currency_difficulty = "current"
    s.currency_mode = "overclock"
    s.currency_runs = 4
    s.divergent_mode = "single"
    s.divergent_technique = True
    s.divergent_limit = False
    await w.main_logic()
    echo, power = [
        cfg["trailblazePower"]
        for cmd, cfg in remote.calls
        if cmd["taskName"] == Task.POWER
    ]
    assert echo["tasklist"] == [
        dict(
            daily,
            id="echo_of_war",
            name="历战余响",
            level=9,
            levelName="坏灭的喜剧",
            runtimes=1,
        )
    ]
    assert echo["useAssistant"] and not echo["activity.enabled"]
    assert not echo["replenish.enabled"] and not echo["useBuildTarget"]
    assert power["tasklist"] == [daily] and not power["useAssistant"]
    (cosmic,) = [
        cfg["cosmicStrife"]
        for cmd, cfg in remote.calls
        if cmd["taskName"] == Task.COSMIC
    ]
    assert cosmic["currencyWars.enabled"]
    assert cosmic["currencyWars.mode"] == 1
    assert cosmic["currencyWars.difficulty"] == 2
    assert cosmic["currencyWars.runtimes"] == 4
    assert cosmic["currencyWars.strategy"] == "template2"
    assert cosmic["currencyWars.strategyIndex"] == 1
    assert cosmic["currencyWars.pointRewards"]
    assert cosmic["divergentUniverse.mode"] == 0
    assert cosmic["divergentUniverse.useTechnique"]
    assert not cosmic["pointRewards.enabled"]
    assert (
        "trailblazePower" not in remote.config and "cosmicStrife" not in remote.config
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "weekly,missing", [("echo_day", "挑战关卡"), ("cosmic_day", "攻略")]
)
async def test_missing_weekly_choice_only_blocks_due_tasks(remote, weekly, missing):
    w = remote.worker
    s = w.user_config.schedule
    s.currency = True
    setattr(s, weekly, "mon")
    await w.main_logic()
    assert not remote.calls
    assert missing in w.expander.record_user_state.await_args.kwargs["reason"]
    setattr(s, weekly, "off")
    await w.main_logic()
    assert remote.calls[0][0]["taskName"] == Task.START


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["save", "close"])
async def test_shared_web_editor_restores_server_and_never_borrows_login(
    remote, monkeypatch, action
):
    script = remote.worker.expander.script_config
    store = Profiles(script, None)
    store.save("main", {"name": "Default", "value": "before"})
    ready = asyncio.Event()

    async def opened(url):
        assert remote.config["startGame"] == {"username": "", "password": ""}
        remote.config.update(value="edited", startGame={"password": "private"})
        ready.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(workspace, "_web_editor", opened)
    task = asyncio.create_task(
        workspace.edit(script, None, save_requested=lambda: action == "save")
    )
    await asyncio.wait_for(ready.wait(), timeout=3)
    task.cancel()
    if action == "save":
        await task
    else:
        with pytest.raises(asyncio.CancelledError):
            await task
    assert store.load("main") == {
        "name": "Default",
        "value": "edited" if action == "save" else "before",
    }
    assert remote.config["startGame"]["username"] == "original"
    assert not remote.calls


@pytest.mark.asyncio
async def test_server_restores_after_lost_first_write_ack(remote, monkeypatch):
    import httpx

    send = httpx.AsyncClient.send
    changed = False

    async def lose_reply(self, request, **kwargs):
        nonlocal changed
        response = await send(self, request, **kwargs)
        if (
            not changed
            and request.method == "PUT"
            and request.url.path == "/api/configs/Default"
        ):
            changed = True
            assert remote.config["startGame"]["username"] == "temporary"
            raise httpx.ReadTimeout("lost acknowledgement")
        return response

    monkeypatch.setattr(httpx.AsyncClient, "send", lose_reply)
    w = remote.worker
    script = w.expander.script_config
    Profiles(script, w.user_config).save(
        "main", {"startGame": {"username": "temporary"}}
    )
    with pytest.raises(client.SRARequestError):
        async with workspace.workspace(script, w.user_config, options={}) as ws:
            await ws.deploy("main")
    assert changed and not remote.calls
    assert remote.config["startGame"]["username"] == "original"


def test_worker_never_imports_interrupted_desktop_copy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    (root / ".mas-original").mkdir(parents=True)
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    with pytest.raises(cli.SRACliError, match="上次中断"):
        with session.local_workspace(config(), worker=True, running=True):
            pytest.fail("不应导入未恢复的工作副本")
