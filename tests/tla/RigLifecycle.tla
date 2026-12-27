-------------------------- MODULE RigLifecycle --------------------------
EXTENDS Integers

\* Three separate generated-scene families, not a product of arbitrary edits.
\* Assume local eligible objects, no Preview or Saved fit, stable context and
\* successful cleanup. Model command boundaries and selected interrupt points,
\* not Blender evaluation, selection, precision or failures inside Edit Mode.
VARIABLES family, data, before, phase, cut

Begin(label, result) ==
    /\ phase' = label /\ before' = data /\ data' = result
    /\ cut' = {}

\* avatar_bones: Head 0, a strand 1..4 and a weighted sibling 5. Optional
\* non-deforming root 6. Two meshes and an accessory, one vertex per mesh.
\* Weights in quarters; a zero entry on the strand represents an empty group.
Strand == 1..4
Bones == 0..6
Meshes == {"hair", "tips", "pin"}
Rig(block) ==
    [live |-> 0..5, parent |-> <<0,1,2,3,0,0>>,
     w |-> [m \in Meshes |-> [b \in Bones |->
              CASE m = "hair" /\ b \in {2,3,4,5} -> IF block = "constraint" /\ b \in {3,4} THEN 0 ELSE 1
                [] m = "tips" /\ b = 1 -> 2
                [] m = "tips" /\ b = 2 -> IF block = "overflow" THEN 3 ELSE 1
                [] OTHER -> 0]],
     reference |-> IF block = "constraint" THEN {4} ELSE {},
     protected |-> CASE block = "mask" -> {2} [] block = "lock" -> {1} [] OTHER -> {},
     parented |-> FALSE, skin |-> FALSE, decoration |-> 1, origin |-> 0]

Group ==
    /\ {1,5} \subseteq data.live /\ 6 \notin data.live
    /\ data.parent[1] = data.parent[5]
    /\ Begin("group", [data EXCEPT !.live = @ \cup {6}, !.parent[1] = 6, !.parent[5] = 6])

Attach(b) ==
    /\ ~data.parented /\ ~data.skin /\ b \in data.live /\ b # 6
    /\ Begin("attach", [data EXCEPT !.parented = TRUE, !.skin = TRUE,
                           !.origin = b, !.w["pin"][b] = 4])

\* Resolve deleted parents before writing any group. At most four hops.
Step(b, removed) == IF b \in removed THEN data.parent[b] ELSE b
Dest(b, r) == Step(Step(Step(Step(b,r),r),r),r)
Add(m,b,r,i) == IF i \in r /\ Dest(i,r) = b THEN data.w[m][i] ELSE 0
Plan(r) == [m \in Meshes |-> [b \in Bones |-> data.w[m][b] +
            Add(m,b,r,1) + Add(m,b,r,2) + Add(m,b,r,3) + Add(m,b,r,4)]]

\* Concrete source groups 1 and 2 on tips; lock/mask is on that mesh only.
Transfer(r, kind) ==
    /\ r # {} /\ r \subseteq (data.live \cap Strand)
    /\ r \cap data.reference = {}
    /\ \A i \in r : Dest(i,r) # 6
    /\ \A i \in r \cap {1,2} : {i, Dest(i,r)} \cap data.protected = {}
    /\ LET plan == Plan(r) IN
       /\ \A m \in Meshes : \A b \in Bones : plan[m][b] <= 4
       /\ data' = [data EXCEPT !.w = plan]
    /\ phase' = kind /\ before' = data /\ cut' = r

\* Fixed percentages on a full strand. Selecting the fork itself gives a
\* singleton chain, hence no reduction. Also stop before a second start.
Reduce(starts, percent) ==
    /\ Strand \subseteq data.live
    /\ (0 \notin starts \/ 6 \notin data.live)
    /\ LET n == IF 0 \in starts THEN 1 ELSE IF 3 \in starts THEN 2 ELSE 4
           keep == IF percent = 100 \/ n = 1 THEN 1 ELSE n \div 2
           offsets == {(i * n) \div keep : i \in 0..(keep-1)}
           retained == {i + start : i \in offsets, start \in starts}
           chain == IF 0 \in starts THEN {0} ELSE Strand
       IN Transfer(chain \ retained, IF percent = 100 /\ starts = {1} THEN "collapse" ELSE "reduce")

\* In this fixture Head and the sibling always have a weighted descendant
\* or their own weight. Prune only the unused suffix of the strand.
Used == data.reference \cup data.protected \cup
        {b \in data.live : \E m \in Meshes : data.w[m][b] > 0}
Prune ==
    /\ LET r == {i \in data.live \cap Strand : (i..4) \cap Used = {}} IN
       /\ r # {} /\ cut' = r
    /\ before' = data /\ phase' = "prune" /\ UNCHANGED data

FinishEdit ==
    /\ phase \in {"prune", "merge", "reduce", "collapse"}
    /\ phase' = "edited"
    /\ data' = [data EXCEPT !.live = @ \ cut,
          !.parent = [i \in 1..6 |-> IF i \in cut THEN 0 ELSE Dest(data.parent[i],cut)],
          !.w = [m \in Meshes |-> [i \in Bones |-> IF i \in cut THEN 0 ELSE data.w[m][i]]]]
    /\ UNCHANGED <<before, cut>>

RigCommand ==
    \/ Group
    \/ \E b \in {3,4,6} : Attach(b)
    \/ \E r \in {{1},{2},{2,3},{3,4},{4}} : Transfer(r,"merge")
    \/ \E starts \in {{0},{1},{1,3}}, p \in {50,100} : Reduce(starts,p)
    \/ Prune
    \/ /\ data.reference # {} /\ Begin("unpin", [data EXCEPT !.reference = {}])
    \/ /\ data.reference = {}
       /\ Begin("pin", [data EXCEPT !.reference = IF 4 \in data.live THEN {4} ELSE {5}])

\* avatar_pose: two meshes, a unit translation or identity, one new key
\* name and at most one Rest commit. Coat has a live expression offset 3.
Parts == {"coat", "trim"}
Mix(m) == IF m = "coat" THEN 3 ELSE 0
Pose(block) == [mode |-> "object", delta |-> 0, rest |-> 0,
    basis |-> [m \in Parts |-> 0], raw |-> 3, key |-> [m \in Parts |-> -1],
    block |-> block, baked |-> FALSE]
Shown(d,m) == d.basis[m] + Mix(m) + d.delta

PoseCommand ==
    \/ \E reset \in BOOLEAN :
        Begin(IF reset THEN "reset" ELSE "keep", [data EXCEPT
            !.mode = IF @ = "pose" THEN "object" ELSE "pose",
            !.delta = IF reset THEN 0 ELSE @])
    \/ /\ data.mode = "pose" /\ Begin("move", [data EXCEPT !.delta = 1 - @])
    \/ /\ data.block # "shared" /\ data.key["coat"] = -1
       /\ Begin("keyWrite", [data EXCEPT !.key = [m \in Parts |->
            Shown(data,m) - (data.basis[m] + Mix(m)) + data.basis[m]]])
    \/ /\ ~data.baked /\ data.block = "none"
       /\ Begin("restWrite", [data EXCEPT !.mode = "pose",
            !.basis = [m \in Parts |-> data.basis[m] + data.delta], !.raw = @ + data.delta,
            !.key = [m \in Parts |-> IF data.key[m] = -1 THEN -1 ELSE data.key[m] + data.delta]])

CommitRest ==
    /\ phase = "restWrite" /\ phase' = "rest"
    \* Leaving Pose Mode can fail after armature_apply has committed.
    /\ \E mode \in {"object","pose"} : data' = [data EXCEPT
           !.rest = @ + data.delta, !.delta = 0, !.mode = mode, !.baked = TRUE]
    /\ UNCHANGED <<before, cut>>

\* avatar_face: lids summarize four keys; eyes stand for two pose owners.
\* Source weights distinguish left/right. A valid raw relative expression
\* has Basis 0, source 6, relative 2 and half mask; slider mix is unrelated.
Eyes == {"left","right"}
Channels == Eyes \cup {"lids"}
Face(shared) == [enabled |-> {}, deform |-> Eyes, source |-> [left |-> 1, right |-> 2],
         sharedSkin |-> shared,
         groups |-> [e \in Eyes |-> 0], pivot |-> 0, viseme |-> -1,
         mix |-> 7, value |-> [c \in Channels |-> 0], saved |-> [c \in Channels |-> -1]]

Setup(parts) ==
    /\ parts \cap data.enabled = {}
    /\ IF "left" \in parts /\ data.sharedSkin
          THEN Begin("lidWrite", [data EXCEPT !.enabled = @ \cup (parts \ Eyes)])
          ELSE Begin(IF "left" \in parts THEN "eyeWrite" ELSE "created",
                  [data EXCEPT !.enabled = @ \cup parts, !.deform = @ \ parts,
                   !.groups = IF "left" \in parts THEN data.source ELSE @])

\* Tests write all configured channels, including neutral values. New
\* channels can be configured between tests. Reset only touches saved ones.
Test(target) ==
    /\ data.enabled # {}
    /\ Begin(IF target = 0 THEN "neutralTest" ELSE "activeTest", [data EXCEPT
        !.saved = [c \in Channels |-> IF c \in data.enabled /\ data.saved[c] = -1
                   THEN data.value[c] ELSE data.saved[c]],
        !.value = [c \in Channels |-> IF c \in data.enabled THEN target ELSE data.value[c]]])

Reset ==
    /\ \E c \in Channels : data.saved[c] # -1
    /\ Begin("restored", [data EXCEPT
        !.value = [c \in Channels |-> IF data.saved[c] = -1 THEN data.value[c] ELSE data.saved[c]],
        !.saved = [c \in Channels |-> -1]])

FaceCommand ==
    \/ \E parts \in {Eyes, {"lids"}, Channels} : Setup(parts)
    \/ /\ data.viseme = -1 /\ Begin("visemes", [data EXCEPT !.viseme = (6-2) \div 2])
    \/ /\ Eyes \subseteq data.enabled
       /\ \A e \in Eyes : data.saved[e] = -1 /\ data.value[e] = 0
       /\ Begin("adjust", [data EXCEPT !.pivot = 1 - @])
    \/ \E c \in data.enabled :
          /\ data.saved[c] = -1 /\ Begin("manual", [data EXCEPT !.value[c] = 1 - @])
    \/ \E target \in {0,2} : Test(target)
    \/ Reset

Init ==
    /\ phase = "idle" /\ cut = {}
    /\ \/ /\ family = "rig" /\ \E b \in {"none","constraint","mask","lock","overflow"} : data = Rig(b)
       \/ /\ family = "pose" /\ \E b \in {"none","shared","short","animated"} : data = Pose(b)
       \/ /\ family = "face" /\ \E shared \in BOOLEAN : data = Face(shared)
    /\ before = data

\* No command interleaves with a write. Interrupt before entering Edit Mode,
\* before committing Rest, after key writes or during setup of the eye groups.
Rollback ==
    /\ phase \in {"merge","reduce","collapse","keyWrite","restWrite","eyeWrite","lidWrite"}
    /\ phase' = "failed" /\ UNCHANGED <<before,cut>>
    /\ data' = CASE family = "rig" -> [data EXCEPT !.w = before.w]
                 [] family = "pose" -> [data EXCEPT !.mode = before.mode, !.basis = before.basis,
                                         !.raw = before.raw, !.key = before.key]
                 [] family = "face" -> [data EXCEPT !.enabled = before.enabled,
                                         !.groups = before.groups, !.deform = before.deform]

Next ==
    /\ UNCHANGED family
    /\ \/ /\ phase = "idle"
          /\ CASE family = "rig" -> RigCommand
               [] family = "pose" -> PoseCommand
               [] family = "face" -> FaceCommand
       \/ FinishEdit \/ CommitRest \/ Rollback
       \/ /\ phase \notin {"idle","merge","reduce","collapse","prune","restWrite","lidWrite"}
          /\ phase' = "idle" /\ before' = data /\ cut' = {} /\ UNCHANGED data

FailureAtomic == phase = "failed" => data = before

\* Compare against the original strand order and independent interval sums,
\* not the removal plan. A nearest ancestor cannot skip a surviving bone.
Root == IF 6 \in data.live THEN 6 ELSE 0
ChainOrder ==
    family = "rig" =>
      /\ data.parent[5] = Root
      /\ \A i \in data.live \cap Strand :
         LET p == data.parent[i] IN
           /\ p \in data.live /\ (p = Root \/ p \in 1..(i-1))
           /\ \A j \in data.live \cap 1..(i-1) : p # Root /\ p >= j
      /\ phase = "reduce" => cut = {2,4}
      /\ phase = "collapse" => cut = {2,3,4}
      /\ phase = "prune" => \A i \in cut :
          /\ (i..4) \cap (data.live \ cut) = {}
          /\ \A m \in Meshes : data.w[m][i] = 0

Protected ==
    family = "rig" =>
      /\ data.reference \cup data.protected \subseteq data.live
      /\ \A b \in before.protected : data.w["tips"][b] = before.w["tips"][b]
      /\ phase \in {"merge","reduce","collapse"} =>
           /\ cut \cap (before.reference \cup before.protected) = {}
           /\ \A i \in cut : \A m \in Meshes : data.w[m][i] = before.w[m][i]

Prefix(w,i) == w[0] + (IF i >= 1 THEN w[1] ELSE 0) + (IF i >= 2 THEN w[2] ELSE 0)
                   + (IF i >= 3 THEN w[3] ELSE 0) + (IF i >= 4 THEN w[4] ELSE 0)
Weights ==
    family = "rig" =>
      /\ \A m \in Meshes : \A b \in Bones : data.w[m][b] \in 0..4
      /\ phase = "edited" =>
          \A m \in Meshes :
            /\ data.w[m][5] = before.w[m][5] /\ data.w[m][6] = 0
            /\ \A b \in cut : data.w[m][b] = 0
            /\ \A i \in 1..5 : i \in data.live =>
                  Prefix(data.w[m],i-1) = Prefix(before.w[m],i-1)

Attachment ==
    family = "rig" =>
      /\ data.parented = data.skin /\ data.decoration = 1
      /\ phase = "attach" => ~before.skin /\ data.origin \in {3,4} /\ data.w["pin"][data.origin] = 4
      /\ phase \notin {"merge","reduce","collapse"} =>
           Prefix(data.w["pin"],4) = (IF data.skin THEN 4 ELSE 0)

PoseSafety ==
    family = "pose" =>
      /\ phase = "reset" => data.delta = 0
      /\ phase = "keep" => data.delta = before.delta
      /\ phase = "keyWrite" =>
          /\ before.block # "shared" /\ data.delta = before.delta
          /\ \A m \in Parts : data.key[m] + Mix(m) = Shown(before,m)
      /\ phase = "rest" =>
          /\ before.block = "none" /\ data.delta = 0
          /\ \A m \in Parts :
              /\ Shown(data,m) = Shown(before,m) /\ data.basis[m] = data.rest
              /\ before.key[m] # -1 => data.key[m] - data.rest = before.key[m] - before.rest
          /\ data.raw - data.rest = 3

Tracking ==
    family = "face" =>
      /\ data.mix = 7 /\ data.viseme \in {-1,2}
      /\ phase = "visemes" => before.viseme = -1 /\ data.viseme = 2
      /\ data.source = Face(FALSE).source
      /\ data.sharedSkin => data.deform = Eyes
      /\ \A e \in Eyes :
          /\ (e \in data.deform) <=> (e \notin data.enabled)
          /\ data.groups[e] = (IF e \in data.enabled THEN Face(FALSE).source[e] ELSE 0)
          /\ phase = "adjust" => before.saved[e] = -1 /\ before.value[e] = 0

FirstTestRestored ==
    family = "face" =>
      \A c \in Channels :
        /\ phase \in {"neutralTest", "activeTest"} =>
              IF c \in before.enabled
              THEN data.saved[c] # -1 /\ data.value[c] = (IF phase = "neutralTest" THEN 0 ELSE 2)
              ELSE data.value[c] = before.value[c]
        /\ before.saved[c] = -1 /\ data.saved[c] # -1 => data.saved[c] = before.value[c]
        /\ before.saved[c] # -1 => IF phase = "restored"
              THEN data.value[c] = before.saved[c] /\ data.saved[c] = -1
              ELSE data.saved[c] = before.saved[c]
        /\ phase = "restored" /\ before.saved[c] = -1 => data.value[c] = before.value[c]
=============================================================================
