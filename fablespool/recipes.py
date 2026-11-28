"""Versioned workflow definitions shared by the engine and worker scripts."""

WORKFLOW_VERSION = 1
INCOMPATIBLE = '此任务与当前版本不兼容，请新建任务。'
STANDARD = (
    ('plan', 'Agent 规划'), ('geometry', '几何生成'), ('assembly', '自动组装'),
    ('rigging', '骨骼绑定'), ('repair', '几何与 UV 修复'), ('texture', '纹理生成'), ('output', '资产输出'),
)
PRECISION = (
    ('plan', 'Agent 规划'), ('references', '参考图对齐'), ('geometry', '候选生成'), ('refine', '几何细化'),
    ('repair', '保形修复'), ('review', '细节复核'), ('prepare', '资产准备'), ('output', '导出与回读'),
)


def compatible(request):
    return request.get('workflow_version') == WORKFLOW_VERSION


def is_precision(request):
    return request.get('quality_preset') == 'precision'


def stage_spec(request):
    return PRECISION if is_precision(request) else STANDARD


def stage_list(spec):
    return [{'id': step, 'label': label} for step, label in spec]
