import hashlib
import struct
from uuid import uuid4

import bpy
import numpy as np

_ORIGINALS = "_efit_originals"
_MESH_KEY = "_efit_saved_fit_key"
_MESH_NAME = "_efit_saved_fit_mesh_name"
_TOPOLOGY = "_efit_saved_fit_topology"


def _topology(mesh):
    digest = hashlib.sha256()
    digest.update(struct.pack("<I", len(mesh.vertices)))
    for elements, field, width in ((mesh.edges, "vertices", 2), (mesh.loops, "vertex_index", 1), (mesh.polygons, "loop_total", 1)):
        values = np.empty(len(elements) * width, dtype="<i4")
        elements.foreach_get(field, values)
        digest.update(struct.pack("<I", len(elements)))
        digest.update(values.tobytes())
    return digest.hexdigest()


def _set_property(owner, key, value):
    if value is None:
        if key in owner:
            del owner[key]
    else:
        owner[key] = value


def stage(cloth, coordinates, rollback):
    """Record one saved fit and let the preview undo both sides on failure."""
    mesh = cloth.data
    previous = cloth.get(_ORIGINALS)
    if previous is not None:
        previous = list(previous)
    rollback.callback(_set_property, cloth, _ORIGINALS, previous)
    for field in (_MESH_KEY, _MESH_NAME, _TOPOLOGY):
        rollback.callback(_set_property, cloth, field, cloth.get(field))
    rollback.callback(_set_property, mesh, _MESH_KEY, mesh.get(_MESH_KEY))
    key = uuid4().hex
    cloth[_ORIGINALS] = coordinates.ravel().tolist()
    cloth[_TOPOLOGY] = _topology(mesh)
    cloth[_MESH_KEY] = key
    cloth[_MESH_NAME] = mesh.name
    mesh[_MESH_KEY] = key


def _matches_mesh(cloth):
    if cloth is None or cloth.type != "MESH" or cloth.data is None:
        return False
    mesh = cloth.data
    key = cloth.get(_MESH_KEY)
    # Blender duplicates mesh custom properties. The datablock name distinguishes
    # ordinary copies without adding a mesh user that blocks modifier application.
    return key is not None and mesh.name == cloth.get(_MESH_NAME) and mesh.get(_MESH_KEY) == key


def can_restore(cloth):
    """Cheap poll check. Recheck topology before any writes."""
    if not _matches_mesh(cloth):
        return False
    mesh = cloth.data
    original = cloth.get(_ORIGINALS)
    return original is not None and len(original) == 3 * len(mesh.vertices)


def shared_saved_fit_clothing(cloth: bpy.types.Object) -> bpy.types.Object | None:
    mesh = cloth.data
    if mesh.users < 2:
        return None
    for other in bpy.data.objects:
        if other != cloth and other.data == mesh and can_restore(other) and _topology(mesh) == other.get(_TOPOLOGY):
            return other
    return None


def restore_coordinates(cloth):
    if not can_restore(cloth):
        return None
    if _topology(cloth.data) != cloth.get(_TOPOLOGY):
        raise ValueError("Clothing topology no longer matches the saved fit.")
    return np.asarray(cloth[_ORIGINALS], dtype=np.float64)


def discard(cloth):
    if _matches_mesh(cloth):
        del cloth.data[_MESH_KEY]
    for key in (_ORIGINALS, _MESH_KEY, _MESH_NAME, _TOPOLOGY):
        _set_property(cloth, key, None)
