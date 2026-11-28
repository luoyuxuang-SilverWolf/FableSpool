"""FableSpool's built-in node for the local Hunyuan workflow."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch


class HunyuanSurface:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {
            'voxel': ('VOXEL',),
            'threshold': ('FLOAT', {'default': .6, 'min': -1, 'max': 1}),
            'subject_only': ('BOOLEAN', {'default': False}),
        }}

    RETURN_TYPES = ('MESH',)
    FUNCTION = 'extract'
    CATEGORY = '3d'

    def extract(self, voxel, threshold, subject_only):
        from comfy_api.latest import Types

        with TemporaryDirectory(prefix='fablespool-surface-') as scratch:
            source, target = Path(scratch) / 'field.npy', Path(scratch) / 'surface.npz'
            np.save(source, voxel.data[0].detach().float().cpu().numpy())
            command = [os.environ['FABLE_GEOMETRY_PYTHON'], '-I', '-B', os.environ['FABLE_GEOMETRY_SCRIPT'],
                       'surface', str(source), str(target), '--threshold', str(threshold)]
            if subject_only:
                command.append('--subject-only')
            subprocess.run(command, check=True, timeout=120, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            with np.load(target, allow_pickle=False) as mesh:
                return (Types.MESH(torch.from_numpy(mesh['vertices']).unsqueeze(0),
                                   torch.from_numpy(mesh['faces'].astype(np.int64)).unsqueeze(0)),)


NODE_CLASS_MAPPINGS = {'FableSpoolHunyuanSurface': HunyuanSurface}
