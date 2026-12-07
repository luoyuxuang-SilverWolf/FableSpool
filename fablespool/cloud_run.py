"""Persisted handoffs for image-to-3D work that waits on a remote provider."""

from datetime import datetime, timedelta, timezone

from .cloud_models import CLOUD_MODELS, FILE_PROVIDERS
from .support_diagnostics import diagnostic


CLOUD_LANES = ('local', 'cloud')
LOCAL_CLOUD_PHASES = ('local_ready', 'processing', 'verifying', 'done')
CLOUD_PHASES = {
    'pending_check': '等待输入检查', 'checking': '检查输入', 'planning': 'Agent 规划', 'submitting': '提交云端任务',
    'remote_queue': '云端排队', 'remote_generate': '云端生成', 'downloading': '下载云端产物',
    'local_ready': '等待本地加工', 'processing': '本地加工', 'verifying': '导出与回读',
    'done': '资产已输出', 'submission_unknown': '等待确认提交结果',
}


def cloud_figurine(request):
    return request.get('mode') == 'cloud_api' and request.get('kind') == 'figurine'


def cloud_provider(request, models):
    if not cloud_figurine(request):
        return None
    return next((provider for provider in (*FILE_PROVIDERS, 'tokenhub', 'tencent')
                 if models.get(provider + '_model')), 'tencent')


def cloud_receipt(request, models):
    provider = cloud_provider(request, models)
    if not provider:
        return None
    model = models.get(provider + '_model')
    choice = CLOUD_MODELS.get(request.get('cloud_model') or model, {})
    links = list(request.get('cloud_views') or ())
    views = list(request.get('source_views', {}))
    if provider == 'tokenhub':
        views = list(dict.fromkeys(['front', *links]))
    return {'provider': provider, 'model': model, 'label': models.get('geometry'),
            'views': views, 'url_views': links, 'estimated_cost': choice.get('cost')}


def job_lane(request, details):
    if cloud_figurine(request) and details.get('cloud_run', {}).get('phase') not in LOCAL_CLOUD_PHASES:
        return 'cloud'
    return 'local'


class CloudPending(Exception):
    """The remote job is known and the worker can yield until it is due."""


class CloudRun:
    def __init__(self, details, persist, emit):
        self.state = details.setdefault('cloud_run', {})
        self.persist = persist
        self.emit = emit

    def mark(self, phase, progress=None, *, save=True):
        changed = phase != self.state.get('phase')
        if changed:
            now = datetime.now(timezone.utc).isoformat(timespec='seconds')
            self.state.setdefault('started_at', now)
            self.state.update(phase=phase, phase_started_at=now)
            self.state.pop('provider_progress', None)
            self.state.pop('transient_failures', None)
        if isinstance(progress, (int, float)) and not isinstance(progress, bool) and 0 <= progress <= 100:
            self.state['provider_progress'] = progress
        self.state.pop('next_poll_at', None)
        if save:
            self.persist()
        if changed:
            diagnostic('cloud_stage', phase=phase)
            self.emit(CLOUD_PHASES[phase])

    def defer(self, seconds):
        self.state['next_poll_at'] = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec='seconds')
        raise CloudPending

    def wait(self, phase, progress=None):
        self.state.pop('transient_failures', None)
        self.mark(phase, progress)
        self.defer(5)

    def retry_transient(self, retry_after=None):
        failures = self.state.get('transient_failures', 0) + 1
        self.state['transient_failures'] = failures
        if failures <= 4:
            delay = max(min(60, 5 * 2 ** failures), retry_after or 0)
            diagnostic('cloud_stage', phase=self.state.get('phase'), status='waiting', retry_count=failures,
                       next_retry_seconds=delay, remote_known=True)
            self.emit('云端连接暂时中断，{} 秒后续查原任务。'.format(delay))
            self.defer(delay)
