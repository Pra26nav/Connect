from connect_worker.main import WorkerSettings
from connect_worker.tasks import index_message_in_search, process_file_attachment


def test_worker_settings_registers_shared_tasks() -> None:
    assert index_message_in_search in WorkerSettings.functions
    assert process_file_attachment in WorkerSettings.functions
    assert WorkerSettings.redis_settings is not None
