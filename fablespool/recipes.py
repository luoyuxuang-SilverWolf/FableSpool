"""Versioned workflow definitions shared by the engine and worker scripts."""

WORKFLOW_VERSION = 1
REPAIR_POLICY = 3
INCOMPATIBLE = '此任务与当前版本不兼容，请新建任务。'
LEGACY_LOCAL = '旧版标准精度任务已停止调度。可保留现有文件并按高精度重新创建。'
STANDARD = (
    ('plan', 'Agent 规划'), ('geometry', '几何生成'), ('assembly', '自动组装'),
    ('rigging', '骨骼绑定'), ('repair', '几何与 UV 修复'), ('texture', '纹理生成'), ('output', '资产输出'),
)
PRECISION = (
    ('plan', 'Agent 规划'), ('references', '参考图对齐'), ('geometry', '候选生成'), ('refine', '几何细化'),
    ('repair', '保形修复'), ('review', '细节复核'), ('prepare', '资产准备'), ('output', '导出与回读'),
)
CLOUD_PRINT = (
    ('plan', 'Agent 规划'), ('geometry', '几何生成'), ('assembly', '定尺与对齐'),
    ('repair', '保形修复与网格检查'), ('output', '导出与回读'),
)


def compatible(request):
    return request.get('workflow_version') == WORKFLOW_VERSION


def is_precision(request):
    return request.get('quality_preset') == 'precision'


def legacy_local(request):
    return (request.get('mode') == 'local' and request.get('kind') == 'figurine'
            and not is_precision(request))


def execution_error(request):
    if not compatible(request):
        return INCOMPATIBLE
    if legacy_local(request):
        return LEGACY_LOCAL
    return None


def is_cloud_delivery(request):
    return (request.get('mode') == 'cloud_api' and request.get('kind') == 'figurine'
            and request.get('pipeline') == 'asset' and request.get('delivery') in ('print', 'digital'))


def is_print_delivery(request):
    return request.get('delivery') == 'print' and (is_precision(request) or is_cloud_delivery(request))


def uses_regional_repair(request):
    return request.get('kind') == 'figurine' and is_print_delivery(request)


def repair_input_stage(request):
    return 'refine' if is_precision(request) else 'assembly' if is_cloud_delivery(request) else 'rigging'


def stage_spec(request):
    if is_cloud_delivery(request):
        if is_print_delivery(request):
            return CLOUD_PRINT
        steps = (*CLOUD_PRINT[:3], ('repair', '保形修复与校验'))
        if request.get('bind_rig'):
            steps += (('rigging', '骨骼绑定'),)
        if request.get('material_mode') == 'reference':
            steps += (('texture', '参考图贴图'),)
        return (*steps, CLOUD_PRINT[-1])
    return PRECISION if is_precision(request) else STANDARD


def stage_list(spec):
    return [{'id': step, 'label': label} for step, label in spec]
