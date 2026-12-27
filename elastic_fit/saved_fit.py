from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import struct
from uuid import uuid4

import bmesh
import bpy
import numpy as np

_ORIGINALS = "_efit_originals"
_MESH_KEY = "_efit_saved_fit_key"
_MESH = "_efit_saved_fit_mesh"
_TOPOLOGY = "_efit_saved_fit_topology"
_PREVIEW = "_efit_pending_preview"
_ORDERED_KEY_PREFIX = "v2_"


def _row_name(key, domain):
    return f".efit_rows_{key}_{domain.lower()}"


def _restore_rows(mesh, name, domain, values):
    if mesh.attributes.get(name) is None:
        layer = mesh.attributes.new(name, "INT", domain)
        layer.data.foreach_set("value", values)


def _remove_rows(mesh, key, domain, rollback=None):
    if isinstance(key, str) and key.startswith(_ORDERED_KEY_PREFIX):
        name = _row_name(key, domain)
        layer = mesh.attributes.get(name)
        if layer is not None and layer.domain == domain and layer.data_type == "INT":
            if rollback is not None:
                # The previous Saved fit may already have had its rows reordered.
                values = np.empty(len(layer.data), dtype=np.int32)
                layer.data.foreach_get("value", values)
                rollback.callback(_restore_rows, mesh, name, domain, values)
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
        if mesh.get(_PREVIEW) != self._key:
            raise ValueError("The Preview marker changed. Undo back to before Fit.")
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

    def finish_apply(self, cloth, originals, *, rollback=None):
        """Promote this Preview, retaining undo until the caller commits Apply."""
        mesh = cloth.data
        if preview_record(cloth) is None or mesh.get(_PREVIEW) != self._key:
            raise ValueError("The Preview recovery point changed. Undo back to before Fit.")
        previous_key = cloth.get(_MESH_KEY) if _matches_mesh(cloth) else None
        with ExitStack() as changes:
            for field in (_MESH_KEY, _MESH, _TOPOLOGY):
                changes.callback(_set_property, cloth, field, cloth.get(field))
            changes.callback(_set_property, mesh, _MESH_KEY, mesh.get(_MESH_KEY))
            cloth[_TOPOLOGY] = self._topology
            cloth[_MESH_KEY] = mesh[_MESH_KEY] = self._key
            cloth[_MESH] = mesh
            _discard_rows(mesh, previous_key, changes)
            _remove_rows(mesh, self._key, "CORNER", changes)
            _preserve_property(mesh, _PREVIEW, changes)
            _preserve_property(cloth, _PREVIEW, changes)
            del mesh[_PREVIEW]
            del cloth[_PREVIEW]
            _preserve_property(cloth, _ORIGINALS, changes)
            cloth[_ORIGINALS] = originals.ravel().tolist()
            undo = changes.pop_all()
            if rollback is not None:
                rollback.callback(undo.close)


def _set_property(owner, key, value):
    if value is None:
        if key in owner:
            del owner[key]
    else:
        owner[key] = value


def _preserve_property(owner, key, rollback):
    # IDProperty views borrow storage from the owner and cannot outlive its deletion.
    value = owner.get(key)
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    elif hasattr(value, "to_list"):
        value = value.to_list()
    rollback.callback(_set_property, owner, key, value)


@contextmanager
def stage_preview(cloth, coordinates, *, track_uvs=False):
    """Persist an independent cancellation point. Loading a file loses the live session."""
    mesh = cloth.data
    if _PREVIEW in cloth:
        raise ValueError("Return the original mesh to the clothing and recover its unfinished Preview first.")
    key = _ORDERED_KEY_PREFIX + uuid4().hex
    with ExitStack() as rollback:
        _stage_rows(mesh, key, "POINT", rollback)
        if track_uvs:
            _stage_rows(mesh, key, "CORNER", rollback)
        layout = PreviewLayout(key, len(coordinates), len(mesh.loops) if track_uvs else None, _topology(mesh), _edge_layout(mesh))
        rollback.callback(_set_property, mesh, _PREVIEW, mesh.get(_PREVIEW))
        mesh[_PREVIEW] = key
        rollback.callback(_set_property, cloth, _PREVIEW, None)
        cloth[_PREVIEW] = {
            _ORIGINALS: coordinates.ravel().tolist(), _TOPOLOGY: layout._topology,
            _MESH_KEY: key, _MESH: mesh, "smoothing": {},
        }
        yield layout
        rollback.pop_all()


def preview_record(cloth):
    if cloth is None or cloth.type != "MESH" or cloth.data is None:
        return None
    record = cloth.get(_PREVIEW)
    if hasattr(record, "get") and record.get(_MESH) == cloth.data and _PREVIEW in cloth.data and record.get(_MESH_KEY) == cloth.data[_PREVIEW]:
        return record
    return None


def discard_preview(cloth):
    _discard_rows(cloth.data, cloth.data[_PREVIEW])
    del cloth.data[_PREVIEW]
    del cloth[_PREVIEW]


def discard_copy_markers(mesh):
    """Only for a new working copy. Temporary smoothing bakes still need row identities."""
    for field in (_MESH_KEY, _PREVIEW):
        if field in mesh:
            _discard_rows(mesh, mesh[field])
            del mesh[field]


def _discard_rows(mesh, key, rollback=None):
    _remove_rows(mesh, key, "CORNER", rollback)
    _remove_rows(mesh, key, "POINT", rollback)


def _fit_references(obj, mesh):
    preview = obj.get(_PREVIEW)
    return int(obj.get(_MESH) == mesh) + int(hasattr(preview, "get") and preview.get(_MESH) == mesh)


def data_users(obj):
    """Exclude fit recovery references, including stale ones on independent copies."""
    data = obj.data
    users = data.users - data.use_fake_user
    if obj.type != "MESH":
        return users
    users -= _fit_references(obj, data)
    if users > 1:
        # Making a duplicate single-user changes its data but not its Saved fit
        # pointer. Keep every other reference, including links in other scenes.
        for other in bpy.data.objects:
            if other.type == "MESH" and other.data != data:
                users -= _fit_references(other, data)
                if users == 1:
                    break
    return users


def _matches_mesh(cloth):
    if cloth is None or cloth.type != "MESH" or cloth.data is None:
        return False
    mesh = cloth.data
    key = cloth.get(_MESH_KEY)
    # Copies inherit all row markers and can take the old name. Only the
    # object-side ID reference tracks a rename and survives save/reopen.
    return key is not None and mesh.get(_MESH_KEY) == key and cloth.get(_MESH) == mesh


def _restore_record(cloth):
    # Never fall back to the earlier Saved fit while a Preview is detached.
    if cloth is not None and _PREVIEW in cloth:
        return preview_record(cloth)
    if not _matches_mesh(cloth):
        return None
    original = cloth.get(_ORIGINALS)
    if hasattr(original, "__len__") and len(original) == 3 * len(cloth.data.vertices):
        return cloth
    return None


def can_restore(cloth):
    """Cheap poll check. Recheck topology before any writes."""
    return _restore_record(cloth) is not None


def shared_saved_fit_clothing(cloth: bpy.types.Object) -> bpy.types.Object | None:
    mesh = cloth.data
    if data_users(cloth) < 2:
        return None
    for other in bpy.data.objects:
        if other != cloth and other.data == mesh:
            record = _restore_record(other)
            if record is not None and _topology(mesh) == record.get(_TOPOLOGY):
                return other
    return None


def restore_coordinates(cloth):
    record = _restore_record(cloth)
    if record is None:
        return None
    mesh = cloth.data
    key = record.get(_MESH_KEY)
    if not isinstance(key, str) or not key.startswith(_ORDERED_KEY_PREFIX):
        raise ValueError("This older Saved fit has no vertex identities. Remove Fit cannot safely restore it.")
    if mesh.is_editmode:
        raise ValueError("Switch the clothing to Object Mode before using Remove Fit.")
    if cloth.library or cloth.override_library or mesh.library or mesh.override_library:
        raise ValueError("Make the clothing and its mesh local before using Remove Fit.")
    if mesh.shape_keys:
        raise ValueError("The clothing now has shape keys. Restore a copy without those keys before using Remove Fit.")
    if _topology(mesh) != record.get(_TOPOLOGY):
        raise ValueError("Clothing topology no longer matches the saved fit.")
    _require_order(mesh, key, "POINT", len(mesh.vertices))
    try:
        flat = np.asarray(record.get(_ORIGINALS), dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("The Saved fit does not contain valid coordinates.") from exc
    limit = float(np.finfo(np.float32).max)
    if flat.shape != (3 * len(mesh.vertices),) or not (-limit <= flat.min(initial=0.0) and flat.max(initial=0.0) <= limit):
        raise ValueError("The Saved fit does not contain valid coordinates.")
    return flat


def discard(cloth):
    if _matches_mesh(cloth):
        _discard_rows(cloth.data, cloth.get(_MESH_KEY))
        del cloth.data[_MESH_KEY]
    for key in (_ORIGINALS, _MESH_KEY, _MESH, _TOPOLOGY, _PREVIEW):
        _set_property(cloth, key, None)
