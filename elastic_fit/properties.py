import bpy
from bpy.props import (
    PointerProperty,
    FloatProperty,
    IntProperty,
    BoolProperty,
    EnumProperty,
    CollectionProperty,
    StringProperty,
)
from bpy.types import AddonPreferences, PropertyGroup

from .preview import _on_offset_update, _on_preview_prop_update, _on_smooth_mod_update
from .state import _mesh_poll, _armature_poll


def _on_exclusive_mode_toggle(self, context):
    self.fit_mode = "EXCLUSIVE" if self.use_exclusive_mode else "FULL"


def _on_show_merge_armatures(self, context):
    if not self.show_merge_armatures or context is None:
        return
    if self.merge_source_armature is not None or self.merge_target_armature is not None:
        return
    armatures = sorted(
        [o for o in context.scene.objects if o.type == "ARMATURE"],
        key=lambda o: o.name,
    )
    if len(armatures) >= 1:
        self.merge_source_armature = armatures[0]
    if len(armatures) >= 2:
        self.merge_target_armature = armatures[1]


def _preserve_group_search(self, context, edit_text):
    # Return results in reverse vertex-group order. The picker stores the name,
    # so changing the order does not change the selection.
    if self.clothing_obj and self.clothing_obj.type == "MESH":
        return [vg.name for vg in reversed(self.clothing_obj.vertex_groups) if edit_text.lower() in vg.name.lower()]
    return []


def _group_name_search(self, context, edit_text):
    if context is None:
        return []
    p = context.scene.efit_props
    if p.clothing_obj and p.clothing_obj.type == "MESH":
        return [vg.name for vg in reversed(p.clothing_obj.vertex_groups) if edit_text.lower() in vg.name.lower()]
    return []


def _resolve_vg_name(value):
    return value or ""


class EFitProximityGroup(PropertyGroup):
    """One vertex group / falloff settings pair for per-group proximity fine-tuning."""

    group_name: StringProperty(
        name="Vertex Group",
        description="Vertex group with its own proximity falloff settings",
        default="",
        search=_group_name_search,
        update=_on_preview_prop_update,
    )
    proximity_mode: EnumProperty(
        name="Mode",
        description="When to measure how far the clothing is from the body for this group",
        items=[
            ("PRE_FIT", "Pre-Fit", "Use the original clothing position before any fitting"),
            ("POST_SHRINKWRAP", "Post Shrinkwrap", "Measure after wrapping at the current Offset"),
        ],
        default="POST_SHRINKWRAP",
        update=_on_preview_prop_update,
    )
    proximity_start: FloatProperty(
        name="Start Distance",
        description="Parts of this group closer than this to the body are fully fitted",
        default=0.0,
        min=0.0,
        max=1.0,
        step=0.1,
        precision=4,
        subtype="DISTANCE",
        update=_on_preview_prop_update,
    )
    proximity_end: FloatProperty(
        name="End Distance",
        description="Parts of this group farther than this from the body are not fitted at all",
        default=0.05,
        min=0.001,
        max=1.0,
        step=0.1,
        precision=4,
        subtype="DISTANCE",
        update=_on_preview_prop_update,
    )
    proximity_curve: EnumProperty(
        name="Curve",
        description="How the fit strength fades out between Start and End for this group",
        items=[
            ("LINEAR", "Linear", "Straight even fade"),
            ("SMOOTH", "Smooth", "Gentle S-curve fade (recommended)"),
            ("SHARP", "Sharp", "Drops off quickly near the body"),
            ("ROOT", "Root", "Stays strong longer, fades late"),
        ],
        default="SMOOTH",
        update=_on_preview_prop_update,
    )


class EFitExclusiveGroup(PropertyGroup):
    """A single vertex group entry for Exclusive Vertex Group Fit mode."""

    group_name: StringProperty(
        name="Vertex Group",
        description="Vertex group to fit to the body",
        default="",
        search=_group_name_search,
    )
    influence: IntProperty(
        name="Influence",
        description="Controls the gap from the body for this group. 100 is normal, lower pulls closer, higher pushes farther out",
        default=100,
        min=0,
        max=1000,
        subtype="PERCENTAGE",
        update=_on_preview_prop_update,
    )


class EFitOffsetGroup(PropertyGroup):
    """One vertex group / influence pair for per-group offset fine-tuning."""

    group_name: StringProperty(
        name="Vertex Group",
        description="Vertex group to adjust the offset for",
        default="",
        search=_group_name_search,
        update=_on_preview_prop_update,
    )
    influence: IntProperty(
        name="Influence",
        description="Controls the gap from the body for this group. 100 is normal, lower pulls closer, higher pushes farther out",
        default=100,
        min=0,
        max=1000,
        subtype="PERCENTAGE",
        update=_on_preview_prop_update,
    )


class EFitDetailGroup(PropertyGroup):
    group_name: StringProperty(
        name="Keep Shape", description="Select one whole piece, including any loose parts that should move with it",
        search=_group_name_search,
    )
    detail_gap: FloatProperty(
        name="Detail Gap", description="Target distance from the body at detail vertices, even at zero Fit Amount",
        default=0.0005, min=0.0, precision=5, subtype="DISTANCE", update=_on_preview_prop_update,
    )


class EFitProperties(PropertyGroup):
    ui_tab: EnumProperty(
        name="Tab",
        description="Switch between fitting, tools, and updates",
        items=[
            ("FULL", "Fit", "Fit clothing to the body"),
            ("TOOLS", "Tools", "Armature and mesh utilities"),
            ("UPDATE", "Update", "Check for and install updates"),
        ],
        default="FULL",
    )

    show_fit_settings: BoolProperty(
        name="Adjust Fit",
        default=False,
    )
    show_shape_preservation: BoolProperty(
        name="Local Adjustments",
        description="Choose how particular areas move, keep their shape or follow the surrounding fabric",
        default=False,
    )
    show_preserve_group: BoolProperty(
        name="Preserve Original Shape",
        default=False,
    )
    show_proximity_falloff: BoolProperty(
        name="Proximity Falloff",
        default=False,
    )
    show_displacement_smoothing: BoolProperty(
        name="Displacement Smoothing",
        default=False,
    )
    show_offset_fine_tuning: BoolProperty(
        name="Adjust Spacing",
        default=False,
    )
    show_misc: BoolProperty(
        name="Reset & Cleanup",
        default=False,
    )
    show_armature_display: BoolProperty(
        name="Armature Display",
        default=False,
    )
    show_merge_armatures: BoolProperty(
        name="Merge Armatures",
        default=False,
        update=_on_show_merge_armatures,
    )
    show_mesh_split: BoolProperty(
        name="Mesh Split",
        default=False,
    )
    show_mesh_join: BoolProperty(
        name="Mesh Join",
        default=False,
    )

    show_mesh_cleanup: BoolProperty(name="Normals and Transforms")
    show_avatar_repair: BoolProperty(name="Fix or Translate Avatar")
    show_pose_tools: BoolProperty(name="Pose and Shape Keys")
    show_bone_tools: BoolProperty(name="Bones and Weights")
    show_face_tools: BoolProperty(name="Eye Tracking and Lip Sync")
    show_material_tools: BoolProperty(name="Materials and Textures")
    show_constraint_groups: BoolProperty(name="Constrained Adjustments")

    armature_display_type: EnumProperty(
        name="Display As",
        description="How the selected armature is drawn in the viewport",
        items=[
            ("WIRE", "Wire", ""),
            ("SOLID", "Solid", ""),
            ("BBONE", "B-Bone", ""),
            ("ENVELOPE", "Envelope", ""),
            ("STICK", "Stick", ""),
            ("OCTAHEDRAL", "Octahedral", ""),
        ],
        default="STICK",
    )
    armature_show_in_front: BoolProperty(
        name="In Front",
        description="Draw the armature in front of other objects",
        default=False,
    )

    merge_source_armature: PointerProperty(
        name="Base",
        type=bpy.types.Object,
        poll=_armature_poll,
        description="Base armature that stays after the merge",
    )
    merge_target_armature: PointerProperty(
        name="To Merge",
        type=bpy.types.Object,
        poll=_armature_poll,
        description="Armature to merge into the base",
    )
    merge_bones: BoolProperty(
        name="Merge Bones",
        description="Combine all bones into a single armature",
        default=True,
    )
    merge_align_first: BoolProperty(
        name="Align Before Merge",
        description="Move To Merge to align a shared root bone with Base. This does not change the scale",
        default=False,
    )

    mesh_split_mode: EnumProperty(
        name="Split By",
        description="How to separate the mesh into multiple objects",
        items=[
            ("LOOSE_PARTS", "Loose Parts", "One object per disconnected mesh island"),
            ("BY_MATERIAL", "By Material", "One object per material slot"),
            ("BY_VERTEX_GROUP", "By Vertex Group", "One object for the named group, one for the rest"),
        ],
        default="LOOSE_PARTS",
    )
    mesh_split_group: StringProperty(
        name="Vertex Group",
        description="Vertex group to split out (used when Split By is set to By Vertex Group)",
        default="",
    )
    mesh_join_merge: BoolProperty(
        name="Merge by Distance",
        description="After joining, merge nearby vertices that overlap within the threshold",
        default=False,
    )
    mesh_join_threshold: FloatProperty(
        name="Merge Distance",
        description="Vertices closer together than this are merged into one after joining",
        default=0.001,
        min=0.0,
        max=0.1,
        precision=4,
        subtype="DISTANCE",
    )

    body_obj: PointerProperty(
        name="Body",
        type=bpy.types.Object,
        poll=_mesh_poll,
        description="The avatar or body mesh to fit clothing onto",
    )
    clothing_obj: PointerProperty(
        name="Clothing",
        type=bpy.types.Object,
        poll=_mesh_poll,
        description="The clothing mesh to be fitted",
    )

    start_alignment: EnumProperty(
        name="Start Position",
        description="Adjust the whole garment before wrapping. Applies to this fit only",
        items=(
            ("OFF", "Off", "Use the current position"),
            ("AUTO", "Auto", "Center an upright garment using matching front and back surfaces along world Y"),
            ("MANUAL", "Manual", "Raise or lower the garment, shift it front to back or add room before fitting"),
            ("LANDMARKS", "Long Sleeves", "Place a long-sleeved top on a body with both arms spread. Check the cuffs in Preview"),
            ("BODYSUIT", "Bodysuit", "Match long sleeves and the fabric between the legs. Not for separate tops, skirts or trousers"),
        ),
        default="OFF",
    )
    sleeve_reach: FloatProperty(
        name="Sleeve Length", description="Shorten or extend both sleeves relative to the wrists",
        subtype="FACTOR", default=1.0, min=0.75, max=1.25,
    )
    sleeve_fullness: FloatProperty(
        name="Keep Sleeve Volume", description="Keep more of the sleeve shape before wrapping. Cuffs stay open",
        subtype="FACTOR", default=0.8, min=0.0, max=1.0, update=_on_preview_prop_update,
    )
    touchup_radius: FloatProperty(name="Radius (m)", default=0.05, min=0.0001, precision=4, step=0.5)
    touchup_strength: FloatProperty(name="Strength (m)", default=0.003, min=0.00001, precision=5, step=0.05)
    alignment_y: FloatProperty(
        name="Shift Y",
        description="Move the garment along world Y before fitting, without moving its origin",
        subtype="DISTANCE",
        precision=5,
        default=0.0,
    )
    alignment_z: FloatProperty(
        name="Raise / Lower",
        description="Move the whole garment up or down along world Z before fitting. Use a negative distance to lower it",
        subtype="DISTANCE",
        precision=5,
        default=0.0,
    )
    expand_xy: FloatProperty(
        name="Add Room",
        description="Expand the garment around its center before fitting. Height stays the same. The effect fades near unselected fabric",
        subtype="PERCENTAGE", min=0, max=20, default=0,
    )
    expand_direction: EnumProperty(
        name="Direction",
        description="Choose where to add room before wrapping an upright garment",
        items=(
            ("BOTH", "Width & Depth", "Expand across and front to back by the same percentage"),
            ("WIDTH", "Width Only", "Expand side to side along world X without adding depth"),
            ("DEPTH", "Depth Only", "Expand front to back along world Y without widening the garment"),
        ),
        default="BOTH",
    )
    expand_area: EnumProperty(
        name="Where",
        description="Limit Add Room to part of the clothing. Position changes and the fit still affect the whole garment",
        items=(
            ("ALL", "Whole Garment", "Include sleeves and trim"),
            ("SELECTION", "Edit Mode Selection", "Use the visible vertices you selected on the clothing in Edit Mode"),
            ("GROUP", "Vertex Group", "Use the vertices with positive weights in one clothing group"),
        ),
        default="ALL",
    )
    expand_group: StringProperty(
        name="Group", description="Choose the clothing group that needs more room", search=_group_name_search,
    )
    show_start_position: BoolProperty(
        name="Show Starting Position",
        description="Inspect the starting garment without wrapping or smoothing. Turn off to return to the fit",
        options={"SKIP_SAVE"},
        update=_on_preview_prop_update,
    )
    fit_solver: EnumProperty(
        name="Solver",
        items=[
            ("CLASSIC", "Classic", "Use the original elastic fit"),
            ("CONSTRAINED", "Constrained", "Check body clearance after smoothing. Use a closed body in the fitting pose"),
        ],
        default="CLASSIC",
    )
    local_wrap: BoolProperty(
        name="Local Wrap",
        description="Keep the current placement and lift fabric near gap violations instead of shrinking the whole garment",
        default=False,
    )
    opening_flex: FloatProperty(
        name="Max Opening Change",
        description="If translation stalls, allow independent rims to widen or narrow uniformly by up to this percentage. Zero keeps translation only",
        default=0, min=0, max=20, subtype="PERCENTAGE", update=_on_preview_prop_update,
    )
    minimum_clearance: FloatProperty(
        name="Minimum Gap", description="Minimum distance in Constrained. In Classic, Reduce Clipping aims for this gap but may stop short",
        default=0.001, min=0.000001, precision=5, subtype="DISTANCE", update=_on_preview_prop_update,
    )
    inspection_max_gap: FloatProperty(
        name="Maximum Gap", description="In Inspect Fit, mark fabric farther from the body than this distance. Allow room for loose fabric or set to zero to skip this check",
        default=0.0, min=0.0, precision=5, subtype="DISTANCE",
    )
    auto_correct_clipping: BoolProperty(
        name="Reduce Clipping Automatically",
        description="Lift fabric near the body after smoothing. Keep opening edges in place. A Reduce Clipping group takes priority",
        default=False,
    )
    correction_group: StringProperty(
        name="Reduce Clipping", description="Try to lift this area after a full Classic fit. Inspect the result before applying",
        search=_group_name_search,
    )
    clearance_group: StringProperty(
        name="Set Minimum Gap", description="Use a separate gap for this area. Triangles across the boundary use the larger gap",
        search=_group_name_search,
    )
    region_clearance: FloatProperty(
        name="Region Gap", default=0.003, min=0.000001, precision=5, subtype="DISTANCE", update=_on_preview_prop_update,
    )
    rigid_group: StringProperty(
        name="Move Together", description="Move this area as one piece without rotating or stretching it",
        search=_group_name_search,
    )
    seam_group: StringProperty(
        name="Keep Connected", description="Keep paired vertices together. Include both copies of each coincident vertex",
        search=_group_name_search,
    )
    repair_strain: FloatProperty(
        name="Max Edge Change", description="Reject repairs that change any triangle edge by more than this percentage of its length before repair",
        default=20, min=0, max=100, subtype="PERCENTAGE", update=_on_preview_prop_update,
    )

    fit_mode: EnumProperty(
        name="Fit Mode",
        description="Choose whether to fit the whole clothing or only specific parts",
        items=[
            ("FULL", "Full Mesh Fit", "Fit the entire clothing mesh to the body"),
            ("EXCLUSIVE", "Exclusive Vertex Group Fit", "Fit only the chosen vertex groups and leave everything else untouched"),
        ],
        default="FULL",
    )
    use_exclusive_mode: BoolProperty(
        name="Fit Selected Areas",
        description="Fit only the listed vertex groups instead of the full mesh. Parts outside those groups stay in place",
        default=False,
        update=_on_exclusive_mode_toggle,
    )
    exclusive_groups: CollectionProperty(
        name="Exclusive Groups",
        type=EFitExclusiveGroup,
        description="Vertex groups to fit when using Exclusive mode",
    )

    fit_amount: FloatProperty(
        name="Fit Amount",
        description="Scale the movement toward the body. At zero, smoothing, group offsets and gap corrections can still move the fabric. Cancel restores the starting shape",
        default=0.67,
        min=0.0,
        max=1.0,
        step=1,
        update=_on_preview_prop_update,
    )

    offset: FloatProperty(
        name="Distance from Body",
        description="Set the wrap distance before smoothing. For a minimum distance after smoothing, choose Constrained before Fit",
        default=0.005,
        min=0.0,
        max=0.5,
        step=0.01,
        precision=4,
        subtype="DISTANCE",
        update=_on_offset_update,
    )

    proxy_triangles: IntProperty(
        name="Proxy Resolution",
        description="Detail level of the temporary mesh used during fitting. Higher is more accurate but slower",
        default=300000,
        min=10000,
        max=2000000,
        step=50000,
    )

    preserve_uvs: BoolProperty(
        name="Preserve UVs",
        description="Keep UV maps unchanged after fitting. Leave this on unless you have a specific reason not to",
        default=True,
    )

    use_proxy_hull: BoolProperty(
        name="Hull Fit",
        description=(
            "Wrap a simplified shell around the body before fitting. "
            "Helps in areas like the crotch and inner thighs where clothing "
            "might otherwise get pulled between the legs. "
            "Turn off if it makes your specific garment look worse."
        ),
        default=False,
    )

    smooth_factor: FloatProperty(
        name="Smoothing",
        description="How much the clothing tries to keep its original shape after being fitted. Higher values preserve the silhouette more",
        default=0.75,
        min=0.0,
        max=2.0,
        step=1,
        update=_on_smooth_mod_update,
    )
    smooth_iterations: IntProperty(
        name="Smoothing Passes",
        description="How many times shape correction runs. More iterations keep the original silhouette better",
        default=10,
        min=0,
        max=100,
        update=_on_smooth_mod_update,
    )

    post_laplacian: BoolProperty(
        name="Laplacian Smooth",
        description="Run an extra smoothing pass after fitting to clean up small bumps and wrinkles",
        default=False,
        update=_on_smooth_mod_update,
    )
    laplacian_factor: FloatProperty(
        name="Laplacian Factor",
        description="Strength of the extra smoothing pass",
        default=0.25,
        min=0.0,
        max=10.0,
        update=_on_smooth_mod_update,
    )
    laplacian_iterations: IntProperty(
        name="Laplacian Iterations",
        description="Number of extra smoothing passes to run",
        default=1,
        min=1,
        max=50,
        update=_on_smooth_mod_update,
    )

    detail_groups: CollectionProperty(name="Keep Shape", type=EFitDetailGroup)
    ring_group: StringProperty(
        name="Keep Shape & Attachments",
        description="Each separate piece moves with the fabric touching it. Select whole pieces and leave the fabric out",
        search=_group_name_search,
    )

    preserve_group: StringProperty(
        name="Preserve Original Shape",
        description="Vertex group to keep unfitted. These areas will gently follow the movement of nearby fitted parts instead",
        default="",
        search=_preserve_group_search,
    )
    follow_strength: FloatProperty(
        name="Follow Strength",
        description="How closely preserved areas follow the movement of nearby fitted parts",
        default=1.0,
        min=0.0,
        max=1.0,
        update=_on_preview_prop_update,
    )

    cleanup: BoolProperty(
        name="Replace Previous",
        description="Remove previous smoothing modifiers that match Elastic Fit names and types when a new Preview starts",
        default=True,
    )

    show_advanced: BoolProperty(
        name="Advanced Settings",
        default=False,
    )

    disp_smooth_passes: IntProperty(
        name="Smooth Passes",
        description="Number of passes to smooth out pinching in tight areas like between the legs. More passes = smoother",
        default=15,
        min=0,
        max=50,
        update=_on_preview_prop_update,
    )
    disp_smooth_threshold: FloatProperty(
        name="Gradient Threshold",
        description="How sensitive crease detection is. Lower catches gentle pinches, higher only fixes obvious sharp creases",
        default=2.0,
        min=0.5,
        max=10.0,
        step=1,
        update=_on_preview_prop_update,
    )
    disp_smooth_min: FloatProperty(
        name="Min Smooth Blend",
        description="Smoothing in flat areas. Keep this low to preserve surface detail on the clothing",
        default=0.05,
        min=0.0,
        max=1.0,
        step=1,
        update=_on_preview_prop_update,
    )
    disp_smooth_max: FloatProperty(
        name="Max Smooth Blend",
        description="Smoothing at sharp creases. Higher values soften them more",
        default=0.80,
        min=0.0,
        max=1.0,
        step=1,
        update=_on_preview_prop_update,
    )
    follow_neighbors: IntProperty(
        name="Follow Neighbors",
        description="How wide an area preserved parts look at when following. Higher values give a smoother blend at the boundary",
        default=8,
        min=1,
        max=64,
        update=_on_preview_prop_update,
    )

    use_proximity_falloff: BoolProperty(
        name="Proximity Falloff",
        description="Reduce fit strength for parts farther from the body, keeping volume in loose areas like puffy sleeves or skirts",
        default=False,
        update=_on_preview_prop_update,
    )
    proximity_mode: EnumProperty(
        name="Mode",
        description="When to measure how far the clothing is from the body",
        items=[
            ("PRE_FIT", "Pre-Fit", "Use the original clothing position before any fitting"),
            ("POST_SHRINKWRAP", "Post Shrinkwrap", "Measure after wrapping at the current Offset"),
        ],
        default="POST_SHRINKWRAP",
        update=_on_preview_prop_update,
    )
    proximity_start: FloatProperty(
        name="Start Distance",
        description="Clothing closer than this to the body is fully fitted",
        default=0.0,
        min=0.0,
        max=1.0,
        step=0.1,
        precision=4,
        subtype="DISTANCE",
        update=_on_preview_prop_update,
    )
    proximity_end: FloatProperty(
        name="End Distance",
        description="Clothing farther than this from the body is not fitted at all",
        default=0.05,
        min=0.001,
        max=1.0,
        step=0.1,
        precision=4,
        subtype="DISTANCE",
        update=_on_preview_prop_update,
    )
    proximity_curve: EnumProperty(
        name="Curve",
        description="How the fit strength fades out between Start and End distances",
        items=[
            ("LINEAR", "Linear", "Straight even fade"),
            ("SMOOTH", "Smooth", "Gentle S-curve fade (recommended)"),
            ("SHARP", "Sharp", "Drops off quickly near the body"),
            ("ROOT", "Root", "Stays strong longer, fades late"),
        ],
        default="SMOOTH",
        update=_on_preview_prop_update,
    )

    use_proximity_group_tuning: BoolProperty(
        name="Tune Per Group",
        description="Set different proximity falloff settings for individual vertex groups",
        default=False,
        update=_on_preview_prop_update,
    )
    proximity_groups: CollectionProperty(
        name="Proximity Groups",
        type=EFitProximityGroup,
        description="Per-group proximity falloff overrides",
    )

    offset_groups: CollectionProperty(
        name="Offset Groups",
        type=EFitOffsetGroup,
        description="Per-group offset influence overrides",
    )

    update_save_file: BoolProperty(
        name="Save current file before restarting",
        default=True,
    )
    update_reopen_file: BoolProperty(
        name="Reopen file after update",
        default=True,
    )

    use_nightly_channel: BoolProperty(
        name="Nightly Dev Build (Possibly Unstable)",
        description=("Check for and install nightly development builds instead of stable releases. Nightly builds may contain bugs and instability."),
        default=False,
    )

    dev_update_url: StringProperty(
        name="Update Server URL",
        description="Base URL for update checks (dev mode only)",
        default="http://localhost:8198",
    )


def _on_developer_mode_update(self, context):
    try:
        from . import panels as _panels

        _panels._cached_developer_mode = bool(self.developer_mode)
    except Exception:
        pass


class EFitAddonPreferences(AddonPreferences):
    """Preferences registered under Edit > Preferences > Add-ons > Elastic Clothing Fit."""

    bl_idname = "elastic_fit"

    developer_mode: BoolProperty(
        name="Developer Mode",
        description=("Enables developer-facing options such as the Nightly Dev Build channel and the local update server URL field."),
        default=False,
        update=_on_developer_mode_update,
    )

    def draw(self, context):
        self.layout.prop(self, "developer_mode")
