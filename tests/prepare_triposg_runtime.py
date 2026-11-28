"""Apply the Windows marching-cubes compatibility changes to a pinned dev checkout."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fablespool.model_files import TRIPOSG_CODE, TRIPOSG_REVISION


def prepare(root):
    upstream = root / 'upstream'
    pinned = subprocess.run(['git', '-C', str(upstream), 'rev-parse', 'HEAD'],
                            check=True, capture_output=True, text=True).stdout.strip()
    if pinned != TRIPOSG_CODE:
        raise ValueError('Unexpected TripoSG source revision.')
    path = upstream / 'triposg' / 'inference_utils.py'
    contents = path.read_text(encoding='utf-8')
    if '\nfrom diso import DiffDMC\n' in contents:
        contents = contents.replace('\nfrom diso import DiffDMC\n', '\n')
        contents = contents.replace('        dmc = DiffDMC(', '        from diso import DiffDMC\n        dmc = DiffDMC(')
    statement = 'high_res_occupancy[indices[:, 0], indices[:, 1], indices[:, 2]] = '
    fixed = statement + 'values.to(high_res_occupancy.dtype)'
    contents = contents.replace(statement + 'values\n', fixed + '\n')
    if fixed not in contents or '        from diso import DiffDMC' not in contents:
        raise ValueError('Cannot apply the pinned decoder compatibility patch.')
    path.write_text(contents, encoding='utf-8')
    (root / 'recipe.json').write_text(json.dumps({'commit': pinned, 'weights_revision': TRIPOSG_REVISION,
                                                'decoder': 'marching-cubes', 'compatibility': 1}), encoding='utf-8')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]).resolve(strict=True))
