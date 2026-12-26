-------------------------- MODULE MeshLifecycle --------------------------
EXTENDS Integers, FiniteSets
\* Three quads in a strip. Each occurrence ID stands for a fixed set of local
\* corners. Seam i is the coincident edge between faces i and i+1; a joined
\* seam shares both vertices. No other vertices are within welding distance.
\* Split the whole strip, join all outputs, repeat. One armature operation can
\* run at any command boundary, including while the garment is in pieces.
Rows == 1..3
Seams == 1..2
BaseX == 4
BaseBones == {[name |-> "Root", parent |-> "none", x |-> 0],
              [name |-> "Sleeve", parent |-> "Root", x |-> 0]}

VARIABLES input, parts, seams, prior, operation, rigs, bones, donorX, transfer, phase
meshHistory == <<seams, prior, operation>>
armatures == <<rigs, bones, donorX, transfer, phase>>

Init ==
    /\ input \in [labels : [Rows -> {"A", "B"}], modifier : BOOLEAN,
                 x : {0, 2}, sign : {-1, 1}, shared : 0..2]
    /\ parts = {[faces |-> {[id |-> i, mat |-> input.labels[i]] : i \in Rows},
                 parent |-> "donor", target |-> IF input.modifier THEN "donor" ELSE "none",
                 x |-> 8, sign |-> 1]}
    /\ seams = Seams /\ prior = Seams /\ operation = "strip"
    /\ rigs = {"base", "donor"} /\ bones = BaseBones /\ donorX = input.x
    /\ transfer = [merge |-> FALSE, align |-> FALSE] /\ phase = "ready"

\* A loose component starts after each cut. The vertex group contains all
\* corners of the first quad only; use it when that quad is disconnected.
Bucket(mode, f) ==
    CASE mode = "material" -> f.mat
      [] mode = "group" -> f.id = 1
      [] mode = "loose" -> Cardinality({s \in Seams \ seams : s < f.id})

Split(mode) ==
    /\ Cardinality(parts) = 1
    /\ mode # "group" \/ 1 \notin seams
    /\ LET p == CHOOSE part \in parts : TRUE
           keys == {Bucket(mode, f) : f \in p.faces}
           piece(k) == [p EXCEPT !.faces = {f \in p.faces : Bucket(mode, f) = k}]
       IN /\ parts' = {piece(k) : k \in keys}
          /\ seams' = {s \in seams : \E k \in keys :
                 {s, s+1} \subseteq {f.id : f \in piece(k).faces}}
    /\ prior' = seams /\ operation' = mode
    /\ UNCHANGED armatures

Join(active, weld) ==
    /\ Cardinality(parts) >= 2
    /\ parts' = {[active EXCEPT !.faces = UNION {p.faces : p \in parts}]}
    /\ seams' = IF weld THEN Seams ELSE seams
    /\ prior' = seams /\ operation' = IF weld THEN "weld" ELSE "join"
    /\ UNCHANGED armatures

\* Two two-bone chains. Only the named case variants collide. Coordinates
\* model one translated, optionally reflected axis, not matrix decomposition.
MapName(n) == CASE n = "root" -> "Root" [] n = "sleeve" -> "Sleeve" [] OTHER -> n
MergeBones(x) ==
    LET root == IF input.shared > 0 THEN "root" ELSE "Other"
        child == IF input.shared = 2 THEN "sleeve" ELSE "Cuff"
        donor == {[name |-> root, parent |-> "none", x |-> 0],
                  [name |-> child, parent |-> root, x |-> 0]}
        fresh == {b \in donor : MapName(b.name) \notin {a.name : a \in bones}}
    IN bones \cup {[b EXCEPT !.parent = MapName(@), !.x = x + input.sign * @ - BaseX] : b \in fresh}

BeginTransfer(merge, align) ==
    /\ phase = "ready" /\ phase' = "moving"
    /\ transfer' = [merge |-> merge, align |-> align]
    /\ donorX' = IF align /\ input.shared >= 2 THEN donorX + (BaseX - donorX) ELSE donorX
    /\ bones' = IF merge THEN MergeBones(donorX') ELSE bones
    /\ UNCHANGED <<parts, meshHistory, rigs>>

\* Reparent the donor's mesh children in any order, preserving their world
\* frames after alignment. Do not interleave other commands inside the loop.
Move(p) ==
    /\ phase = "moving" /\ p.parent = "donor"
    /\ LET moved == [p EXCEPT !.parent = "base",
                     !.target = IF @ = "donor" THEN "base" ELSE @,
                     !.x = donorX + input.sign * @ - BaseX, !.sign = input.sign * @]
       IN parts' = (parts \ {p}) \cup {moved}
    /\ UNCHANGED <<meshHistory, armatures>>

Finish ==
    /\ phase = "moving" /\ \A p \in parts : p.parent # "donor"
    /\ rigs' = IF transfer.merge THEN rigs \ {"donor"} ELSE rigs
    /\ phase' = "done"
    /\ UNCHANGED <<parts, meshHistory, bones, donorX, transfer>>

Next ==
    /\ UNCHANGED input
    /\ \/ /\ phase # "moving"
          /\ \/ \E mode \in {"material", "loose", "group"} : Split(mode)
             \/ \E p \in parts, weld \in BOOLEAN : Join(p, weld)
       \/ \E merge, align \in BOOLEAN : BeginTransfer(merge, align)
       \/ \E p \in parts : Move(p)
       \/ Finish

Owners(i) == {p \in parts : i \in {f.id : f \in p.faces}}
FaceInventory ==
    /\ \A i \in Rows : Cardinality(Owners(i)) = 1
    /\ \A p \in parts : p.faces # {} /\
           \A f \in p.faces : f.id \in Rows /\ f.mat = input.labels[f.id]

\* Specify the expected equivalence relation independently of the buckets.
Partition ==
    /\ \A i, j \in Rows : (Owners(i) = Owners(j)) <=>
           CASE operation = "material" -> input.labels[i] = input.labels[j]
             [] operation = "loose" -> (IF i < j THEN i..(j-1) ELSE j..(i-1)) \subseteq prior
             [] operation = "group" -> ((i = 1) <=> (j = 1))
             [] OTHER -> TRUE
    /\ seams = IF operation = "weld" THEN Seams
               ELSE {s \in prior : Owners(s) = Owners(s+1)}

LiveReferences ==
    /\ rigs = IF phase = "done" /\ transfer.merge THEN {"base"} ELSE {"base", "donor"}
    /\ \A p \in parts :
          /\ p.parent \in rigs
          /\ p.target = IF input.modifier THEN p.parent ELSE "none"
          /\ phase = "ready" => p.parent = "donor"
          /\ phase = "done" => p.parent = "base"

WorldFrames ==
    /\ donorX = IF transfer.align /\ input.shared = 2 THEN BaseX ELSE input.x
    /\ \A p \in parts :
          LET x == IF p.parent = "base" THEN BaseX ELSE donorX
              sign == IF p.parent = "base" THEN 1 ELSE input.sign
          IN /\ x + sign * p.x = donorX + input.sign * 8
             /\ sign * p.sign = input.sign

BoneHierarchy ==
    LET extra == CASE input.shared = 0 ->
                          {[name |-> "Other", parent |-> "none", x |-> input.x - BaseX],
                           [name |-> "Cuff", parent |-> "Other", x |-> input.x - BaseX]}
                   [] input.shared = 1 -> {[name |-> "Cuff", parent |-> "Root", x |-> input.x - BaseX]}
                   [] OTHER -> {}
    IN bones = IF transfer.merge THEN BaseBones \cup extra ELSE BaseBones
=============================================================================
