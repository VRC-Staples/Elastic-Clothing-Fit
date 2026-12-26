import math
import numpy as np

PANEL_CATEGORY = ".Staples. ECF"

EFIT_PREFIX = "EFit_"


def _mesh_poll(self, obj):
    return obj.type == "MESH"


def _armature_poll(self, obj):
    return obj.type == "ARMATURE"


def _calc_subdivisions(current_tris, target_tris):
    """Estimate the Simple Subdivision level for a target triangle count.

    Use fourfold growth per level as a quad-mesh estimate. Rounding the level
    can leave the result below the target.
    """
    if current_tris <= 0:
        return 1
    ratio = target_tris / current_tris
    if ratio <= 1:
        return 0
    levels = math.log(ratio) / math.log(4)
    return max(1, round(levels))


def _save_uvs(mesh):
    """Snapshot all UV layers on mesh into a dict keyed by layer name.

    Returns {layer_name: np.ndarray} flat float32 buffer in loop order.
    Uses foreach_get for a single C-level bulk read per layer.
    """
    uv_data = {}
    for uv_layer in mesh.uv_layers:
        buf = np.empty(len(uv_layer.data) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", buf)
        uv_data[uv_layer.name] = buf
    return uv_data


def _restore_uvs(mesh, uv_data):
    """Write UV coordinates saved by _save_uvs back onto mesh.

    Uses foreach_set for a single C-level bulk write per layer.
    """
    for layer_name, buf in uv_data.items():
        uv_layer = mesh.uv_layers.get(layer_name)
        if uv_layer is None:
            continue
        uv_layer.data.foreach_set("uv", buf)
