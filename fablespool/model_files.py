"""Pinned local mesh-model assets and their existing download sources."""

from dataclasses import dataclass

from .jobs import LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO
from .model_catalog import LOCAL_TRIPOSG


SOURCES = {'auto': '自动', 'hub': 'Hugging Face', 'modelscope': '魔搭 ModelScope', 'mirror': 'HF-Mirror',
           'github': 'GitHub'}
MAIN_SOURCES = ('hub', 'modelscope', 'mirror')
TRIPOSG_REVISION = '2c1c516d22d58db486a058d98d31bb6177344e06'
TRIPOSG_CODE = 'fc5c40990181e2a756c4e0b1c2f4d6b5202faf8c'


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str
    sources: dict


def hub_url(domain, repository, filename, revision='main'):
    return 'https://{}/{}/resolve/{}/{}?download=true'.format(domain, repository, revision, filename)


def main_weight(name, size, digest, hub_repo, hub_path, modelscope_repo, modelscope_path, revision='main'):
    return ModelFile(name, size, digest, {
        'hub': hub_url('huggingface.co', hub_repo, hub_path, revision),
        'modelscope': 'https://modelscope.cn/models/{}/resolve/master/{}'.format(modelscope_repo, modelscope_path),
        'mirror': hub_url('hf-mirror.com', hub_repo, hub_path, revision),
    })


def checkpoint(name, size, digest):
    path = 'split_files/' + name
    return main_weight(name, size, digest, 'Comfy-Org/Hunyuan-3D-2.0', path,
                       'Comfy-Org/hunyuan3D_2.0_repackaged', path)


def hub_file(name, size, digest, repository, filename, revision='main'):
    return ModelFile(name, size, digest, {
        'hub': hub_url('huggingface.co', repository, filename, revision),
        'mirror': hub_url('hf-mirror.com', repository, filename, revision),
    })


U2NET_WEIGHT = ModelFile(
    'u2net.onnx', 175997641, '8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491',
    {'github': 'https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx'},
)


MODEL_FILES = {
    LOCAL_TURBO: (
        checkpoint('hunyuan3d-dit-v2-mv-turbo_fp16.safetensors', 4930777530,
                   '172d7a989b99f66af760da0080d8c6f6350c72609536cf0c55b87a4afa574e45'),
    ),
    LOCAL_STANDARD: (
        checkpoint('hunyuan3d-dit-v2-mv_fp16.safetensors', 4928151562,
                   'd36f5881bcdc56726b73e517cd444c13c60732431622da7268145355c8d38e9c'),
    ),
    LOCAL_TRIPOSR: (
        main_weight('model.ckpt', 1677246742, '429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee',
                    'stabilityai/TripoSR', 'model.ckpt', 'VAST-AI-Research/TripoSR', 'model.ckpt', '5b52193'),
        hub_file('config.yaml', 987, '74ca708ce086bf68e97709ea6b3d91f14717921c04691e84043f0eb8fcc68e62',
                 'stabilityai/TripoSR', 'config.yaml', '5b52193'),
        hub_file('dino-config.json', 454, 'b87c0270b97db085fd82cf114a761fd0f62ae7914fbd407c752a2260646b689c',
                 'facebook/dino-vitb16', 'config.json'),
        U2NET_WEIGHT,
    ),
    LOCAL_TRIPOSG: tuple(hub_file(path, size, digest, 'VAST-AI/TripoSG', path, TRIPOSG_REVISION)
        for path, size, digest in (
            ('model_index.json', 525, '750af638d10fc67a5f43d19ef0a0d1d3d446174e24b73bddd0a49226016c80c2'),
            ('scheduler/scheduler_config.json', 158, 'ea7c9b4d502dcaba97cd85291cfd7dbd3c6c82cbc4c775af5c6d9224864279c9'),
            ('vae/config.json', 335, '2fb6ba9b364d42c9681879dca0f7edcb978f2db974a1ca4b15d28f9b15a5baed'),
            ('transformer/config.json', 191, '54ad779e68f9bc7303122cdf291f6db48dec7c67e41d28c05ac359daf914128a'),
            ('image_encoder_dinov2/config.json', 1104, '8ed81b0d5ffd2c8b2cecd7dc1326d3eefa409bc9d525537b6b2a3c70a992fd02'),
            ('feature_extractor_dinov2/preprocessor_config.json', 436,
             '14e780d86fa1861f8751f868d7f45425b5feb55c38ca26f152ca5097ab30f828'),
            ('image_encoder_dinov2/model.safetensors', 1217522888,
             '399fba97a95f22c36834418bc69373364a99af3a1153da1c0fb31db567c92e23'),
            ('transformer/diffusion_pytorch_model.safetensors', 5758280104,
             '9192b5923f7b605b394192809aa2ceb73bf0f4009674d8e3b999b45bb97d4bf2'),
            ('vae/diffusion_pytorch_model.safetensors', 970685468,
             'a2e667c24927a5a35e5f19fcb4c75890e9399aa966b6db8131d7df733a750c8b'),
        )),
}
