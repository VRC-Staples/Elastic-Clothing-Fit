from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import struct
from uuid import uuid4

import bmesh
import bpy
import numpy as np

_ORIGINALS = "_efit_originals"
_MESH_KEY = "_efit_saved_fit_key"
_MESH_NAME = "_efit_saved_fit_mesh_name"
_TOPOLOGY = "_efit_saved_fit_topology"
_ORDERED_KEY_PREFIX = "v2_"


def _row_name(key, domain):
    return f".efit_rows_{key}_{domain.lower()}"


def _remove_rows(mesh, key, domain):
    if isinstance(key, str) and key.startswith(_ORDERED_KEY_PREFIX):
        layer = mesh.attributes.get(_row_name(key, domain))
        if layer is not None and layer.domain == domain and layer.data_type == "INT":
            mesh.attributes.remove(layer)


def _stage_rows(mesh, key, domain, rollback):
    name = _row_name(key, domain)
    layer = mesh.attributes.new(name, "INT", domain)
    if layer.name != name:
        mesh.attributes.remove(layer)
        raise ValueError("Could not assign a unique name to the Fit row marker.")
    rollback.callback(_remove_rows, mesh, key, domain)
    layer.data.foreach_set("value", np.arange(1, len(layer.data) + 1, dtype=np.int32))


def _has_original_order(mesh, key, domain, count):
    name = _row_name(key, domain)
    if mesh.is_editmode:
        edit = bmesh.from_edit_mesh(mesh)
        layers = edit.verts.layers.int if domain == "POINT" else edit.loops.layers.int
        layer = layers.get(name)
        if layer is None:
            return False
        rows = edit.verts if domain == "POINT" else (loop for face in edit.faces for loop in face.loops)
        expected = 0
        for expected, row in enumerate(rows, 1):
            if row[layer] != expected:
                return False
        return expected == count

    layer = mesh.attributes.get(name)
    if layer is None or layer.domain != domain or layer.data_type != "INT" or len(layer.data) != count:
        return False
    values = np.empty(count, dtype=np.int32)
    layer.data.foreach_get("value", values)
    return bool(np.array_equal(values, np.arange(1, count + 1, dtype=np.int32)))


def _require_order(mesh, key, domain, count):
    if not _has_original_order(mesh, key, domain, count):
        label = "vertex" if domain == "POINT" else "UV corner"
        raise ValueError(f"Clothing {label} order no longer matches the fit. Restore it or undo back to before Fit.")


def _topology(mesh):
    digest = hashlib.sha256()
    digest.update(struct.pack("<I", len(mesh.vertices)))
    for elements, field, width in ((mesh.edges, "vertices", 2), (mesh.loops, "vertex_index", 1), (mesh.polygons, "loop_total", 1)):
        values = np.empty(len(elements) * width, dtype="<i4")
        elements.foreach_get(field, values)
        digest.update(struct.pack("<I", len(elements)))
        digest.update(values.tobytes())
    return digest.hexdigest()


def _edge_layout(mesh):
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    return edges


@dataclass(frozen=True)
class PreviewLayout:
    _key: str
    _points: int
    _corners: int | None
    _topology: str
    _edges: np.ndarray

    def require(self, mesh, *, restore_uvs=False, live=False):
        _require_order(mesh, self._key, "POINT", self._points)
        if restore_uvs and self._corners is not None:
            _require_order(mesh, self._key, "CORNER", self._corners)
        if live:
            # Prepared fit smoothing uses edges. Full topology matters when finishing.
            changed = not np.array_equal(_edge_layout(mesh), self._edges)
        else:
            changed = not mesh.is_editmode and _topology(mesh) != self._topology
        if changed:
            raise ValueError("Clothing topology changed during Preview. Undo back to before Fit.")

    def finish_apply(self, cloth):
        # The live Preview has verified the original mesh by identity, even after a rename.
        mesh = cloth.data
        _remove_rows(mesh, self._key, "CORNER")
        cloth[_MESH_NAME] = mesh.name


def _set_property(owner, key, value):
    if value is None:
        if key in owner:
            del owner[key]
    else:
        owner[key] = value


@contextmanager
def stage_preview(cloth, coordinates, rollback, *, track_uvs=False):
    """Stage a Saved fit and its Preview layout; shed the old markers on success."""
    mesh = cloth.data
    previous_key = cloth.get(_MESH_KEY) if _matches_mesh(cloth, check_name=False) else None
    previous = cloth.get(_ORIGINALS)
    if previous is not None:
        previous = list(previous)
    rollback.callback(_set_property, cloth, _ORIGINALS, previous)
    for field in (_MESH_KEY, _MESH_NAME, _TOPOLOGY):
        rollback.callback(_set_property, cloth, field, cloth.get(field))
    rollback.callback(_set_property, mesh, _MESH_KEY, mesh.get(_MESH_KEY))
    key = _ORDERED_KEY_PREFIX + uuid4().hex
    _stage_rows(mesh, key, "POINT", rollback)
    if track_uvs:
        _stage_rows(mesh, key, "CORNER", rollback)
    layout = PreviewLayout(key, len(coordinates), len(mesh.loops) if track_uvs else None, _topology(mesh), _edge_layout(mesh))
    cloth[_ORIGINALS] = coordinates.ravel().tolist()
    cloth[_TOPOLOGY] = layout._topology
    cloth[_MESH_KEY] = key
    cloth[_MESH_NAME] = mesh.name
    mesh[_MESH_KEY] = key
    yield layout
    _discard_rows(mesh, previous_key)


def _discard_rows(mesh, key):
    _remove_rows(mesh, key, "CORNER")
    _remove_rows(mesh, key, "POINT")


def _matches_mesh(cloth, *, check_name=True):
    if cloth is None or cloth.type != "MESH" or cloth.data is None:
        return False
    mesh = cloth.data
    key = cloth.get(_MESH_KEY)
    # Blender duplicates mesh custom properties. The datablock name distinguishes
    # ordinary copies without adding a mesh user that blocks modifier application.
    return key is not None and mesh.get(_MESH_KEY) == key and (not check_name or mesh.name == cloth.get(_MESH_NAME))


def can_restore(cloth):
    """Cheap poll check. Recheck topology before any writes."""
    if not _matches_mesh(cloth):
        return False
    mesh = cloth.data
    original = cloth.get(_ORIGINALS)
    return hasattr(original, "__len__") and len(original) == 3 * len(mesh.vertices)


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
    mesh = cloth.data
    key = cloth.get(_MESH_KEY)
    if not isinstance(key, str) or not key.startswith(_ORDERED_KEY_PREFIX):
        raise ValueError("This older Saved fit has no vertex identities. Remove Fit cannot safely restore it.")
    if mesh.is_editmode:
        raise ValueError("Switch the clothing to Object Mode before using Remove Fit.")
    if cloth.library or cloth.override_library or mesh.library or mesh.override_library:
        raise ValueError("Make the clothing and its mesh local before using Remove Fit.")
    if mesh.shape_keys:
        raise ValueError("The clothing now has shape keys. Restore a copy without those keys before using Remove Fit.")
    if _topology(mesh) != cloth.get(_TOPOLOGY):
        raise ValueError("Clothing topology no longer matches the saved fit.")
    _require_order(mesh, key, "POINT", len(mesh.vertices))
    try:
        flat = np.asarray(cloth[_ORIGINALS], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("The Saved fit does not contain valid coordinates.") from exc
    if flat.shape != (3 * len(mesh.vertices),) or not np.isfinite(flat).all():
        raise ValueError("The Saved fit does not contain valid coordinates.")
    return flat


def discard(cloth):
    if _matches_mesh(cloth, check_name=False):
        _discard_rows(cloth.data, cloth.get(_MESH_KEY))
        del cloth.data[_MESH_KEY]
    for key in (_ORIGINALS, _MESH_KEY, _MESH_NAME, _TOPOLOGY):
        _set_property(cloth, key, None)
