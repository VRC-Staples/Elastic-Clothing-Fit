"""Read PMX 2.0/2.1 and PMD 1.0 into bounded, Blender-independent avatar data."""

from dataclasses import dataclass
from struct import Struct

import numpy as np


# Bound expanded data as well as the file. One sparse expression can become
# a full copy of every vertex when Blender creates a shape key.
_MAX_VERTICES = 1_000_000
_MAX_INDICES = 6_000_000
_MAX_BONES = 4096
_MAX_MORPHS = 2048
_MAX_KEY_POINTS = 16_000_000
_MAX_OFFSETS = 4_000_000
_SCALE = 0.08  # MMD units to meters
_U8 = Struct('<B')
_U16 = Struct('<H')
_U32 = Struct('<I')
_F32 = Struct('<f')
_VEC3 = Struct('<3f')
_COLOR = Struct('<4f')
_VERTEX = Struct('<8f')
_SIGNED = {1: Struct('<b'), 2: Struct('<h'), 4: Struct('<i')}
_UNSIGNED = {1: _U8, 2: _U16, 4: _U32}


@dataclass(slots=True)
class _Material:
    name: str
    color: tuple
    texture: str
    two_sided: bool
    triangles: int


@dataclass(slots=True)
class _Bone:
    name: str
    head: tuple
    parent: int
    target: int
    offset: tuple


@dataclass(slots=True)
class _Expression:
    name: str
    vertices: np.ndarray
    delta: np.ndarray


@dataclass(slots=True)
class Model:
    name: str
    vertices: np.ndarray
    normals: np.ndarray
    uv: np.ndarray
    bone_ids: np.ndarray
    weights: np.ndarray
    faces: np.ndarray
    materials: list
    bones: list
    expressions: list
    linearized: bool = False
    skipped_morphs: int = 0


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def advance(self, size):
        start = self.pos
        if size > len(self.data) - start:
            raise ValueError('The MMD file ended inside a record. Choose a complete file.')
        self.pos += size
        return start

    def read(self, fmt):
        return fmt.unpack_from(self.data, self.advance(fmt.size))

    def number(self, fmt):
        return self.read(fmt)[0]

    def count(self, limit, fmt=_U32):
        count = self.number(fmt)
        if count > limit:
            raise ValueError(f'An MMD record count ({count}) exceeds the limit of {limit}.')
        return count

    def array(self, dtype, count):
        dtype = np.dtype(dtype)
        start = self.advance(dtype.itemsize * count)
        return np.frombuffer(self.data, dtype, count, start)

    def fixed(self, width):
        start = self.advance(width)
        return self.data[start:self.pos].split(b'\0', 1)[0].decode('cp932').strip()

    def text(self, limit=4096):
        start = self.advance(self.count(limit))
        return self.data[start:self.pos].decode(self.encoding).strip('\0 ')

    def name(self):
        local, english = self.text(), self.text()
        return local or english


def _point(x, y, z):
    # MMD uses a left-handed Y-up system. Swapping Y/Z also reverses winding.
    return (x * _SCALE, z * _SCALE, y * _SCALE)


def _faces(reader, width, vertex_count):
    count = reader.count(_MAX_INDICES)
    if not count or count % 3:
        raise ValueError('The MMD file has no complete triangle list.')
    faces = reader.array(f'<u{width}', count).reshape(-1, 3)
    if faces.max() >= vertex_count or any(np.any(faces[:, i] == faces[:, i - 1]) for i in range(3)):
        raise ValueError('An MMD triangle has a missing or repeated vertex.')
    return faces[:, ::-1].astype(np.int32, order='C')


def _triangle_count(reader):
    count = reader.count(_MAX_INDICES)
    if count % 3:
        raise ValueError('An MMD material ends inside a triangle.')
    return count // 3


def _pmx_vertices(reader, bone, extra_uv, version):
    count = reader.count(_MAX_VERTICES)
    if not count or count * (37 + extra_uv * 16 + bone.size) > len(reader.data) - reader.pos:
        raise ValueError('The PMX vertex list is empty or incomplete.')
    vertices = np.empty((count, 3), dtype=np.float32)
    normals = np.empty_like(vertices)
    uv = np.empty((count, 2), dtype=np.float32)
    ids = np.full((count, 4), -1, dtype=np.int32)
    weights = np.zeros((count, 4), dtype=np.float32)
    linearized = False
    for i in range(count):
        x, y, z, nx, ny, nz, u, v = reader.read(_VERTEX)
        vertices[i] = _point(x, y, z)
        normals[i] = nx, nz, ny
        uv[i] = u, 1 - v
        reader.advance(extra_uv * 16)
        kind = reader.number(_U8)
        if kind == 0:  # BDEF1
            ids[i, 0], weights[i, 0] = reader.number(bone), 1
        elif kind in (1, 3):  # BDEF2, SDEF
            ids[i, :2] = reader.number(bone), reader.number(bone)
            w = reader.number(_F32)
            weights[i, :2] = w, 1 - w
            if kind == 3:
                reader.advance(36)  # SDEF center and radii
                linearized = True
        elif kind == 2 or (kind == 4 and version == 2.1):  # BDEF4, QDEF
            ids[i] = [reader.number(bone) for _ in range(4)]
            weights[i] = reader.read(_COLOR)
            linearized |= kind == 4
        else:
            raise ValueError(f'Unknown PMX skinning method: {kind}.')
        reader.advance(4)  # edge scale
    return vertices, normals, uv, ids, weights, linearized


def _pmx_materials(reader, tex):
    textures = [reader.text() for _ in range(reader.count(16384))]
    materials = []
    for i in range(reader.count(4096)):
        name = reader.name() or f'Material {i + 1}'
        color = reader.read(_COLOR)
        reader.advance(28)  # specular, shininess and ambient
        flags = reader.number(_U8)
        reader.advance(20)  # edge color and size
        index = reader.number(tex)
        if not -1 <= index < len(textures):
            raise ValueError(f'Invalid texture index on {name}.')
        reader.advance(tex.size + 1)  # sphere texture and mode
        shared_toon = reader.count(1, _U8)
        reader.advance(1 if shared_toon else tex.size)
        reader.advance(reader.count(1 << 20))  # memo
        materials.append(_Material(name, color, '' if index == -1 else textures[index], bool(flags & 1), _triangle_count(reader)))
    return materials


def _pmx_bones(reader, bone):
    bones = []
    for i in range(reader.count(_MAX_BONES)):
        name = reader.name() or f'Bone {i + 1}'
        head = _point(*reader.read(_VEC3))
        parent = reader.number(bone)
        reader.advance(4)  # transform order
        flags = reader.number(_U16)
        target, offset = -1, (0, 0, 0)
        if flags & 1:
            target = reader.number(bone)
        else:
            offset = _point(*reader.read(_VEC3))
        bones.append(_Bone(name, head, parent, target, offset))
        if flags & 0x300:  # inherit rotation or translation
            reader.advance(bone.size + 4)
        if flags & 0x400:
            reader.advance(12)  # fixed axis
        if flags & 0x800:
            reader.advance(24)  # local axes
        if flags & 0x2000:
            reader.advance(4)  # external parent
        if flags & 0x20:
            reader.advance(bone.size + 8)  # IK target, iterations and angle
            for _ in range(reader.count(_MAX_BONES)):
                reader.advance(bone.size)
                if reader.count(1, _U8):
                    reader.advance(24)  # IK limits
    return bones


def _expression(reader, name, count, width, vertex_count, base=None):
    rows = reader.array([('id', f'<u{width}'), ('xyz', '<f4', 3)], count)
    indices = rows['id']
    if count and indices.max() >= (len(base) if base is not None else vertex_count):
        raise ValueError(f'The expression {name} refers to a missing vertex.')
    if base is not None:
        indices = base[indices]
    delta = rows['xyz'][:, (0, 2, 1)]
    delta *= _SCALE
    if not np.isfinite(delta).all():
        raise ValueError(f'The expression {name} has invalid coordinates.')
    return _Expression(name, indices, delta)


def _group_expressions(groups, expressions, count, remaining):
    # Group offsets can refer forward. Only emit a slider if all components
    # are vertex expressions. Bound expansion before materializing each mix.
    depth = 0
    while groups:
        depth += 1
        if depth > 256:
            raise ValueError('The PMX expression groups are nested too deeply.')
        ready = [i for i, (_, refs) in groups.items() if all(j not in groups for j, _ in refs)]
        if not ready:
            raise ValueError('The PMX expression groups contain a cycle.')
        for i in ready:
            name, refs = groups.pop(i)
            if any(not 0 <= j < count for j, _ in refs):
                raise ValueError(f'The group {name} refers to a missing expression.')
            if not refs or any(j not in expressions for j, _ in refs):
                continue
            remaining -= sum(len(expressions[j].vertices) for j, _ in refs)
            if remaining < 0:
                raise ValueError('The PMX expression groups expand to too many offsets.')
            indices = np.concatenate([expressions[j].vertices for j, _ in refs])
            delta = np.concatenate([expressions[j].delta * w for j, w in refs])
            if not np.isfinite(delta).all():
                raise ValueError(f'The expression group {name} has invalid weights.')
            expressions[i] = _Expression(name, indices, delta)


def _pmx_morphs(reader, vertex_count, vertex, material, bone, morph, rigid, version):
    count = reader.count(_MAX_MORPHS)
    remaining = _MAX_OFFSETS
    groups, expressions = {}, {}
    group_entries = 0
    # Bone, UV and material changes do not have a mesh shape-key equivalent.
    sizes = {2: bone.size + 28, **{k: vertex.size + 16 for k in range(3, 8)}, 8: material.size + 113}
    if version == 2.1:
        sizes.update({9: morph.size + 4, 10: rigid.size + 25})
    for i in range(count):
        name = reader.name() or f'Expression {i + 1}'
        reader.advance(1)  # display panel
        kind = reader.number(_U8)
        n = reader.count(remaining)
        remaining -= n
        if kind == 0:
            group_entries += n
            if n > _MAX_MORPHS or group_entries > 65536:
                raise ValueError(f'Too many PMX group entries at {name}.')
            groups[i] = name, [(reader.number(morph), reader.number(_F32)) for _ in range(n)]
        elif kind == 1:
            if n:
                expressions[i] = _expression(reader, name, n, vertex.size, vertex_count)
        elif kind in sizes:
            reader.advance(sizes[kind] * n)
        else:
            raise ValueError(f'Unknown PMX morph type: {kind}.')
    _group_expressions(groups, expressions, count, remaining)
    return [expressions[i] for i in sorted(expressions)], count - len(expressions)


def _pmx_tail(reader, vertex, material, bone, morph, rigid, version):
    # Even though MMD display frames and physics are not Blender rig data,
    # walk their records so truncated files cannot pass as complete avatars.
    remaining = 1_000_000
    for _ in range(reader.count(8192)):
        reader.name()
        reader.advance(1)
        count = reader.count(remaining)
        remaining -= count
        for _ in range(count):
            reader.advance(morph.size if reader.count(1, _U8) else bone.size)
    for _ in range(reader.count(65536)):
        reader.name()
        reader.advance(bone.size + 61)
    for _ in range(reader.count(65536)):
        reader.name()
        reader.advance(1 + 2 * rigid.size + 96)
    if version == 2.1:
        for _ in range(reader.count(4096)):
            reader.name()
            reader.advance(125 + material.size)
            reader.advance(reader.count(_MAX_VERTICES) * (rigid.size + vertex.size + 1))
            reader.advance(reader.count(_MAX_VERTICES) * vertex.size)


def _pmx(reader):
    version = reader.number(_F32)
    if version not in (2.0, float(np.float32(2.1))) or reader.number(_U8) != 8:
        raise ValueError('Use a PMX 2.0 or 2.1 file.')
    version = round(version, 1)
    reader.encoding = ('utf-16-le', 'utf-8')[reader.count(1, _U8)]
    extra_uv = reader.count(4, _U8)
    widths = reader.read(Struct('<6B'))
    if not all(n in _SIGNED for n in widths):
        raise ValueError('Invalid PMX index width. Use 1, 2 or 4 bytes.')
    vertex = _UNSIGNED[widths[0]]
    texture, material, bone, morph, rigid = (_SIGNED[n] for n in widths[1:])
    name = reader.name()
    for _ in range(2):
        reader.advance(reader.count(1 << 20))  # comments
    coords, normals, uv, ids, weights, linearized = _pmx_vertices(reader, bone, extra_uv, version)
    faces = _faces(reader, vertex.size, len(coords))
    materials = _pmx_materials(reader, texture)
    bones = _pmx_bones(reader, bone)
    expressions, skipped = _pmx_morphs(reader, len(coords), vertex, material, bone, morph, rigid, version)
    _pmx_tail(reader, vertex, material, bone, morph, rigid, version)
    return Model(name, coords, normals, uv, ids, weights, faces, materials, bones, expressions, linearized, skipped)


def _pmd_morphs(reader, vertex_count, count):
    remaining = _MAX_OFFSETS
    expressions = []
    base = None
    for i in range(count):
        name = reader.fixed(20) or f'Expression {i}'
        n = reader.count(remaining)
        remaining -= n
        kind = reader.count(4, _U8)
        if (i == 0) != (kind == 0):
            raise ValueError('The PMD morph list must start with one base map.')
        if kind == 0:
            # PMD expressions index this table, not the model vertex array.
            base = reader.array([('id', '<u4'), ('xyz', '<f4', 3)], n)['id']
            if n and base.max() >= vertex_count:
                raise ValueError('The PMD base morph refers to a missing vertex.')
        elif n:
            expressions.append(_expression(reader, name, n, 4, vertex_count, base))
    return expressions


def _pmd_tail(reader, bones, morphs):
    reader.advance(reader.number(_U8) * 2)  # expression display
    frames = reader.number(_U8)
    reader.advance(frames * 50)
    reader.advance(reader.count(65536) * 3)  # bone display entries
    if reader.pos < len(reader.data):  # optional English names and toon textures
        if reader.count(1, _U8):
            reader.advance(276 + bones * 20 + max(morphs - 1, 0) * 20 + frames * 50)
        reader.advance(1000)
    if reader.pos < len(reader.data):  # optional physics
        reader.advance(reader.count(65536) * 83)
        reader.advance(reader.count(65536) * 124)


def _pmd(reader):
    if reader.number(_F32) != 1:
        raise ValueError('Use a PMD 1.0 file.')
    name = reader.fixed(20)
    reader.advance(256)
    rows = reader.array([('co', '<f4', 3), ('normal', '<f4', 3), ('uv', '<f4', 2), ('bones', '<u2', 2), ('weight', 'u1'), ('edge', 'u1')],
                        reader.count(_MAX_VERTICES))
    coords = rows['co'][:, (0, 2, 1)]
    coords *= _SCALE
    normals = rows['normal'][:, (0, 2, 1)]
    uv = rows['uv'].copy()
    uv[:, 1] = 1 - uv[:, 1]
    weights = np.empty((len(rows), 2), dtype=np.float32)
    weights[:, 0] = rows['weight'] / 100
    weights[:, 1] = 1 - weights[:, 0]
    ids = rows['bones'].astype(np.int32)
    ids[ids == 65535] = -1
    faces = _faces(reader, 2, len(rows))
    materials = []
    for i in range(reader.count(4096)):
        color = reader.read(_COLOR)
        reader.advance(30)  # shininess, specular, ambient, toon and edge flags
        triangles = _triangle_count(reader)
        texture = reader.fixed(20).split('*', 1)[0]
        if texture.lower().endswith(('.sph', '.spa')):
            texture = ''
        materials.append(_Material(f'Material {i + 1}', color, texture, color[3] < 1, triangles))
    bones = []
    for i in range(reader.count(_MAX_BONES, _U16)):
        label = reader.fixed(20) or f'Bone {i + 1}'
        parent, target = reader.number(_U16), reader.number(_U16)
        reader.advance(3)  # type and IK parent
        bones.append(_Bone(label, _point(*reader.read(_VEC3)), -1 if parent == 65535 else parent,
                           -1 if target in (0, 65535) else target, (0, 0, 0)))
    for _ in range(reader.count(_MAX_BONES, _U16)):
        reader.advance(4)
        links = reader.number(_U8)
        reader.advance(6 + links * 2)
    count = reader.count(_MAX_MORPHS, _U16)
    expressions = _pmd_morphs(reader, len(rows), count)
    _pmd_tail(reader, len(bones), count)
    return Model(name, coords, normals, uv, ids, weights, faces, materials, bones, expressions)


def _validate(model):
    if sum(m.triangles for m in model.materials) != len(model.faces):
        raise ValueError('The MMD materials do not cover the triangle list.')
    if not np.isfinite([m.color for m in model.materials]).all():
        raise ValueError('An MMD material has an invalid color.')
    if not all(-1e12 < a.min() and a.max() < 1e12 for a in (model.vertices, model.normals, model.uv)):
        raise ValueError('The MMD mesh has invalid coordinates.')
    if (len(model.expressions) + 1) * len(model.vertices) > _MAX_KEY_POINTS:
        raise ValueError('The MMD shape keys exceed 16 million vertex positions. Reduce the model first.')
    bones = model.bones
    for i, bone in enumerate(bones):
        if not all(abs(x) < 1e12 for x in (*bone.head, *bone.offset)) or not -1 <= bone.target < len(bones):
            raise ValueError(f'Invalid MMD bone: {bone.name}.')
        parent = bone.parent
        seen = {i}
        while parent != -1:
            if not 0 <= parent < len(bones) or parent in seen or len(seen) >= 256:
                raise ValueError(f'Invalid or excessively deep bone hierarchy at {bone.name}.')
            seen.add(parent)
            parent = bones[parent].parent
    weights, ids = model.weights, model.bone_ids
    if not np.isfinite(weights).all() or weights.min() < 0 or weights.max() > 1:
        raise ValueError('The MMD file has invalid skin weights.')
    if not bones and np.all(ids == -1):
        return
    if np.any(((ids < 0) | (ids >= len(bones))) & (weights > 0)):
        raise ValueError('An MMD skin weight refers to a missing bone.')
    totals = weights.sum(axis=1, keepdims=True)
    if np.any(totals <= 0):
        raise ValueError('An MMD vertex has no skin weight.')
    weights /= totals


def read_model(path):
    size = path.stat().st_size
    if size > 256 << 20:
        raise ValueError('Choose a PMX or PMD file no larger than 256 MiB.')
    with path.open('rb') as stream:
        reader = _Reader(stream.read(size + 1))
    signature = b'PMX ' if path.suffix.lower() == '.pmx' else b'Pmd'
    if not reader.data.startswith(signature):
        raise ValueError('The MMD header does not match the file name.')
    reader.advance(len(signature))
    model = _pmx(reader) if signature == b'PMX ' else _pmd(reader)
    if reader.pos != len(reader.data):
        raise ValueError('The MMD file has unexpected trailing data.')
    _validate(model)
    return model
