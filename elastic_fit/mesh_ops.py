from contextlib import contextmanager

import bmesh
import bpy
from bpy.types import Operator

from .avatar_mesh import _AvatarOperation, _require_editable


@contextmanager
def _edit_active(context, obj):
    # Entering Edit Mode otherwise includes every selected mesh. Even a
    # selection-only separate could then cut faces out of a second object.
    others = [other for other in context.selected_objects if other != obj and other.type == "MESH"]
    try:
        for other in others:
            other.select_set(False)
        if bpy.ops.object.mode_set(mode="EDIT") != {"FINISHED"}:
            raise ValueError(f"Cannot edit '{obj.name}'.")
        try:
            yield
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        for other in others:
            other.select_set(True)


class _MeshOperation(_AvatarOperation):
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        obj = context.active_object
        if obj is None or obj.type != "MESH" or obj not in context.selected_objects:
            cls.poll_message_set("Select the active mesh first.")
            return False
        return True


class EFIT_OT_mesh_split(_MeshOperation, Operator):
    bl_idname = "efit.mesh_split"
    bl_label = "Split Mesh"
    bl_description = (
        "Split the active mesh into separate objects. "
        "Loose Parts: one object per disconnected piece. "
        "By Material: one object per material. "
        "By Vertex Group: one object for the group, one for everything else."
    )

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        p = context.scene.efit_props
        if p.mesh_split_mode == "BY_VERTEX_GROUP" and not p.mesh_split_group.strip():
            cls.poll_message_set("Enter a vertex group name in the Split field.")
            return False
        return True

    def run(self, context):
        p = context.scene.efit_props
        obj = context.active_object
        _require_editable(obj)
        mode = p.mesh_split_mode
        group_index = None
        if mode == "BY_VERTEX_GROUP":
            group_name = p.mesh_split_group.strip()
            group = obj.vertex_groups.get(group_name)
            if group is None:
                raise ValueError(f"Vertex group {group_name!r} not found on {obj.name!r}.")
            group_index = group.index
            if not any(g.group == group_index for v in obj.data.vertices for g in v.groups):
                raise ValueError(f"Assign vertices to '{group_name}' before splitting.")

        with _edit_active(context, obj):
            if group_index is not None:
                previous = obj.vertex_groups.active_index
                try:
                    obj.vertex_groups.active_index = group_index
                    bpy.ops.mesh.select_all(action="DESELECT")
                    bpy.ops.object.vertex_group_select()
                    result = bpy.ops.mesh.separate(type="SELECTED")
                finally:
                    obj.vertex_groups.active_index = previous
            elif mode == "BY_MATERIAL":
                result = bpy.ops.mesh.separate(type="MATERIAL")
            else:
                result = bpy.ops.mesh.separate(type="LOOSE")
        if "FINISHED" not in result:
            return "No separate parts found."
        return "Mesh split."


class EFIT_OT_mesh_join(_MeshOperation, Operator):
    bl_idname = "efit.mesh_join"
    bl_label = "Join Meshes"
    bl_description = "Combine all selected mesh objects into the active one. Optionally merges overlapping vertices within the set distance."

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not any(o.type == "MESH" and o != context.active_object for o in context.selected_objects):
            cls.poll_message_set("Select at least two mesh objects to join.")
            return False
        return True

    def run(self, context):
        p = context.scene.efit_props
        obj = context.active_object
        for other in context.selected_objects:
            if other.type == "MESH":
                _require_editable(other)
        if not obj.matrix_world.to_3x3().determinant():
            raise ValueError(f"Set a nonzero scale on '{obj.name}' before joining.")
        if bpy.ops.object.join() != {"FINISHED"}:
            raise ValueError("Join failed.")

        if p.mesh_join_merge:
            # Join has already consumed the donors. Keep an Undo step even
            # when Blender cannot complete the optional weld.
            try:
                with _edit_active(context, obj):
                    bm = bmesh.from_edit_mesh(obj.data)
                    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=p.mesh_join_threshold)
                    bmesh.update_edit_mesh(obj.data)
            except (RuntimeError, ValueError) as exc:
                self.report({"WARNING"}, f"Merge by Distance failed. Undo to restore the separate meshes. {exc}")
        return "Meshes joined."
