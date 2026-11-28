"""Stage the Python 3.13 CPU worker and its Windows wheel dependencies."""

import argparse
import importlib.metadata
import shutil
import subprocess
import sys
from pathlib import Path


PACKAGES = (
    'flatbuffers', 'imageio', 'lazy-loader', 'networkx', 'numpy', 'onnxruntime', 'packaging',
    'Pillow', 'protobuf', 'scikit-image', 'scipy', 'tifffile',
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('embedded', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('worker', type=Path)
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 13) or not (args.embedded / 'python313.zip').is_file():
        parser.error('Use x64 Python 3.13 for the wheel environment and the embeddable interpreter.')
    args.target.mkdir(parents=True, exist_ok=True)
    (args.target / 'packages').mkdir()
    for source in args.embedded.iterdir():
        if source.suffix in ('.dll', '.pyd') or source.name in ('python.exe', 'python313.zip', 'LICENSE.txt'):
            shutil.copyfile(source, args.target / source.name)
    (args.target / 'python313._pth').write_text('python313.zip\n.\npackages\n', encoding='ascii')
    for name in PACKAGES:
        package = importlib.metadata.distribution(name)
        for relative in package.files:
            if set(relative.parts) & {'..', '__pycache__', 'tests', 'test'}:
                continue
            if relative.parts[:2] in (('onnxruntime', 'tools'), ('onnxruntime', 'quantization'),
                                     ('onnxruntime', 'transformers')):
                continue
            source = package.locate_file(relative)
            target = args.target / 'packages' / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    subprocess.run([str(args.target / 'python.exe'), '-I', '-B', str(args.worker), 'probe'], check=True)


if __name__ == '__main__':
    main()
