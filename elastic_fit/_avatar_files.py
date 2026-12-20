"""Local references and container checks for Blender's avatar importers."""

from contextlib import contextmanager
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from urllib.parse import unquote


_MAX_BYTES = 256 << 20
_MAX_JSON = 32 << 20
_GLB_HEADER = struct.Struct('<4s4I')
_VRM_EXTENSIONS = {
    'VRM', 'VRMC_vrm', 'VRMC_materials_mtoon', 'VRMC_springBone',
    'VRMC_node_constraint', 'VRMC_materials_hdr_emissiveMultiplier',
}


def local_file(folder, name):
    """Never follow an asset reference outside the model's directory tree."""
    name = name.replace('\\', '/')
    if not name or name.startswith(('/', '~')) or ':' in name or '\0' in name or '..' in name.split('/'):
        raise ValueError(f'Keep model resources in the model folder: {name!r}.')
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError(f'Missing or external model resource: {name!r}.')
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError(f'The model resource {name!r} exceeds 256 MiB.')
    return path


def _directives(path):
    with path.open('rb') as stream:
        while line := stream.readline(1 << 20):
            if len(line) == 1 << 20 or b'\0' in line or b'\r' in line.rstrip(b'\r\n') or line.rstrip().endswith(b'\\'):
                raise ValueError('Use plain OBJ and MTL lines shorter than 1 MiB without continuations.')
            parts = line.removeprefix(b'\xef\xbb\xbf').strip().split(None, 1)
            if len(parts) == 2:
                yield parts[0].lower(), parts[1]


def _map_name(value):
    # Keep spaces in image names. Consume the standard OBJ texture-map flags
    # before validating the path that Blender will read.
    if len(value) > 4096:
        raise ValueError('The OBJ texture path and options exceed 4096 bytes.')
    while value.startswith(b'-'):
        option, _, value = value.partition(b' ')
        value = value.lstrip()
        if option in (b'-o', b'-s', b'-t'):
            for _ in range(3):
                token, _, rest = value.partition(b' ')
                try:
                    float(token)
                except ValueError:
                    break
                value = rest.lstrip()
        elif option in (b'-mm', b'-blendu', b'-blendv', b'-boost', b'-bm', b'-cc', b'-clamp', b'-imfchan', b'-texres', b'-type'):
            for _ in range(2 if option == b'-mm' else 1):
                value = value.partition(b' ')[2].lstrip()
        else:
            raise ValueError('Unsupported OBJ texture option. Use a local texture file.')
    return value.decode('utf-8').strip('"')


def check_obj(path):
    # The native OBJ reader can also pick up a same-stem MTL implicitly.
    libraries = set()
    fallback = path.with_suffix('.mtl')
    if fallback.exists():
        libraries.add(local_file(path.parent, fallback.name))
    references = 0
    for directive, value in _directives(path):
        if directive == b'mtllib':
            references += 1
            if references > 256 or len(value) > 4096:
                raise ValueError('Use at most 256 OBJ material references with paths up to 4096 bytes.')
            libraries.add(local_file(path.parent, value.decode('utf-8').strip('"')))
    if sum(library.stat().st_size for library in libraries) > _MAX_JSON:
        raise ValueError('The OBJ material libraries exceed 32 MiB.')
    maps = 0
    for library in libraries:
        for directive, value in _directives(library):
            if directive.startswith(b'map_') or directive in (b'bump', b'disp', b'decal', b'refl', b'norm'):
                maps += 1
                if maps > 16384:
                    raise ValueError('The OBJ material libraries exceed 16384 texture maps.')
                local_file(library.parent, _map_name(value.replace(b'\t', b' ')))


def _gltf_json(stream, path, size):
    if path.suffix.lower() == '.gltf':
        length = size
    else:
        header = stream.read(_GLB_HEADER.size)
        if len(header) != _GLB_HEADER.size:
            raise ValueError('Incomplete GLB header.')
        magic, version, total, length, kind = _GLB_HEADER.unpack(header)
        if magic != b'glTF' or version != 2 or total != size or kind != 0x4E4F534A or length % 4:
            raise ValueError('Use a complete GLB 2.0 or VRM file.')
    if length > _MAX_JSON or length > size - stream.tell():
        raise ValueError('Use a complete glTF JSON block up to 32 MiB.')
    data = json.loads(stream.read(length))
    if not isinstance(data, dict) or data.get('asset', {}).get('version') != '2.0':
        raise ValueError('Use glTF 2.0.')
    return data


def _check_resources(data, folder):
    external = False
    for section in ('buffers', 'images'):
        resources = data.get(section, ())
        if len(resources) > 16384:
            raise ValueError(f'The glTF has too many {section}.')
        for resource in resources:
            uri = resource.get('uri')
            if uri is not None and not uri.startswith('data:'):
                if len(uri) > 4096:
                    raise ValueError('A glTF resource path exceeds 4096 characters.')
                local_file(folder, unquote(uri))
                external = True
    # Sparse or zero-initialized accessors can request huge allocations even
    # in a tiny JSON file. Bound the decoded array sizes before Blender runs.
    total = 0
    widths = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT2': 4, 'MAT3': 9, 'MAT4': 16}
    accessors = data.get('accessors', ())
    for accessor in accessors:
        count = accessor['count']
        if type(count) is not int or not 0 < count <= 6_000_000:
            raise ValueError('Invalid or oversized glTF accessor.')
        total += count * widths[accessor['type']]
        if total > 64_000_000:
            raise ValueError('The glTF arrays exceed 64 million values.')
    # Many primitives can share the same input array. A shape key spans
    # the entire mesh, including vertices in other material slots.
    points = 0
    for mesh in data.get('meshes', ()):
        vertices = targets = 0
        for primitive in mesh['primitives']:
            index = primitive['attributes']['POSITION']
            if type(index) is not int or not 0 <= index < len(accessors):
                raise ValueError('A glTF primitive refers to a missing position array.')
            vertices += accessors[index]['count']
            targets = max(targets, len(primitive.get('targets', ())))
        points += vertices * (targets + 1)
        if targets > 2048 or points > 16_000_000:
            raise ValueError('The glTF shape keys or vertex count exceed the avatar import limits.')
    return external


@contextmanager
def gltf_path(path):
    """Import VRM as glTF geometry, not as a VRM animation/runtime setup."""
    size = path.stat().st_size
    with path.open('rb') as stream:
        try:
            data = _gltf_json(stream, path, size)
            external = _check_resources(data, path.parent)
            required = data.get('extensionsRequired', [])
            standard = [ext for ext in required if ext not in _VRM_EXTENSIONS]
        except (AttributeError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError('Invalid glTF data. Choose a complete avatar file.') from exc
        if path.suffix.lower() != '.vrm' or standard == required:
            del data
            yield path
            return
        if external:
            raise ValueError('Use a self-contained VRM with embedded images and buffers.')
        # Blender rejects unavailable required extensions. Relax only the
        # VRM metadata in a temporary GLB. Other required extensions remain
        # mandatory and the original file and binary chunks stay untouched.
        if standard:
            data['extensionsRequired'] = standard
        else:
            del data['extensionsRequired']
        payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        payload += b' ' * (-len(payload) % 4)
        remaining = size - stream.tell()
        total = _GLB_HEADER.size + len(payload) + remaining
        with TemporaryDirectory() as directory:
            staged = Path(directory) / 'avatar.glb'
            with staged.open('wb') as output:
                output.write(_GLB_HEADER.pack(b'glTF', 2, total, len(payload), 0x4E4F534A))
                output.write(payload)
                while remaining:
                    chunk = stream.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ValueError('The VRM file ended inside a binary chunk.')
                    output.write(chunk)
                    remaining -= len(chunk)
            yield staged
