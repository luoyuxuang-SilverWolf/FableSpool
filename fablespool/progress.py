"""Read and write job telemetry without interrupting an active modeler."""

import json
from datetime import datetime, timezone

from .jobs import timestamp
from .recipes import INCOMPATIBLE, STANDARD, compatible, stage_list, stage_spec


STAGES = tuple(dict(STANDARD))


def event(directory, stage, message, progress=None, level='info'):
    entry = {'at': timestamp(), 'stage': stage, 'message': message, 'level': level}
    if progress is not None:
        entry['progress'] = progress
    try:
        with (directory / 'events.jsonl').open('ab') as log:
            log.write((json.dumps(entry, ensure_ascii=False) + '\n').encode('utf-8'))
    except OSError:
        pass


def recent_events(directory):
    try:
        with (directory / 'events.jsonl').open('rb') as log:
            size = log.seek(0, 2)
            start = max(0, size - 96 * 1024)
            log.seek(start)
            if start:
                log.readline()
            entries = []
            while True:
                offset = log.tell()
                line = log.readline()
                if not line.endswith(b'\n'):
                    break
                entries.append({'id': offset, **json.loads(line)})
            return entries[-100:]
    except (OSError, ValueError):
        return []


def preview_path(directory, stage):
    return directory / '.pipeline' / 'live' / (stage + '.png')


def preview_model_path(directory, stage):
    return preview_path(directory, stage).with_suffix('.glb')


def revision(path):
    try:
        stat = path.stat()
        return str(stat.st_mtime_ns) if stat.st_size else None
    except OSError:
        return None


def live_state(directory, job):
    details = job['details']
    task = job['request']
    if not compatible(task):
        return {'status': 'incompatible', 'message': INCOMPATIBLE, 'workflow': [], 'completed': [],
                'percentage': 0, 'elapsed_seconds': 0, 'events': [], 'previews': [], 'recovery_count': 0}
    spec = stage_spec(task)
    stages = tuple(dict(spec))
    held = job.get('migration', {}).get('held')
    events = recent_events(directory)
    previews = []
    for stage in stages[1:-1]:
        image = revision(preview_path(directory, stage))
        model = revision(preview_model_path(directory, stage))
        if image or model:
            previews.append({'stage': stage, 'revision': image, 'model_revision': model})
    completed = set(details.get('stage_results', ())) & set(stages)
    fraction = 0
    if job['status'] in ('running', 'blocked', 'failed') and job['stage'] not in completed:
        fraction = next((item['progress'] for item in reversed(events)
                         if item['stage'] == job['stage'] and 'progress' in item), 0)
    percentage = min(99, round((len(completed) + fraction) * 100 / len(stages)))
    if job['status'] == 'completed':
        percentage = 100
    timing = details.get('timing', {})
    elapsed = timing.get('elapsed_seconds', 0)
    if job['status'] == 'running' and timing.get('running_since') and not held:
        elapsed += max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(timing['running_since'])).total_seconds())
    return {'status': 'import_held' if held else job['status'], 'stage': job['stage'], 'percentage': percentage,
            'workflow': stage_list(spec), 'completed': [stage for stage in stages if stage in completed],
            'elapsed_seconds': int(elapsed), 'events': events, 'previews': previews,
            'recovery_count': len(details.get('recovery', []))}
