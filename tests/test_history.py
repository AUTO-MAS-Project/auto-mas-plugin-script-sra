"""账号历史与可选回放。"""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core.host.models_schema import HistoryWrite

from sra_adapter import history


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["success", "cancelled", "missing", "failure", "copy", "move"]
)
async def test_history_includes_only_available_failure_replay(
    monkeypatch, tmp_path, outcome
):
    replay = AsyncMock(
        return_value=SimpleNamespace(path=tmp_path / "test.mp4", archive_mode=outcome)
    )
    if outcome == "failure":
        replay.side_effect = RuntimeError("OBS offline")
    monkeypatch.setattr(
        history.Plugin.services,
        "get",
        lambda key: None if outcome == "missing" else replay,
    )
    save = AsyncMock()
    monkeypatch.setattr(history.History, "record", save)
    record = HistoryWrite(
        time=datetime.now().astimezone(),
        username="test",
        script_name="test",
        status=outcome if outcome in ("success", "cancelled") else "error",
        message="result",
        logs="logs",
    )
    await history.save_history(record, replay=True)
    save.assert_awaited_once_with(record)
    if outcome in ("copy", "move"):
        [video] = record.attachments
        assert video.path == tmp_path / "test.mp4"
        assert video.archive_mode == outcome
    else:
        assert not record.attachments
    if outcome in ("success", "cancelled"):
        replay.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_during_capture_propagates(monkeypatch):
    replay = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(history.Plugin.services, "get", lambda key: replay)
    with pytest.raises(asyncio.CancelledError):
        await history.attach_replay(
            HistoryWrite(
                time=datetime.now().astimezone(),
                username="test",
                script_name="test",
                status="error",
                message="result",
                logs="logs",
            )
        )


@pytest.mark.asyncio
async def test_sra_worker_keeps_device_and_archives_last_result(monkeypatch):
    from auto_mas_core import TaskMode

    from sra_adapter.expander import SRAExpander

    expander = object.__new__(SRAExpander)
    from sra_adapter.config import SRAConfig

    expander.script_config = SRAConfig.build()
    expander.task_info = SimpleNamespace(
        mode=TaskMode.AUTO_PROXY, info=SimpleNamespace(status="running")
    )
    expander.script_info = SimpleNamespace(info=SimpleNamespace(name="SRA"))
    expander.context = SimpleNamespace(with_params=lambda params: params)
    log = SimpleNamespace(
        start_time=datetime.now().astimezone(), status="失败", content=["test"]
    )
    user = SimpleNamespace(
        info=SimpleNamespace(params={}, name="A", status="异常"),
        logs={0: SimpleNamespace(info=log)},
    )
    device = object()
    worker = expander.build_worker(user, None, device=device)
    assert worker.device is device
    save = AsyncMock()
    monkeypatch.setattr("sra_adapter.expander.save_history", save)
    await worker.finish()
    record = save.await_args.args[0]
    assert (record.username, record.status, record.message, record.logs) == (
        "A",
        "error",
        "失败",
        "test",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("worker,enabled", [(False, False), (True, True)])
async def test_replay_requires_desktop_and_opt_in(monkeypatch, worker, enabled):
    replay = AsyncMock()
    monkeypatch.setattr(history.Plugin.services, "get", lambda key: replay)
    monkeypatch.setattr(history, "is_worker", lambda: worker)
    save = AsyncMock()
    monkeypatch.setattr(history.History, "record", save)
    record = HistoryWrite(
        time=datetime.now().astimezone(),
        username="test",
        script_name="test",
        status="error",
        message="error",
        logs="",
    )
    await history.save_history(record, replay=enabled)
    save.assert_awaited_once_with(record)
    replay.assert_not_awaited()


@pytest.mark.asyncio
async def test_logflow_publishes_nodes_on_host_account():
    user = history.TaskUserItem(name="SRA")
    now = datetime.now().timestamp()
    lines = await history.report_steps(
        user, [("warning", "重试", now), ("success", "完成", now)]
    )
    assert user.log_analysis.close_reason == "complete"
    assert [item.status for item in user.log_analysis.nodes] == ["warning", "success"]
    assert len(lines) == 2 and "重试" in lines[0] and "完成" in lines[1]


@pytest.mark.asyncio
async def test_logflow_failure_preserves_completion_report(monkeypatch):
    from unittest.mock import Mock

    user = SimpleNamespace(set_completion_details=Mock())
    monkeypatch.setattr(
        history, "analyze_logs", Mock(side_effect=RuntimeError("offline"))
    )
    assert await history.report_steps(user, [("failed", "退出失败", 1.0)]) == [
        "退出失败"
    ]
    user.set_completion_details.assert_called_once_with(("退出失败",))
