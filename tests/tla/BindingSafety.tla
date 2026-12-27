--------------------------- MODULE BindingSafety ---------------------------
EXTENDS Integers, FiniteSets

\* Independent generated scenes for Split by Vertex Group and Merge Armatures.
\* All inputs are local/editable, in one scene, with no live Preview. Model
\* command boundaries and Split's temporary active index, not Blender's mesh
\* algorithms, armature evaluation, transforms, alignment, or write failures.
VARIABLES family, input, data, phase, command

\* Two adjacent quads with one shared edge, from suite_mesh_tools. Membership
\* is by vertex index, not a weight threshold. Try both orders of the two
\* whitespace-distinct Cuff rows, an all-whitespace row, and an unassigned row.
Faces == {"left", "right"}
Corners == [left |-> {1,2,3,4}, right |-> {2,3,5,6}]
Rows == 1..4
Cuff(s, f) == [name |-> s, verts |-> Corners[f]]
SplitRows == IF input.reverse
             THEN <<Cuff("Cuff", "right"), Cuff(" Cuff", "left"), Cuff("  ", "right"), [name |-> "Empty", verts |-> {}]>>
             ELSE <<Cuff(" Cuff", "left"), Cuff("Cuff", "right"), Cuff("  ", "right"), [name |-> "Empty", verts |-> {}]>>
SplitInputs == [reverse : BOOLEAN, request : {" Cuff", "Cuff", "  ", "cuff", "Cuff ", "Empty", ""}]
SplitStart == [active |-> 4, original |-> Faces, separated |-> {}]

Split ==
    LET found == {i \in Rows : SplitRows[i].name = input.request} IN
    /\ IF input.request = ""
       THEN /\ phase' = "poll-refused" /\ UNCHANGED data
       ELSE IF found = {} THEN /\ phase' = "cancelled" /\ UNCHANGED data
            ELSE LET i == CHOOSE j \in found : TRUE IN
                 IF SplitRows[i].verts = {}
                 THEN /\ phase' = "cancelled" /\ UNCHANGED data
                 ELSE /\ phase' = "selected" /\ data' = [data EXCEPT !.active = i]
    /\ UNCHANGED command

Separate ==
    /\ phase = "selected"
    /\ LET selected == {f \in Faces : Corners[f] \subseteq SplitRows[data.active].verts} IN
       data' = [active |-> SplitStart.active, original |-> data.original \ selected, separated |-> selected]
    /\ phase' = "finished" /\ UNCHANGED command

\* One panel with one sampled vertex, optionally a donor child, zero to two
\* repeated Armature references, and a Mirror reference on it or another owner.
\* The donor's ordinary scene/collection links are fixed and supported;
\* the model counts object links only. Armature modifiers on the panel share
\* one mode. One other mesh is already skinned to the base by vertex groups.
\* Only the candidate bone is variable; fixed bones cannot match these groups.
\* Group entries use quarters, with -1 denoting no membership on the vertex.
RigSeed == [child |-> TRUE, skins |-> 1, mirror |-> "none", mode |-> "groups",
            source |-> "spine", sourceDeform |-> TRUE, baseDeform |-> TRUE,
            main |-> "spine", weight |-> 3, layout |-> "plain", baseGroup |-> ""]
BindingInputs(n, g) ==
    {[RigSeed EXCEPT !.source = n, !.sourceDeform = d, !.baseDeform = b,
                    !.main = g, !.weight = w, !.mode = m, !.layout = l] :
        d,b \in BOOLEAN, w \in {-1,0,3}, m \in {"groups", "envelope", "both"},
        l \in (IF g = "spine" THEN {"plain", "mask", "duplicate"} ELSE {"plain", "mask"})}
RigInputs ==
    (UNION {UNION {BindingInputs(n, g) : g \in {n, "Spine"}} : n \in {"spine", "Sleeve"}})
    \cup {[RigSeed EXCEPT !.child = c, !.skins = s, !.mirror = r, !.mode = m] :
        c \in BOOLEAN, s \in 0..2, r \in {"none", "panel", "prop"}, m \in {"groups", "envelope"}}
    \cup {[RigSeed EXCEPT !.source = "Sleeve", !.main = "Sleeve", !.sourceDeform = d, !.baseGroup = g] :
        d \in BOOLEAN, g \in {"Sleeve", "sleeve"}}
    \* Both group-based skins can follow the new bone without a group rename.
    \cup {[RigSeed EXCEPT !.source = "Sleeve", !.main = "Sleeve", !.skins = 2]}

Ref(o, k) == [owner |-> o, kind |-> k]
SkinKinds == {"skin1", "skin2"}
Skins(links) == {r \in links : r.kind \in SkinKinds}
Bone(n, d) == [name |-> n, deform |-> d]
Group(i, n, w) == [id |-> i, name |-> n, weight |-> w]
RigStart ==
    [donorLive |-> TRUE, baseBones |-> {Bone("Spine", input.baseDeform)},
     donorLinks |-> (IF input.child THEN {Ref("panel", "parent")} ELSE {})
                    \cup (IF input.skins >= 1 THEN {Ref("panel", "skin1")} ELSE {})
                    \cup (IF input.skins = 2 THEN {Ref("panel", "skin2")} ELSE {})
                    \cup (IF input.mirror # "none" THEN {Ref(input.mirror, "mirror")} ELSE {}),
     baseLinks |-> {}, mode |-> input.mode,
     mask |-> IF input.layout = "mask" THEN input.main ELSE "Skin mask",
     groups |-> {Group(1, input.main, input.weight), Group(2, "Skin mask", 4), Group(4, " spine", 2)}
                \cup (IF input.layout = "duplicate" THEN {Group(3, "Spine", -1)} ELSE {})]

StartData == IF family = "split" THEN SplitStart ELSE RigStart
Init ==
    /\ \/ family = "split" /\ input \in SplitInputs
       \/ family = "rig" /\ input \in RigInputs
    /\ phase = "ready" /\ command = "" /\ data = StartData

\* The production matcher folds bone names only. Group lookups and mask
\* conflicts are exact; a spelling change does not replace the group slot.
Fold(n) == IF n = "Spine" THEN "spine" ELSE n
Matches == {b \in data.baseBones : Fold(b.name) = Fold(input.source)}
Rename(n) == IF n = input.source /\ Matches # {}
             THEN (CHOOSE b \in Matches : TRUE).name ELSE n
Added(merge) == IF merge /\ Matches = {} THEN {Bone(input.source, input.sourceDeform)} ELSE {}
Deforms(bones) == {b.name : b \in {b \in bones : b.deform}}
DonorDeforms == Deforms({Bone(input.source, input.sourceDeform)})

Supported(links) == Cardinality({r \in links : r.kind = "parent"}) + Cardinality(Skins(links))
SupportedUsers ==
    \A o \in {r.owner : r \in data.donorLinks} :
        LET links == {r \in data.donorLinks : r.owner = o} IN
        Supported(links) > 0 /\ Cardinality(links) <= Supported(links)

GroupsSafe(target) ==
    \A g \in data.groups :
        IF g.name \in DonorDeforms
        THEN g.weight <= 0 \/ Rename(g.name) \in target
        ELSE Rename(g.name) \notin target

RenamesSafe ==
    \A g \in {g \in data.groups : Rename(g.name) # g.name} :
        /\ Rename(g.name) \notin {h.name : h \in data.groups}
        /\ data.mask \notin {g.name, Rename(g.name)}
        /\ Cardinality(Skins(data.donorLinks)) <= 1

Transfer(merge) ==
    LET parent == Ref("panel", "parent") \in data.donorLinks
        moving == {r \in data.donorLinks : r.kind = "parent" \/ (r.kind \in SkinKinds /\ (merge \/ parent))}
        useGroups == Skins(moving) # {} /\ data.mode # "envelope"
        added == Added(merge)
        base == data.baseBones \cup added
        refused == (merge /\ ~SupportedUsers) \/ input.baseGroup \in Deforms(added)
                   \/ (useGroups /\ ~(GroupsSafe(Deforms(base)) /\ RenamesSafe))
    IN /\ command' = IF merge THEN "merge" ELSE "reparent"
       /\ IF refused THEN /\ phase' = "cancelled" /\ UNCHANGED data
          ELSE /\ phase' = "finished"
               /\ data' = [data EXCEPT !.baseBones = base, !.donorLive = ~merge,
                              !.donorLinks = @ \ moving, !.baseLinks = moving,
                              !.groups = IF useGroups THEN {[g EXCEPT !.name = Rename(@)] : g \in @} ELSE @]

\* Reset only the verification fixture between invocations, not a Blender
\* operation or Undo. There is no retry or interleaving inside a command.
Outcomes == {"poll-refused", "cancelled", "finished"}
Next ==
    /\ UNCHANGED <<family, input>>
    /\ \/ /\ phase = "ready"
          /\ IF family = "split" THEN Split ELSE \E merge \in BOOLEAN : Transfer(merge)
       \/ /\ family = "split" /\ Separate
       \/ /\ phase \in Outcomes /\ phase' = "ready" /\ command' = "" /\ data' = StartData

RefusalIsAtomic == phase \in {"poll-refused", "cancelled"} => data = StartData

\* Independent expected face and outcome, not the lookup or corner algorithm.
RequestFace == CASE input.request = " Cuff" -> {"left"}
                 [] input.request \in {"Cuff", "  "} -> {"right"}
                 [] OTHER -> {}
ExactSplit ==
    family = "split" =>
      /\ phase = "selected" => SplitRows[data.active].name = input.request /\ RequestFace # {}
      /\ phase \in Outcomes =>
          /\ phase = (IF input.request = "" THEN "poll-refused"
                      ELSE IF RequestFace = {} THEN "cancelled" ELSE "finished")
          /\ data.active = SplitStart.active /\ data.separated = RequestFace /\ data.original = Faces \ RequestFace

Merge == command = "merge"
MovesSkin == input.skins > 0 /\ (Merge \/ input.child)
BindsGroups == MovesSkin /\ input.mode # "envelope"
AddsSleeve == Merge /\ input.source = "Sleeve"
SourceBound(g) == input.sourceDeform /\ g.name = input.source
ResultName(g) == IF BindsGroups /\ g.name = "spine" THEN "Spine" ELSE g.name
BaseBound(n) == (n = "Spine" /\ input.baseDeform) \/ (n = "Sleeve" /\ AddsSleeve /\ input.sourceDeform)

\* Read the fixture as input/output expectations. In particular empty and
\* explicit zero entries can lose a destination; neither permits a new bind.
CorrectDisposition ==
    family = "rig" /\ phase \in Outcomes =>
        LET newBinding(g) == BaseBound(ResultName(g))
            unsafe == \E g \in RigStart.groups :
                \/ newBinding(g) /\ ~SourceBound(g)
                \/ g.weight > 0 /\ SourceBound(g) /\ ~newBinding(g)
                \/ g.name = "spine" /\ (input.layout # "plain" \/ input.skins = 2)
            blocked == (Merge /\ input.mirror # "none") \/ (input.baseGroup # "" /\ BaseBound(input.baseGroup))
                       \/ (BindsGroups /\ unsafe)
        IN phase = (IF blocked THEN "cancelled" ELSE "finished")

ReferenceInventory ==
    family = "rig" /\ phase = "finished" =>
        /\ data.donorLive = ~Merge
        /\ ~data.donorLive => data.donorLinks = {}
        /\ data.baseLinks \cap data.donorLinks = {}
        /\ data.baseLinks \cup data.donorLinks = RigStart.donorLinks
        /\ Cardinality(Skins(data.baseLinks)) = IF MovesSkin THEN input.skins ELSE 0
        /\ (Ref("panel", "parent") \in data.baseLinks) = input.child
        /\ \A r \in data.baseLinks : r.kind # "mirror"
        /\ IF AddsSleeve THEN data.baseBones \ RigStart.baseBones = {Bone("Sleeve", input.sourceDeform)}
                         ELSE data.baseBones = RigStart.baseBones
        /\ RigStart.baseBones \subseteq data.baseBones

ExactGroupIdentity ==
    family = "rig" /\ phase = "finished" =>
        data.groups = {Group(g.id, ResultName(g), g.weight) : g \in RigStart.groups}

\* Inspect the resulting group-to-bone connections and mask lookup, not the
\* transfer's prospective target set. Envelope geometry is outside scope.
DeformBindings ==
    family = "rig" /\ phase = "finished" /\ BindsGroups =>
        \A g \in RigStart.groups, h \in data.groups :
            g.id = h.id =>
              /\ (h.name \in Deforms(data.baseBones)) => SourceBound(g)
              /\ SourceBound(g) /\ g.weight > 0 => h.name \in Deforms(data.baseBones)

MaskPreservation ==
    family = "rig" /\ phase = "finished" =>
        /\ data.mask = RigStart.mask /\ data.mode = RigStart.mode
        /\ {g \in data.groups : g.name = data.mask} = {g \in RigStart.groups : g.name = RigStart.mask}
=============================================================================
