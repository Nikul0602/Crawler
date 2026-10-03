"""Single-process shared claim lock.

One re-entrant lock is shared by ``TaskManager``, ``ScheduleManager`` and the
API layer so that the complete schedule-claim sequence (check active runs ->
claim schedule -> create task -> rollback on failure) is atomic with respect
to every other task/schedule mutation in this process.

Limitation: this lock does NOT provide multi-process transactions. Running the
API with multiple workers (e.g. ``uvicorn --workers 4``) requires moving the
task/schedule stores to SQLite or another transactional store.
"""

import threading

global_claim_lock = threading.RLock()
