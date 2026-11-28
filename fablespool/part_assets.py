"""Validate the experimental normalized output contract for part generators."""

import hashlib
import json
import math
import re
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from .artifacts import valid_glb


MAX_PARTS = 24
MAX_PART_BYTES = 48 * 1024 * 1024
MAX_BUNDLE_BYTES = 256 * 1024 * 1024
PART_ID = re.compile(r'[a-z0-9_-]{1,32}')
MESH_NAME = re.compile(r'parts/[a-z0-9_-]{1,48}\.glb')
IDENTITY = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]


def affine(value):
    return isinstance(value, list) and len(value) == 4 and all(
        isinstance(row, list) and len(row) == 4 and all(type(item) in (float, int)
                                                       and math.isfinite(item) for item in row)
        for row in value) and value[3] == [0, 0, 0, 1]


def internal_glb(mesh):
    if not valid_glb(mesh[:12], len(mesh)) or mesh[16:20] != b'JSON':
        return False
    length = int.from_bytes(mesh[12:16], 'little')
    if length < 2 or 20 + length > len(mesh):
        return False
    contents = json.loads(mesh[20:20 + length])
    return bool(contents.get('meshes')) and all(
        'uri' not in entry or str(entry['uri']).startswith('data:')
        for key in ('buffers', 'images') for entry in contents.get(key, []))


def extract_parts(bundle, directory):
    """Extract only manifest-declared meshes. This directory is task-local scratch."""
    try:
        with ZipFile(bundle) as archive:
            infos = archive.infolist()
            files = {info.filename: info.file_size for info in infos}
            if (len(files) != len(infos) or len(files) > MAX_PARTS + 1
                    or sum(files.values()) > MAX_BUNDLE_BYTES or not 0 < files.get('parts.json', 0) <= 64 * 1024):
                raise ValueError('部件包的数量或大小超出限制。')
            manifest = json.loads(archive.read('parts.json'))
            if manifest['schema_version'] != 1 or manifest['units'] not in ('m', 'mm') or manifest['space'] != 'blender_z_up':
                raise ValueError('部件包版本、单位或坐标系不受支持。')
            rows = manifest['parts']
            if not 1 <= len(rows) <= MAX_PARTS:
                raise ValueError('部件清单为空或过大。')
            entities = {}
            for row in rows:
                name, path = row['id'], row['path']
                if (not PART_ID.fullmatch(name) or name in entities or not MESH_NAME.fullmatch(path)
                        or not 0 < files.get(path, 0) <= MAX_PART_BYTES or not affine(row['transform'])
                        or not isinstance(row.get('source_node'), str) or not 0 < len(row['source_node']) <= 80):
                    raise ValueError('部件标识、文件或位姿无效。')
                entities[name] = row
            paths = {row['path'] for row in rows}
            if len(paths) != len(rows) or paths | {'parts.json'} != files.keys():
                raise ValueError('部件包含未声明文件或重复归属。')
            for name in entities:
                parents = set()
                ancestor = name
                while ancestor is not None:
                    if ancestor in parents or ancestor not in entities:
                        raise ValueError('部件的父级关系无效。')
                    parents.add(ancestor)
                    ancestor = entities[ancestor].get('parent')
            for row in rows:
                mesh = archive.read(row['path'])
                if hashlib.sha256(mesh).hexdigest() != row['sha256'] or not internal_glb(mesh):
                    raise ValueError('部件文件校验失败。')
                destination = directory.joinpath(*PurePosixPath(row['path']).parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(mesh)
            return manifest
    except (BadZipFile, KeyError, OSError, RuntimeError, TypeError, OverflowError) as error:
        raise ValueError('部件包不完整或无法读取。') from error
