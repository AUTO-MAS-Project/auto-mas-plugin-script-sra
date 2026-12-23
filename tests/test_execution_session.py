"""宿主契约、目标用户文件、服务端隔离与原来的运行路径。"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core.adapters.script import ExecutionSessionCheckContext
from auto_mas_core.execution_session import ExecutionSessionSpec

from sra_adapter import PLUGIN, cli, expander, session
from sra_adapter.config import SRAConfig, SRAUserConfig


def config(mode="cli"):
    cfg = SRAConfig.build()
    cfg.instance.exe_path = "sra-cli.exe"
    cfg.instance.run_mode = mode
    return cfg


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["main", "child_session", "local_user"])
@pytest.mark.parametrize("mode", ["server", "cli"])
async def test_registered_host_contract(target, mode):
    spec = ExecutionSessionSpec.resolve(
        "local_user:alice" if target == "local_user" else target
    )
    expected = None if target == "main" or mode == "cli" else "unsupported_config"
    ctx = ExecutionSessionCheckContext(spec)
    assert await PLUGIN.decl.execution_session_reason(config(mode), ctx) == expected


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
def test_non_main_modes_only_start_normal_cli(program, args, allowed):
    cfg = config()
    cfg.instance.exe_path, cfg.instance.arguments = program, args
    assert session.cli_prefix_supported(cfg) == allowed


def worker(mode="cli"):
    script = config(mode)
    user = SRAUserConfig.build()
    user.account.plan_name = "Daily"
    owner = SimpleNamespace(
        script_config=script,
        record_user_state=AsyncMock(),
        script_info=SimpleNamespace(),
        task_info=SimpleNamespace(info=SimpleNamespace(status="running")),
        context=SimpleNamespace(with_params=lambda _: None),
    )
    info = SimpleNamespace(
        info=SimpleNamespace(params={}),
        add_log_record=AsyncMock(),
        set_state=AsyncMock(),
    )
    return expander.SRAWorker(expander=owner, user=info, config=user)


@pytest.mark.asyncio
@pytest.mark.parametrize("remote,expected", [(True, False), (False, True)])
async def test_worker_rejects_http_even_when_host_state_changes(
    monkeypatch, remote, expected
):
    w = worker("server")
    monkeypatch.setattr(expander, "is_worker", lambda: remote)
    send = AsyncMock()
    monkeypatch.setattr(w, "_run_server", send)
    await w.main_logic()
    assert send.await_count == int(expected)
    assert w.expander.record_user_state.await_count == int(not expected)


def fake_profile(monkeypatch, tmp_path):
    root = tmp_path / "SRA"
    (root / "configs").mkdir(parents=True)
    (root / "cache.json").write_text(
        json.dumps({"ConfigNames": ["Daily"]}), encoding="utf-8-sig"
    )
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    settings = {"general": {"cloudGame.enabled": False, "isRetryOnTaskFailure": False}}
    plan = {
        "version": 4,
        "startGame": {"enabled": False},
        "missionAccomplished": {"enabled": False},
    }
    files = {root / "settings.json": settings, root / "configs" / "Daily.json": plan}
    active = set()

    @contextmanager
    def shared_file(path):
        active.add(path)
        try:
            yield files[path]
        finally:
            active.remove(path)

    monkeypatch.setattr(session, "_locked_json", shared_file)
    return root, settings, plan, active


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,expected_ok",
    [
        ("ok", True),
        ("retry", True),
        ("cloud", False),
        ("start", False),
        ("end", False),
        ("version", True),
        ("missing", False),
        ("alias", False),
        ("alias-off", True),
        ("wrong-type", False),
        ("uncached", False),
    ],
)
async def test_cli_checks_target_profile_before_running(
    monkeypatch, tmp_path, case, expected_ok
):
    root, settings, plan, active = fake_profile(monkeypatch, tmp_path)
    if case == "retry":
        settings["general"]["isRetryOnTaskFailure"] = True
    if case == "cloud":
        settings["general"]["cloudGame.enabled"] = True
    if case == "start":
        plan["startGame"]["enabled"] = True
    if case == "end":
        plan["missionAccomplished"]["enabled"] = True
    if case == "version":
        plan["version"] = 5
    if case == "missing":
        del plan["startGame"]
    if case == "alias":
        plan["StartGame"] = {"isEnabled": True}
    if case == "alias-off":
        plan.pop("startGame")
        plan["StartGame"] = {"isEnabled": False}
    if case == "wrong-type":
        plan["startGame"]["enabled"] = "false"
    if case == "uncached":
        (root / "cache.json").unlink()
    w = worker()
    monkeypatch.setattr(expander, "is_worker", lambda: True)
    monkeypatch.setattr(
        expander,
        "session_command",
        lambda _: cli.SessionCommand(tmp_path / "python.exe", tmp_path / "main.py"),
    )
    check = AsyncMock()
    monkeypatch.setattr(expander, "check_session_cli_version", check)

    async def invoke(instance, name, **kwargs):
        assert active == {root / "settings.json", root / "configs" / "Daily.json"}
        assert name == "Daily"
        return cli.SRACliOutcome("completed")

    run = AsyncMock(side_effect=invoke)
    monkeypatch.setattr(expander, "run_plan", run)
    await w.main_logic()
    if expected_ok:
        w.user_info.set_state.assert_awaited_once_with(status="完成")
        run.assert_awaited_once()
        check.assert_awaited_once()
    else:
        w.expander.record_user_state.assert_awaited_once()
        run.assert_not_awaited()
        check.assert_not_awaited()
    assert not active


@pytest.mark.parametrize(
    "name",
    [
        "abc+run",
        "a&b",
        "../profile",
        r"..\profile",
        "foo.json",
        '"quoted"',
        "-all",
        "NUL",
    ],
)
def test_does_not_reinterpret_plan_name(name):
    with pytest.raises(cli.SRACliError):
        session.validate_plan_name(name)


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
@pytest.mark.parametrize(
    "output,exit_code",
    [(b"2.28.1\r\n", 0), (b"2.29", 0), (b"2.28.1", 1)],
)
async def test_version_probe_warns_without_blocking(
    monkeypatch, tmp_path, output, exit_code
):
    executable = tmp_path / "sra-cli.exe"
    executable.touch()
    proc = SimpleNamespace(
        returncode=exit_code, communicate=AsyncMock(return_value=(output, None))
    )
    manager = SimpleNamespace(
        open_process=AsyncMock(),
        is_running=AsyncMock(return_value=False),
        clear=AsyncMock(),
        launched_process=proc,
    )
    monkeypatch.setattr(cli, "ProcessManager", lambda: manager)
    command = cli.SessionCommand(executable, tmp_path / "main.py")
    await cli.check_session_cli_version(command)
    assert manager.open_process.call_args.args == (
        executable,
        str(command.main_py),
        "--no-admin",
        "--version",
    )
    manager.clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_result_and_cancel_target_only_worker_started_command(
    monkeypatch, tmp_path
):
    executable = tmp_path / "sra-cli.exe"
    executable.touch()
    cfg = config()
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
            "Daily",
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
        'run "Daily"+task status --json',
    )


@pytest.mark.asyncio
async def test_real_process_manager_runs_direct_cli_in_its_environment(
    tmp_path, monkeypatch
):
    # 真子进程与 stdout/status 协议；该夹具不是实际 SRA 或 Windows 黑盒证据。
    entry = tmp_path / "main.py"
    marker = tmp_path / "observed.json"
    entry.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "if '--version' in sys.argv: print('2.28.1')\n"
        "else:\n"
        " Path(os.environ['SRA_TEST_MARKER']).write_text(json.dumps([sys.argv[1:],os.environ['APPDATA']]))\n"
        " print(json.dumps({'data':{'status':'completed'}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path / "target-user"))
    monkeypatch.setenv("SRA_TEST_MARKER", str(marker))
    cfg = config()
    cfg.instance.exe_path = sys.executable
    monkeypatch.setattr(cli, "POLL_INTERVAL", 0.025)
    command = cli.SessionCommand(Path(sys.executable), entry)
    cfg.instance.arguments = ""
    await cli.check_session_cli_version(command)
    assert not marker.exists()
    result = await cli.run_plan(
        cfg.instance,
        "Daily",
        timeout_minutes=1,
        is_cancelled=lambda: False,
        on_unit=AsyncMock(),
        command=command,
    )
    assert result.state == "completed"
    assert json.loads(marker.read_text()) == [
        ["--no-admin", "-c", 'run "Daily"+task status --json'],
        str(tmp_path / "target-user"),
    ]


def test_resolve_real_cli_from_official_package_or_direct_python(tmp_path):
    launcher = tmp_path / "SRA-cli.exe"
    launcher.touch()
    cfg = config()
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

    direct_cfg = config()
    direct_cfg.instance.exe_path = str(bundled_python)
    direct_cfg.instance.arguments = str(main)
    direct_cmd = cli.session_command(direct_cfg.instance)
    assert (direct_cmd.program, direct_cmd.main_py, direct_cmd.cwd) == (
        bundled_python,
        main.resolve(),
        tmp_path,
    )
