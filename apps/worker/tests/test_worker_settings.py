from connect_worker.main import WorkerSettings
from connect_worker.tasks import (
    index_message_chunk,
    index_message_in_search,
    process_file_attachment,
    process_scheduled_messages,
    unfurl_message_links,
)


def test_worker_settings_registers_shared_tasks() -> None:
    assert index_message_in_search in WorkerSettings.functions
    assert index_message_chunk in WorkerSettings.functions
    assert process_file_attachment in WorkerSettings.functions
    assert process_scheduled_messages in WorkerSettings.functions
    assert unfurl_message_links in WorkerSettings.functions
    assert len(WorkerSettings.cron_jobs) == 2
    assert WorkerSettings.redis_settings is not None
