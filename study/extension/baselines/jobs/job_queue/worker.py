from collections.abc import Callable

from .handler import summarize_text
from .storage import Job, QueueStore, Result


def run_once(
    store: QueueStore, handler: Callable[[str], Result] = summarize_text
) -> Job | None:
    job = store.claim()
    if job is None:
        return None

    try:
        result = handler(job.payload)
    except Exception as error:
        return store.fail(job.id, f"{type(error).__name__}: {error}")

    store.record_effect(job.id, result)
    return store.succeed(job.id)
