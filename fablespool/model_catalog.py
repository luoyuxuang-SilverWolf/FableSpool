"""Local model capabilities shared by validation, scheduling and settings."""

from dataclasses import dataclass


VIEWS = ('front', 'left', 'back', 'right')
LOCAL_TURBO = 'hunyuan-2mv-turbo'
LOCAL_STANDARD = 'hunyuan-2mv-standard'
LOCAL_TRIPOSR = 'triposr'
LOCAL_TRIPOSG = 'triposg'
LOCAL_CUSTOM = 'comfy-custom'
PRECISION_MODELS = (LOCAL_TURBO, LOCAL_STANDARD)
HUNYUAN_REVISION = 'hunyuan-mv-2'
HUNYUAN_SURFACE_NODE = 'FableSpoolHunyuanSurface'


@dataclass(frozen=True)
class LocalModel:
    label: str
    engine: str
    views: tuple
    revision: str
    output_node: str = ''
    experimental: bool = False

    def public(self, identifier):
        return {'id': identifier, 'label': self.label, 'engine': self.engine, 'views': list(self.views),
                'max_views': len(self.views), 'required_views': ['front'], 'workflow_revision': self.revision,
                'output_role': 'raw_mesh', 'experimental': self.experimental,
                'precision_supported': identifier in PRECISION_MODELS}


LOCAL_CAPABILITIES = {
    LOCAL_TURBO: LocalModel('Hunyuan3D-2mv Turbo', 'ComfyUI', VIEWS, HUNYUAN_REVISION, 'save'),
    LOCAL_STANDARD: LocalModel('Hunyuan3D-2mv 标准版', 'ComfyUI', VIEWS, HUNYUAN_REVISION, 'save'),
    LOCAL_TRIPOSR: LocalModel('TripoSR', 'Python / PyTorch', ('front',), 'triposr-1'),
    LOCAL_TRIPOSG: LocalModel('TripoSG', '独立 Python / CUDA', ('front',), 'triposg-1', experimental=True),
    LOCAL_CUSTOM: LocalModel('自定义 ComfyUI 工作流', 'ComfyUI', VIEWS, 'custom-1'),
}


def needs_comfy(identifier):
    return identifier not in (LOCAL_TRIPOSR, LOCAL_TRIPOSG)
