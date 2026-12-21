"""每次账号执行只归档一次最终结果。"""

from auto_mas_core import History, Plugin
from auto_mas_core.execution_session import is_worker
from auto_mas_core.host.models_schema import HistoryAttachmentInput, HistoryWrite
from auto_mas_core.host.utils import get_logger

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
