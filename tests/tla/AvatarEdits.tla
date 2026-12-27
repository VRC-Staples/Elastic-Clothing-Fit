---------------------------- MODULE AvatarEdits ----------------------------
EXTENDS Integers, Sequences

\* One synchronous edit per run. The dialog can be superseded by Preview.
\* Each fixture has one named conflict at a time. Interruption checkpoints
\* are at completed writes, not arbitrary Blender RNA calls; cleanup works.
\* No concurrent edits, Undo/Redo, Blender evaluation, floating point, shader
\* parsing, texture packing search, or guarantee about actual garment fit.
Normals == {"recalculate_normals", "flip_normals"}
Transform == "apply_transforms"
Basis == "shape_key_to_basis"
FitKey == "fit_to_shape_key"
Repair == "repair_materials"
Combine == "combine_materials"
Atlas == "create_atlas"
StartPose == "start_pose"
StopPose == "stop_pose"
PoseKey == "pose_to_shape_key"
Rest == "pose_to_rest"
Materials == {Repair, Combine, Atlas}
Pose == {StartPose, StopPose, PoseKey, Rest}
Ops == Normals \cup {Transform, Basis, FitKey} \cup Materials \cup Pose
Conflicts(op) ==
    {"ok", "wrongMode", "noTarget", "shared", "foreign"} \cup
    CASE op \in Normals -> {"saved", "noFaces"}
      [] op = Transform -> {"saved", "externalDriver", "shortBone", "modifier", "posed"}
      [] op = Basis -> {"saved", "locked", "absolute", "cycle", "collision", "eye"}
      [] op = FitKey -> {"recovery", "noSaved", "existingKeys", "badName", "rowOrder"}
      [] op = Repair -> {"saved", "custom", "animatedMaterial"}
      [] op = Combine -> {"saved", "objectSlots", "slotModifier", "noMatch"}
      [] op = Atlas -> {"saved", "objectSlots", "slotModifier", "badChoice", "tooLarge"}
      [] op \in {StartPose, StopPose} -> {"saved", "eye", "hidden"}
      [] op = PoseKey -> {"saved", "hidden", "eye", "bendy", "noBinding", "boneParent",
                         "poseDriver", "constraint", "collision", "absolute", "multiSkin"}
      [] op = Rest -> {"saved", "hidden", "eye", "bendy", "noBinding", "boneParent",
                      "poseDriver", "constraint", "shortBone", "animated", "multiSkin", "locked"}
Options(op) ==
    CASE op = Transform -> {"rig", "all"}
      [] op = Basis -> [masked : BOOLEAN, value : 0..2]
      [] op = Repair -> [alpha : {"keep", "texture", "opaque"}, orient : BOOLEAN, smooth : BOOLEAN, linked : BOOLEAN]
      [] op = Atlas -> BOOLEAN
      [] op \in {StartPose, StopPose} -> BOOLEAN
      [] op \in {PoseKey, Rest} -> {"object", "pose"}
      [] OTHER -> {"default"}

VARIABLES q, preview, phase, w
Op == q.op
Issue == q.issue
Opt == q.opt
InitialMode ==
    CASE Issue = "wrongMode" -> "edit"
      [] Op = StopPose -> "pose"
      [] Op \in {PoseKey, Rest} -> Opt
      [] OTHER -> "object"

\* avatar_mesh: two triangles with separate corner UVs and signed custom
\* normals. Winding reverses around the first corner, not the vertex IDs.
Rows == 1..2
Faces == [i \in Rows |-> [corners |-> <<[id |-> 1, uv |-> 3*i, n |-> -1],
                                        [id |-> 2, uv |-> 3*i+1, n |-> -1],
                                        [id |-> 3, uv |-> 3*i+2, n |-> -1]>>,
                          facing |-> IF i = 1 THEN -1 ELSE 1]]
Turn(face) ==
    [face EXCEPT !.corners = <<@[1], @[3], @[2]>>, !.facing = -@]
Reverse(face) ==
    LET turned == Turn(face)
    IN [turned EXCEPT !.corners = [i \in 1..3 |-> [turned.corners[i] EXCEPT !.n = -@]]]
EditFaces(d) ==
    [d EXCEPT !.faces = [i \in Rows |-> IF Op = "flip_normals" \/ d.faces[i].facing = -1
                                       THEN Reverse(d.faces[i]) ELSE d.faces[i]]]

\* Transform: two bound model IDs and one independent model; the helper
\* is a non-model child. Frames are translation plus signed unit scale.
\* Each model has two coordinates (mesh Basis/key or rest-bone endpoints).
Models == {"rig", "skin", "standalone"}
Identity == <<0, 1>>
Frame == [rig |-> <<4, 1>>, skin |-> <<7, -1>>, standalone |-> <<5, 1>>]
Points == [rig |-> <<1, 3>>, skin |-> <<2, 4>>, standalone |-> <<1, 2>>]
Ground(x, f) == f[1] + f[2] * x
Targets == IF Opt = "all" THEN Models ELSE {"rig", "skin"}
BakePoints(d,m) == [i \in Rows |-> Ground(d.points[m][i], d.frame[m])]
BakeFace(face,s) ==
    LET oriented == IF s < 0 THEN Turn(face) ELSE face
    IN [oriented EXCEPT !.corners = [i \in 1..3 |-> [oriented.corners[i] EXCEPT !.n = s * @]]]
Bake(d) ==
    [d EXCEPT !.points = [m \in Models |-> IF m \in Targets \ {"rig"} THEN BakePoints(d,m) ELSE d.points[m]],
              !.skinFace = BakeFace(@,d.frame.skin[2])]
ClearFrames(d) ==
    [d EXCEPT !.points.rig = BakePoints(d,"rig"),
              !.frame = [m \in Models |-> IF m \in Targets THEN Identity ELSE d.frame[m]],
              !.helper = Ground(@, d.frame.rig)]

\* Basis: the active key references a non-Basis parent; its child follows
\* the reversed parent. Coordinates are integer ticks, mask/value half units.
Keys == {"basis", "parent", "active", "child"}
Refs == [basis |-> "basis", parent |-> "basis", active |-> "parent", child |-> "active"]
Raw == [basis |-> <<0, 4>>, parent |-> <<4, 8>>, active |-> <<12, 12>>, child |-> <<16, 20>>]
Mask(i) == IF ~Opt.masked THEN 2 ELSE IF i = 1 THEN 1 ELSE 0
Strength == IF Opt.value = 0 THEN 2 ELSE Opt.value
Delta(d,k,i) == d.keys[k][i] - d.keys[d.refs[k]][i]
MoveBasis(d) ==
    [d EXCEPT !.keys = [k \in Keys |-> [i \in Rows |-> LET diff == Delta(d,"active",i)
              shift == (diff * Strength * Mask(i)) \div 4
              IN d.keys[k][i] + shift - (IF k \in {"active", "child"}
                                         THEN (diff * (2 + Strength)) \div 2 ELSE 0)]],
              !.mesh = [i \in Rows |-> d.mesh[i] + (Delta(d,"active",i)*Strength*Mask(i)) \div 4]]
ShownKey(d,i,v) == d.keys.basis[i] + Delta(d,"parent",i) + Delta(d,"child",i) +
                 (v * Mask(i) * Delta(d,"active",i)) \div 4

\* Material assignments include a second selected mesh for repair/combine
\* and a third untouched user. For Atlas, only the active mesh is edited.
\* Two one-dimensional tiles with two distinguishable texels apiece. UVs
\* are integer texel centers; padding, filtering and color space are omitted.
FaceRows == 1..4
Surface(d,i) == d.slots[d.face[i]]
Texels == [A |-> <<11, 12>>, B |-> <<21, 22>>]
Tile(a) == IF a = "A" THEN 0 ELSE 4
Atlased(a) == a \in {"A", "B"}
AtlasID(a) == IF a = "A" \/ Opt THEN "atlasA" ELSE "atlasB"
BuildAtlas(d) ==
    [d EXCEPT !.image = [i \in 1..6 |-> CASE i \in 1..2 -> Texels.A[i]
                                [] i \in 5..6 -> Texels.B[i-4] [] OTHER -> 0],
              !.copies = {AtlasID(a) : a \in {"A", "B"}}]
MapAtlas(d) ==
    LET idx == IF Opt THEN <<1,1,2,1>> ELSE <<1,2,3,1>>
    IN [d EXCEPT !.slots = IF Opt THEN <<"atlasA", "C">> ELSE <<"atlasA", "atlasB", "C">>,
          !.face = [i \in FaceRows |-> idx[d.face[i]]], !.active = idx[d.active],
          !.uv0 = [i \in FaceRows |-> LET a == Surface(d,i) IN
                               IF Atlased(a) THEN Tile(a) + d.uv1[i] ELSE d.uv0[i]]]

\* avatar_pose: one translated bone, fully weighted row 1 and unweighted
\* row 2. Coat has a live expression; trim starts bare. A bend contributes
\* an extra tick for the pose-key fixture. No general deformation solver.
Parts == {"coat", "trim"}
Plain == [coat |-> <<1, 2>>, trim |-> <<4, 6>>]
Reshape(row,d) == [i \in Rows |-> row[i] + (IF i = 1 THEN d.delta + d.bend ELSE 0)]
Mix(d,m,i,value) == d.base[m][i] + (IF m = "coat" THEN value * (d.expr[i] - d.base[m][i]) ELSE 0)
MixRow(d,m) == [i \in Rows |-> Mix(d,m,i,1)]
WritePoseKey(d,m) ==
    LET p == Reshape(MixRow(d,m),d)
    IN [d EXCEPT !.key[m] = [i \in Rows |-> d.base[m][i] + p[i] - Mix(d,m,i,1)],
                !.keyValue[m] = 0, !.keyParent[m] = "basis", !.activeKey[m] = "pose",
                !.hasBasis = @ \cup {m}]
WriteRest(d) ==
    LET bases == [m \in Parts |-> Reshape(d.base[m],d)]
    IN [d EXCEPT !.raw = bases, !.base = bases, !.expr = Reshape(d.expr,d)]
ResetPose(d) == [d EXCEPT !.delta = 0, !.bend = 0]
GoPose(d) == [d EXCEPT !.mode = "pose", !.active = "rig", !.selected = {"rig"}, !.position = "pose"]

Initial ==
    CASE Op \in Normals -> [faces |-> Faces, raw |-> <<2, 4>>, key |-> <<3, 7>>, outside |-> Faces]
      [] Op = Transform -> [frame |-> Frame, points |-> Points, helper |-> 3, skinFace |-> Faces[2],
                            binding |-> "rig", rigID |-> "original", meshID |-> "skinData", keyID |-> "keys"]
      [] Op = Basis -> [keys |-> Raw, refs |-> Refs, mesh |-> Raw.basis, name |-> "Lift",
                        range |-> <<-1, 2>>, value |-> Opt.value, mute |-> TRUE, solo |-> TRUE, active |-> "child"]
      [] Op = FitKey -> [mesh |-> <<5, 9>>, saved |-> IF Issue = "noSaved" THEN <<>> ELSE <<2, 4>>,
                         basis |-> <<>>, fit |-> <<>>, parent |-> "none", value |-> 0, active |-> 0, solo |-> TRUE]
      [] Op = Repair -> [slots |-> <<"A", "A">>, outside |-> "A", saved |-> Issue = "saved",
                         original |-> <<"none", IF Opt.linked THEN "link" ELSE "none">>,
                         copy |-> <<>>, facing |-> <<-1, 1>>, smooth |-> <<FALSE, TRUE>>]
      [] Op = Combine -> [slots |-> <<"A", "twin", "B">>, second |-> "twin", outside |-> "twin",
                          face |-> <<2, 3, 1, 2>>, active |-> 3, saved |-> Issue = "saved"]
      [] Op = Atlas -> [slots |-> <<"A", "B", "C", "A">>, face |-> <<1,2,3,4>>, active |-> 3,
                        uv0 |-> <<2,1,7,1>>, uv1 |-> <<1,2,8,2>>, original |-> Texels, saved |-> Issue = "saved",
                        image |-> <<>>, copies |-> {}, outside |-> "A", mesh |-> "sameMesh"]
      [] OTHER -> [mode |-> InitialMode, active |-> IF InitialMode = "pose" THEN "rig" ELSE "coat",
                   selected |-> IF InitialMode = "pose" THEN {"rig"} ELSE Parts,
                   position |-> IF Op = StartPose THEN "rest" ELSE "pose", delta |-> 2,
                   bend |-> IF Op \in {StartPose, StopPose} \/ Issue = "bendy" THEN 1 ELSE 0,
                   rest |-> <<4, 9>>, raw |-> Plain, base |-> Plain, expr |-> <<4, 6>>,
                   key |-> [m \in Parts |-> <<>>], activeKey |-> [coat |-> "expression", trim |-> "none"],
                   keyValue |-> [m \in Parts |-> -1], keyParent |-> [m \in Parts |-> "none"],
                   hasBasis |-> {"coat"}, skin |-> [m \in Parts |-> "rig"]]
Init ==
    /\ q \in UNION {[op : {op}, issue : Conflicts(op), opt : Options(op)] : op \in Ops}
    /\ phase = "dialog" /\ preview = FALSE /\ w = Initial

\* Recheck the context at execute. Mesh edits and pose bakes use their own
\* eligibility rules: a Saved fit permits slot edits, but not reorientation.
Poll ==
    /\ ~preview /\ Issue # "noTarget"
    /\ CASE Op = StopPose -> InitialMode = "pose"
          [] Op \in {PoseKey, Rest} -> InitialMode \in {"object", "pose"}
          [] OTHER -> InitialMode = "object"
    /\ Op = FitKey => Issue \notin {"recovery", "noSaved"}
Preflight ==
    /\ Issue \notin {"shared", "foreign"}
    /\ CASE Op \in Normals -> Issue \notin {"saved", "noFaces"}
          [] Op = Transform -> Issue \notin {"saved", "externalDriver", "shortBone", "modifier", "posed"}
          [] Op = Basis -> Issue \notin {"saved", "locked", "absolute", "cycle", "collision", "eye"}
          [] Op = FitKey -> Issue \notin {"existingKeys", "badName", "rowOrder"}
          [] Op = Repair -> ~(Opt.orient /\ Issue \in {"saved", "custom"}) /\ Issue # "animatedMaterial"
          [] Op = Combine -> Issue \notin {"objectSlots", "slotModifier", "noMatch"}
          [] Op = Atlas -> Issue \notin {"objectSlots", "slotModifier", "badChoice", "tooLarge"}
          [] Op \in {StartPose, StopPose} -> Issue # "hidden" /\ (Op = StopPose /\ Opt => Issue # "eye")
          [] Op = PoseKey -> Issue \notin {"hidden", "saved", "noBinding", "boneParent", "poseDriver",
                                          "constraint", "collision", "absolute", "multiSkin"}
          [] Op = Rest -> Issue \notin {"hidden", "saved", "eye", "bendy", "boneParent", "poseDriver",
                                       "constraint", "shortBone", "animated", "multiSkin", "locked"}
Step(p,result) == phase' = p /\ w' = result
FirstWrite ==
    CASE Op \in Normals -> EditFaces(w)
      [] Op = Transform -> Bake(w)
      [] Op = Basis -> MoveBasis(w)
      [] Op = FitKey -> [w EXCEPT !.basis = w.mesh]
      [] Op = Repair -> [w EXCEPT !.copy = <<"texture", CASE Opt.alpha = "opaque" -> "one"
                        [] Opt.alpha = "texture" /\ w.original[2] = "none" -> "textureAlpha"
                        [] OTHER -> w.original[2]>>]
      [] Op = Combine -> [w EXCEPT !.slots = <<"A", "B">>, !.face = <<1,2,1,1>>, !.active = 2]
      [] Op = Atlas -> BuildAtlas(w)
      [] Op = StartPose -> GoPose(w)
      [] Op = StopPose -> IF Opt THEN ResetPose(w) ELSE w
      [] Op = PoseKey -> WritePoseKey(w,"coat")
      [] Op = Rest -> GoPose(w)
SecondWrite ==
    CASE Op = Transform -> ClearFrames(w)
      [] Op = Basis -> [w EXCEPT !.name = "Lift - Reverted", !.range = <<0,1>>, !.value = 0,
                                 !.mute = FALSE, !.solo = FALSE, !.active = "active"]
      [] Op = FitKey -> [w EXCEPT !.basis = w.saved, !.fit = w.mesh, !.mesh = w.saved,
                                  !.parent = "basis", !.value = 1, !.active = 1, !.solo = FALSE]
      [] Op = Repair -> [w EXCEPT !.slots = <<"copy", "copy">>,
           !.facing = IF Opt.orient THEN <<1,1>> ELSE @, !.smooth = IF Opt.smooth THEN <<TRUE,TRUE>> ELSE @]
      [] Op = Combine -> [w EXCEPT !.second = "A"]
      [] Op = Atlas -> MapAtlas(w)
      [] Op = StartPose -> IF Opt THEN ResetPose(w) ELSE w
      [] Op = StopPose -> [w EXCEPT !.mode = "object"]
      [] Op = PoseKey -> WritePoseKey(w,"trim")
      [] Op = Rest -> IF Issue = "noBinding" THEN w ELSE WriteRest(w)

\* Explicit rollback surfaces. Transform can replace the transformed
\* armature data ID with its backup; coordinate and reference checks are
\* separate from identity checks. A failed Saved fit discard reconstructs
\* the saved coordinates, not the original Blender attribute identities.
Recover ==
    CASE Op \in Normals -> [w EXCEPT !.faces = Initial.faces]
      [] Op = Transform -> [w EXCEPT !.frame = Frame, !.points = Points, !.skinFace = Initial.skinFace,
                       !.helper = Initial.helper, !.rigID = IF phase = "written" THEN "backup" ELSE @]
      [] Op = Basis -> [w EXCEPT !.keys = Raw, !.mesh = Raw.basis, !.name = Initial.name,
                !.range = Initial.range, !.value = Initial.value, !.mute = Initial.mute,
                !.solo = Initial.solo, !.active = Initial.active]
      [] Op = FitKey -> [w EXCEPT !.basis = <<>>, !.fit = <<>>, !.mesh = Initial.mesh,
                !.parent = "none", !.value = 0, !.active = 0, !.solo = TRUE,
                !.saved = IF phase = "discardFailed" THEN Initial.saved ELSE @]
      [] Op = Repair -> [w EXCEPT !.slots = Initial.slots, !.copy = <<>>,
                                  !.facing = Initial.facing, !.smooth = Initial.smooth]
      [] Op = Combine -> [w EXCEPT !.slots = Initial.slots, !.face = Initial.face,
                                   !.active = Initial.active, !.second = Initial.second]
      [] Op = Atlas -> [w EXCEPT !.slots = Initial.slots, !.face = Initial.face, !.active = Initial.active,
                                  !.uv0 = Initial.uv0, !.image = <<>>, !.copies = {}]
      [] Op \in {StartPose, StopPose} -> [w EXCEPT !.mode = Initial.mode, !.active = Initial.active,
                       !.selected = Initial.selected, !.position = Initial.position,
                       !.delta = Initial.delta, !.bend = Initial.bend]
      [] Op = PoseKey -> [w EXCEPT !.key = Initial.key, !.activeKey = Initial.activeKey,
                       !.hasBasis = Initial.hasBasis, !.keyValue = Initial.keyValue, !.keyParent = Initial.keyParent]
      [] Op = Rest -> [w EXCEPT !.mode = Initial.mode, !.active = Initial.active, !.selected = Initial.selected,
                                 !.base = Plain, !.raw = Plain, !.expr = Initial.expr]

Commit ==
    CASE Op = FitKey -> Step("done", [w EXCEPT !.saved = <<>>])
      [] Op = Rest -> Step("restCommitted", [ResetPose(w) EXCEPT !.rest = [i \in Rows |-> w.rest[i] + w.delta]])
      [] OTHER -> Step("done",w)
Terminal == {"done", "refused", "failed", "failedAfterBake"}
Next ==
    /\ UNCHANGED q
    /\ \/ /\ phase = "dialog" /\ ~preview /\ preview' = TRUE /\ UNCHANGED <<phase,w>>
       \/ /\ UNCHANGED preview
          /\ CASE phase = "dialog" -> IF Poll /\ Preflight THEN Step("ready", w) ELSE Step("refused", w)
                [] phase = "ready" -> Step("staged", FirstWrite)
                [] phase = "staged" ->
                     \/ Step("failed", Recover)
                     \/ /\ ~(Op = StartPose /\ Opt /\ Issue = "eye")
                        /\ IF Op \in Normals THEN Step("done",w) ELSE Step("written",SecondWrite)
                [] phase = "written" ->
                     \/ Commit
                     \/ Step(IF Op = Transform THEN "failedAfterBake" ELSE "failed", Recover)
                     \/ /\ Op = FitKey /\ Step("discardFailed", [w EXCEPT !.saved = <<>>])
                \* A refused or throwing mode switch leaves Pose Mode active.
                \* The rest bake has committed; neither outcome can roll it back.
                [] phase = "restCommitted" -> Step("done", [w EXCEPT !.mode = "object"]) \/ Step("done", w)
                [] phase = "discardFailed" -> Step("failed", Recover)
                [] phase \in Terminal -> UNCHANGED <<phase,w>>

\* Independently list accepted exceptional fixtures. Successor checks keep
\* a missing success or interrupt edge from silently satisfying outcomes.
Admitted ==
    /\ ~preview
    /\ \/ Issue = "ok"
       \/ Issue = "saved" /\ (Op \in {Combine,Atlas,StartPose,StopPose} \/ (Op = Repair /\ ~Opt.orient))
       \/ Issue = "custom" /\ Op = Repair /\ ~Opt.orient
       \/ Op = PoseKey /\ Issue \in {"eye", "bendy"}
       \/ Op = Rest /\ Issue = "noBinding"
       \/ Op = StartPose /\ Issue = "eye"
       \/ Op = StopPose /\ Issue = "eye" /\ ~Opt
AdmissionAndPaths ==
    /\ phase = "dialog" => ENABLED (Next /\ phase' = IF Admitted THEN "ready" ELSE "refused")
    /\ phase = "refused" => ~Admitted
    /\ phase \notin {"dialog", "refused"} => Admitted
    /\ phase = "ready" => ENABLED (Next /\ phase' = "staged")
    /\ phase = "staged" =>
         /\ ENABLED (Next /\ phase' = "failed")
         /\ (ENABLED (Next /\ phase' \in {"done", "written"})) <=> ~(Op = StartPose /\ Opt /\ Issue = "eye")
    /\ phase = "written" =>
         /\ ENABLED (Next /\ phase' = IF Op = Rest THEN "restCommitted" ELSE "done")
         /\ ENABLED (Next /\ phase' \in {"failed", "failedAfterBake"})
         /\ Op = FitKey => ENABLED (Next /\ phase' = "discardFailed")
    /\ phase = "restCommitted" =>
         /\ Op = Rest /\ w.mode = "pose"
         /\ ~ENABLED (Next /\ phase' # "done")
         /\ \A mode \in {"object","pose"} : ENABLED (Next /\ phase' = "done" /\ w' = [w EXCEPT !.mode = mode])

RollbackComplete ==
    /\ phase \in {"dialog", "ready", "refused", "failed"} => w = Initial
    /\ phase = "failedAfterBake" => Op = Transform /\ w = [Initial EXCEPT !.rigID = "backup"]

NormalCorners ==
    Op \in Normals /\ phase = "done" =>
      /\ w.raw = Initial.raw /\ w.key = Initial.key /\ w.outside = Faces
      /\ \A i \in Rows :
         LET old == Faces[i]
             new == w.faces[i]
             sign == IF Op = "flip_normals" \/ i = 1 THEN -1 ELSE 1
         IN /\ new.facing = sign * old.facing
            /\ new.corners[1].id = 1 /\ new.corners[2].id = IF sign = 1 THEN 2 ELSE 3
            /\ {c.id : c \in {new.corners[j] : j \in 1..3}} = 1..3
            /\ \A j \in 1..3 : LET c == new.corners[j] IN
                    c.uv = old.corners[c.id].uv /\ c.n = sign * old.corners[c.id].n

WorldFrames ==
    Op = Transform /\ phase = "done" =>
      /\ w.rigID = "original" /\ w.meshID = "skinData" /\ w.keyID = "keys" /\ w.binding = "rig"
      /\ w.frame.rig = Identity /\ w.frame.skin = Identity
      /\ w.frame.standalone = IF Opt = "rig" THEN Frame.standalone ELSE Identity
      /\ Ground(w.helper,w.frame.rig) = 7
      /\ [m \in Models |-> [i \in Rows |-> Ground(w.points[m][i],w.frame[m])]] =
           [rig |-> <<5,7>>, skin |-> <<5,3>>, standalone |-> <<6,7>>]
      /\ w.skinFace.facing = -1 /\ w.skinFace.corners[2].id = 3
      /\ \A j \in 1..3 : LET c == w.skinFace.corners[j] IN c.n = 1 /\ c.uv = Faces[2].corners[c.id].uv

ReversibleBasis ==
    Op = Basis /\ phase = "done" =>
      /\ w.refs = Refs /\ w.mesh = w.keys.basis /\ w.name = "Lift - Reverted"
      /\ w.range = <<0,1>> /\ w.value = 0 /\ ~w.mute /\ ~w.solo /\ w.active = "active"
      /\ \A i \in Rows :
          /\ Delta(w,"parent",i) = Delta(Initial,"parent",i)
          /\ Delta(w,"child",i) = Delta(Initial,"child",i)
          /\ ShownKey(w,i,0) = ShownKey(Initial,i,Strength)
          /\ ShownKey(w,i,2) = ShownKey(Initial,i,0)
          /\ Delta(w,"active",i) = -(Strength * Delta(Initial,"active",i)) \div 2

SavedFitSlider ==
    Op = FitKey =>
      /\ phase = "written" => w.saved = Initial.saved
      /\ phase = "discardFailed" => w.saved = <<>>
      /\ phase = "done" =>
           /\ w.saved = <<>> /\ w.mesh = Initial.saved /\ w.basis = Initial.saved
           /\ w.fit = Initial.mesh /\ w.parent = "basis" /\ w.value = 1 /\ w.active = 1 /\ ~w.solo

MaterialOwnership ==
    /\ Op \in Materials => w.saved = Initial.saved
    /\ Op = Repair /\ phase = "done" =>
         /\ w.outside = "A" /\ w.original = Initial.original /\ w.slots = <<"copy","copy">>
         /\ w.copy[1] = "texture"
         /\ w.copy[2] = IF Opt.alpha = "opaque" THEN "one" ELSE IF Opt.linked THEN "link"
                        ELSE IF Opt.alpha = "texture" THEN "textureAlpha" ELSE "none"
         /\ w.facing = IF Opt.orient THEN <<1,1>> ELSE Initial.facing
         /\ w.smooth = IF Opt.smooth THEN <<TRUE,TRUE>> ELSE Initial.smooth
    /\ Op = Combine /\ phase = "done" =>
         /\ w.slots = <<"A","B">> /\ w.outside = "twin" /\ w.second = "A"
         /\ w.slots[w.active] = "B"
         /\ [i \in FaceRows |-> Surface(w,i)] = <<"A","B","A","A">>

AtlasReadback ==
    Op = Atlas /\ phase = "done" =>
      /\ w.outside = "A" /\ w.original = Texels /\ w.uv1 = Initial.uv1 /\ w.mesh = "sameMesh"
      /\ w.slots[w.active] = "C"
      /\ Surface(w,1) = Surface(w,4) /\ (Surface(w,1) = Surface(w,2)) = Opt
      /\ {Surface(w,i) : i \in {1,2,4}} = w.copies
      /\ Surface(w,3) = "C" /\ w.uv0[3] = 7
      /\ [i \in {1,2,4} |-> w.image[w.uv0[i]]] = [i \in {1,2,4} |-> CASE i = 1 -> 11 [] i = 2 -> 22 [] OTHER -> 12]

PoseModeContract ==
    Op \in {StartPose, StopPose} /\ phase = "done" =>
      /\ <<w.delta,w.bend>> = IF Opt THEN <<0,0>> ELSE <<2,1>>
      /\ w.position = "pose" /\ w.active = "rig" /\ w.selected = {"rig"}
      /\ w.mode = IF Op = StartPose THEN "pose" ELSE "object"
      /\ w.raw = Plain /\ w.expr = Initial.expr /\ w.key = Initial.key /\ w.rest = Initial.rest

PoseBakeContract ==
    /\ Op = PoseKey /\ phase = "done" =>
         /\ w.raw = Plain /\ w.base = Plain /\ w.expr = Initial.expr /\ w.rest = Initial.rest
         /\ <<w.mode,w.active,w.selected,w.delta,w.bend>> =
              <<Initial.mode,Initial.active,Initial.selected,Initial.delta,Initial.bend>>
         /\ w.hasBasis = Parts /\ w.skin = Initial.skin
         /\ \A m \in Parts :
              /\ w.keyParent[m] = "basis" /\ w.keyValue[m] = 0
              /\ \A i \in Rows : Mix(w,m,i,1) + w.key[m][i] - w.base[m][i] =
                Mix(Initial,m,i,1) + (IF i = 1 THEN IF Issue = "bendy" THEN 3 ELSE 2 ELSE 0)
    /\ Op = Rest /\ phase \in {"restCommitted", "done"} =>
         /\ w.mode \in {"object","pose"} /\ w.delta = 0 /\ w.bend = 0
         /\ w.active = "rig" /\ w.skin = Initial.skin /\ w.hasBasis = {"coat"} /\ w.key = Initial.key
         /\ w.rest = <<6,11>>
         /\ IF Issue = "noBinding" THEN w.base = Plain /\ w.raw = Plain /\ w.expr = Initial.expr
            ELSE /\ w.raw = w.base
                 /\ \A m \in Parts, i \in Rows, v \in 0..2 : Mix(w,m,i,v) =
                      Mix(Initial,m,i,v) + (IF i = 1 THEN 2 ELSE 0)
=============================================================================
