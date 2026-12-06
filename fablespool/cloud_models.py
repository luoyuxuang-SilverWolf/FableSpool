"""Cloud generation choices and their input requirements."""

TOKENHUB_MULTIVIEW = 'hy-3d-3.1-multiview'
HY36 = 'hy-3d-3.6'
HY_EXPRESS = 'hy-3d-express'
HI3D = 'hi3d-3.0'
RODIN = 'rodin-gen-3d-2.5'
MESHY_MODEL = 'meshy-7.1'
MESHY_STANDARD = 'meshy-7.1-standard'
MESHY_LITE = 'meshy-6-lite'
MESHY_T25 = 'meshy-t2.5'
TRIPO_MODEL = 'tripo-h3.1'
TRIPO_P2 = 'tripo-p2'
TRELLIS = 'trellis-2'

CLOUD_OPTIONS = (
    dict(id=HY36, provider='tokenhub', label='混元 Hy3D 3.6 · 高细节白模', max_views=1, cost='官方区间 25–75 TokenHub 积分'),
    dict(id=HY_EXPRESS, provider='tokenhub', label='混元 3D Express · 快速白模', max_views=1, cost='官方区间 15–25 TokenHub 积分'),
    dict(id=MESHY_LITE, provider='meshy', label='Meshy 6 Lite · 低成本试稿', max_views=4, cost='预计 5 Meshy 积分'),
    dict(id=MESHY_STANDARD, provider='meshy', label='Meshy 7.1 · 标准档', max_views=4, cost='预计 20 Meshy 积分'),
    dict(id=RODIN, provider='tokenhub', label='Rodin Gen-2.5 · 多视角白模', max_views=5, url_mode='required'),
    dict(id=HI3D, provider='tokenhub', label='Hi3D 3.0 · 白模', max_views=4, url_mode='optional', cost='预计 30 Hi3D 积分'),
    dict(id=TRIPO_P2, provider='tripo', label='Tripo P2 · 四边面 FBX', max_views=4, cost='预计 100 Tripo 积分'),
    dict(id=MESHY_T25, provider='meshy', label='Meshy T2.5 · 轻量网格', max_views=1, cost='预计 5 Meshy 积分'),
    dict(id=TRELLIS, provider='fal', label='TRELLIS.2 · 带贴图 GLB', max_views=1, source_material=True),
    dict(id='hy-3d-3.0', provider='tokenhub', label='HY-3D 3.0 单图', max_views=1, cost='官方区间 15–60 TokenHub 积分'),
    dict(id='hy-3d-3.1', provider='tokenhub', label='HY-3D 3.1 单图', max_views=1, cost='官方区间 15–60 TokenHub 积分'),
    dict(id=TOKENHUB_MULTIVIEW, provider='tokenhub', label='HY-3D 3.1 原生多视角', max_views=4, url_mode='sides',
         cost='官方区间 15–60 TokenHub 积分'),
    dict(id=TRIPO_MODEL, provider='tripo', label='Tripo H3.1 高精度白模', max_views=4, cost='预计 40 Tripo 积分'),
    dict(id=MESHY_MODEL, provider='meshy', label='Meshy 7.1 Ultra 2K', max_views=4, cost='预计 25 Meshy 积分'),
)
CLOUD_MODELS = {option['id']: option for option in CLOUD_OPTIONS}
FILE_CLOUD_MODELS = {model: option['provider'] for model, option in CLOUD_MODELS.items()
                     if option['provider'] != 'tokenhub'}
FILE_PROVIDERS = tuple(dict.fromkeys(FILE_CLOUD_MODELS.values()))
FILE_MODEL_FIELDS = tuple(provider + '_model' for provider in FILE_PROVIDERS)
URL_VIEWS = ('front', 'left', 'back', 'right', 'left_front')
