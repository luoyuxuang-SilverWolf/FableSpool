"""Background production queue runner and single-instance workspace lock."""

from contextlib import contextmanager
import os

from .progress import event
from .workflow import run_job


def process_jobs(store, settings, stop, cloud=None, *, lane, prepare=None, lock=None,
                 execute_local=None, finish_pause=None):
    while not stop.is_set():
        if finish_pause and (paused := store.next_pause()):
            finish_pause(paused)
            stop.wait(.2)
            continue
        if lock:
            with lock:
                if stop.is_set():
                    return
                job = store.claim(lane)
        else:
            job = store.claim(lane)
        if job is None:
            stop.wait(0.35)
            continue
        try:
            if prepare:
                prepare(job, lane)
            if not stop.is_set() and store.get(job['id'])['status'] == 'running':
                effective = cloud.effective() if cloud else settings
                if execute_local and job['request']['mode'] == 'local':
                    execute_local(effective, store, job, stop)
                else:
                    run_job(effective, store, job, lane=lane)
        except Exception as exc:
            job = store.get(job['id'])
            if job['status'] in ('running', 'queued'):
                stage = job.get('stage') or 'prepare'
                message = f'后台执行异常：{exc}'
                store.update(job['id'], 'failed', stage, {**job['details'], 'error': message}, message)
                event(store.directory(job['id']), stage, message, level='error')


@contextmanager
def worker_lock(root):
    with (root / 'worker.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit('此数据目录已有一个 FableSpool 实例。') from None
        yield
