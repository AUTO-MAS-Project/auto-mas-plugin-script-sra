"""每次账号执行只归档一次最终结果。"""

from auto_mas_core import History, Plugin, TaskUserItem
from auto_mas_core.execution_session import is_worker
from auto_mas_core.host.models_schema import HistoryAttachmentInput, HistoryWrite
from auto_mas_core.host.utils import get_logger
from auto_mas_core.log_flow import (
    NodeDisplayStatus,
    SimpleFlowDeclaration,
    SubmitResult,
    analyze_logs,
)

logger = get_logger("SRA历史")


async def attach_replay(record: HistoryWrite) -> None:
    try:
        save = Plugin.services.get("obs.save_replay")
        if save is None:
            return
        replay = await save()
        if replay is not None:
            record.attachments.append(
                HistoryAttachmentInput(
                    path=replay.path,
                    archive_mode=replay.archive_mode,
                    kind="video",
                    role="failure_replay",
                    display_name="失败回放",
                )
            )
    except Exception as error:
        logger.warning(f"失败回放不可用，继续保存历史：{error}")


async def save_history(record: HistoryWrite, *, replay: bool = False) -> None:
    if replay and record.status == "error" and not is_worker():
        await attach_replay(record)
    try:
        await History.record(record)
    except Exception as error:
        # 归档可能已部分成功，不重试，避免重复记录。
        logger.warning(f"历史保存失败：{error}")


type Event = tuple[NodeDisplayStatus, str, float]


async def report_steps(user: TaskUserItem, events: list[Event]) -> list[str]:
    """每个账号汇总一次。LogFlow 只处理调度事件，分析失败不改变上游执行结果。"""
    if not events:
        return []
    lines = [text for _, text, _ in events]
    try:
        async with analyze_logs(SimpleFlowDeclaration(), accept_push=True) as analysis:
            reporter = analysis.reporter
            accepted = reporter is not None and all(
                reporter.node("SRA", text, status=status, timestamp=stamp)
                == SubmitResult.ACCEPTED
                for status, text, stamp in events
            )
        result = analysis.result
        if accepted and result and result.complete:
            await user.record_log_analysis(result)
            lines = analysis.report_lines(mode="逐条") or lines
        else:
            logger.warning("SRA 日志分析未完成，保留原始任务摘要")
    except Exception as error:
        logger.warning(f"SRA 日志分析不可用，保留任务摘要：{error}")
    user.set_completion_details(tuple(lines))
    return lines
