-------------------------- MODULE AvatarLifecycle --------------------------
EXTENDS Naturals
\* One dialog and one synchronous operator. A Preview can start while the
\* dialog is open. An external writer can claim the base output name even
\* after preflight, but cannot replace a file we already own. Cleanup works.
\* Tokens stand for whole IDs, parsed inputs, filenames and file contents.

Panels == {"body", "trim"}
Sources == Panels \cup {"rig"}
Copy == [body |-> "B", trim |-> "T", rig |-> "R"]
New == {Copy[i] : i \in Sources}
IDs == Sources \cup New
Locations == [body |-> {"outfit", "trim"}, trim |-> {"trim"}, rig |-> {"root"}]
Destinations == {"root", "outfit", "shared"}
Names == {"base", "numbered", "second"}
Slots == {"face", "lining", "repeat", "outside"}
OriginalSlots == [s \in Slots |-> IF s = "lining" THEN "color" ELSE "fabric"]

\* The first ZIP entry is model A. Model B, if present, needs an exact
\* choice. Bad entries invalidate the entire archive, even if not selected.
Requests ==
    [op : {"model"}, dest : Destinations]
    \cup [op : {"zip"}, dest : Destinations, member : {"auto", "A", "B", "missing"},
          extra : {"texture", "B", "unsafe", "duplicate", "overLimit"}]
    \cup [op : {"fbx"}, dest : Destinations, animated : BOOLEAN]
    \cup [op : {"translate"}, rigged : BOOLEAN, join : {FALSE}]
    \cup [op : {"fix"}, rigged : {TRUE}, join : BOOLEAN]
    \cup [op : {"reduce"}, trim : {"free", "protected", "saved"}]
    \cup [op : {"export"}, embed : BOOLEAN, media : {"disk", "packedOnly", "collision", "missing"}]
    \cup [op : {"png"}, relink : BOOLEAN]

VARIABLES q, preview, rival, phase, w
vars == <<q, preview, rival, phase, w>>
Vacant == [links |-> {}, data |-> "none", skin |-> "none"]
Empty == [token |-> "none", faces |-> 0]
Start ==
    [window |-> "home", active |-> "body", selected |-> Panels, rate |-> "original",
     objects |-> [i \in IDs |-> IF i \in Sources THEN
         [links |-> Locations[i], data |-> i, skin |-> IF i = "rig" \/ (q.op = "translate" /\ ~q.rigged)
                                                      THEN "none" ELSE "rig"] ELSE Vacant],
     buffers |-> [i \in IDs |-> IF i \in Sources THEN [token |-> i, faces |-> IF i = "rig" THEN 0 ELSE 8] ELSE Empty],
     hidden |-> {}, renderHidden |-> {"trim"}, otherHidden |-> {}, packed |-> FALSE,
     slots |-> OriginalSlots, materials |-> {}, images |-> {},
     disk |-> [n \in Names |-> "empty"], owned |-> {}, temp |-> "none"]

Init ==
    /\ q \in Requests /\ phase = "dialog" /\ preview = FALSE /\ rival = FALSE /\ w = Start

Step(p, result) == phase' = p /\ w' = result
Live == {i \in New : w.objects[i] # Vacant}
Create(s, i, links, skin) ==
    LET id == Copy[i] IN
    [s EXCEPT !.objects[id] = [links |-> links, data |-> id, skin |-> skin],
              !.buffers[id] = s.buffers[i]]
Discard(s, id) == [s EXCEPT !.objects[id] = Vacant, !.buffers[id] = Empty]

\* Only newly acquired IDs and files belong to this command. Restore UI,
\* visibility, rate and slot assignments; never rewrite source ID contents.
Abort ==
    Step("failed", [w EXCEPT
        !.objects = [i \in IDs |-> IF i \in New THEN Vacant ELSE w.objects[i]],
        !.buffers = [i \in IDs |-> IF i \in New THEN Empty ELSE w.buffers[i]],
        !.window = "home", !.active = Start.active, !.selected = Start.selected, !.rate = Start.rate,
        !.hidden = @ \ Panels, !.renderHidden = Start.renderHidden, !.otherHidden = @ \ New,
        !.packed = FALSE, !.slots = Start.slots, !.materials = {}, !.images = {},
        !.disk = [n \in Names |-> IF n \in w.owned THEN "empty" ELSE w.disk[n]],
        !.owned = {}, !.temp = "none"])

\* avatar_archive._unpack validates the directory before extraction. Model
\* the private tree by the chosen member; it survives until images are packed.
Unpack ==
    /\ q.extra \in {"texture", "B"}
    /\ LET models == IF q.extra = "B" THEN {"A", "B"} ELSE {"A"}
           member == IF q.member = "auto" /\ models = {"A"} THEN "A" ELSE q.member
       IN /\ member \in models
          /\ Step("destination", [w EXCEPT !.temp = member])

\* Model imports use a scratch scene. Direct FBX instead links into the
\* destination while importing and may change the scene rate before failure.
Import ==
    \/ /\ phase = "start" /\ q.op = "zip" /\ Unpack
    \/ /\ phase = IF q.op = "zip" THEN "destination" ELSE "start"
       /\ q.dest # "shared"
       /\ IF q.op = "fbx"
          THEN Step("fbxMesh", Create([w EXCEPT !.rate = "imported"], "rig", {q.dest}, "none"))
          ELSE Step("parse", Create([w EXCEPT !.window = "scratch"], "rig", {"scratch"}, "none"))
    \/ /\ phase \in {"parse", "fbxMesh"}
       /\ LET place == IF w.window = "scratch" THEN "scratch" ELSE q.dest
              s == Create(w, "body", {place}, "R")
              payload == IF q.op = "zip" THEN w.temp ELSE q.op
          IN Step(IF q.op = "fbx" THEN "finishImport" ELSE "link",
                  [s EXCEPT !.buffers[s.objects["B"].data].token = payload])
    \/ /\ phase = "link"
       /\ Step(IF q.op = "zip" THEN "pack" ELSE "finishImport",
               [w EXCEPT !.objects["B"].links = {q.dest}, !.objects["R"].links = {q.dest}, !.window = "home"])
    \/ /\ phase = "pack" /\ Step("finishImport", [w EXCEPT !.packed = TRUE])
    \/ /\ phase = "finishImport"
       /\ Step("done", [w EXCEPT !.temp = "none", !.active = "B", !.selected = Live,
                        !.rate = IF q.op = "fbx" /\ ~q.animated THEN Start.rate ELSE @])

\* Translate and Fix switch the window before building a fresh scene. The
\* two skinned panels can be joined only on Fix. A failed join can already
\* have consumed the donor. Rigless translation has no skin or active rig.
SceneCopy ==
    \/ /\ phase = "start"
       /\ LET s == [w EXCEPT !.window = "new", !.selected = {}, !.active = "none"]
          IN Step("body", IF q.rigged THEN Create(s, "rig", {"newRoot"}, "none") ELSE s)
    \/ /\ phase \in Panels
       /\ LET s == Create(w, phase, {"newRoot"}, IF q.rigged THEN "R" ELSE "none")
              data == s.objects[Copy[phase]].data
          IN Step(IF phase = "body" THEN "trim" ELSE IF q.join THEN "join" ELSE "select",
                  [s EXCEPT !.buffers[data].token = q.op])
    \/ /\ phase = "join"
       /\ Step("select", Discard([w EXCEPT !.buffers["B"].faces = @ + w.buffers["T"].faces], "T"))
    \/ /\ phase = "select"
       /\ Step("done", [w EXCEPT !.selected = Live, !.active = IF q.rigged THEN "R" ELSE "B"])

\* Reduce two eight-triangle panels to a shared budget of twelve. Take
\* final collapse counts (after any retries) as inputs, not a mesh solver.
\* Charge protected panels in full. If the first panel frees enough space,
\* _stage leaves the second untouched even when it has a Saved fit.
Output(i) == IF Copy[i] \in Live THEN Copy[i] ELSE i
Count(i) == w.buffers[w.objects[Output(i)].data].faces
Reduce ==
    \/ /\ phase = "start" /\ Step("body", [w EXCEPT !.selected = {}])
    \/ /\ phase \in Panels
       /\ IF phase = "trim" /\ (q.trim = "protected" \/ Count("body") + Count("trim") <= 12)
          THEN Step("budget", w)
          ELSE /\ phase # "trim" \/ q.trim # "saved"
               /\ LET i == phase
                      links == w.objects[i].links
                  IN Step("collapse", Create([w EXCEPT !.active = Copy[i]], i, links, "rig"))
    \/ /\ phase = "collapse"
       /\ \E n \in 4..8 :
            LET id == w.active
                s == [w EXCEPT !.buffers[w.objects[id].data].faces = n]
            IN Step(IF id = "B" THEN "trim" ELSE "budget", IF n < w.buffers[id].faces THEN s ELSE Discard(s, id))
    \/ /\ phase = "budget" /\ Count("body") + Count("trim") <= 12
       /\ Step("publish", [w EXCEPT !.selected = Start.selected, !.active = Start.active])
    \/ /\ phase = "publish"
       /\ \E i \in Panels :
            /\ Copy[i] \in Live /\ i \notin w.hidden
            /\ Step("publish", [w EXCEPT !.hidden = @ \cup {i}, !.renderHidden = @ \cup {i},
                                !.otherHidden = @ \cup {Copy[i]}, !.selected = (@ \ {i}) \cup {Copy[i]}])
    \/ /\ phase = "publish" /\ Live \subseteq w.selected
       /\ Step("done", [w EXCEPT !.active = Output(Start.active)])

\* FBX: a packed-only image requires embedding; two disk images with the
\* same basename conflict only when flattened for embedding. A complete,
\* nonempty temporary export is published by a no-replace rename or link.
Export ==
    \/ /\ phase = "start" /\ w.disk["base"] = "empty"
       /\ q.media \in IF q.embed THEN {"disk", "packedOnly"} ELSE {"disk", "collision"}
       /\ Step("write", [w EXCEPT !.temp = "draft"])
    \/ /\ phase = "write" /\ \E result \in {"empty", "cancelled", "complete"} :
           Step("publish", [w EXCEPT !.temp = result])
    \/ /\ phase = "publish" /\ w.temp = "complete" /\ w.disk["base"] = "empty"
       /\ Step("done", [w EXCEPT !.disk["base"] = w.temp, !.temp = "none"])

\* PNG: two distinct images, one repeated material and one unselected
\* user. A checked scratch PNG is copied into an exclusively created file.
\* The first image may need one numbered alternative. Unlike FBX, a partial
\* file can exist until rollback. Relinking happens after both writes.
Textures ==
    \/ /\ phase = "start"
       /\ Step("render", [w EXCEPT !.materials = IF q.relink THEN {"fabricCopy", "colorCopy"} ELSE {}])
    \/ /\ phase = "render"
       /\ Step("reserve", [w EXCEPT !.temp = IF w.owned = {} THEN "fabricPNG" ELSE "colorPNG"])
    \/ /\ phase = "reserve"
       /\ LET name == IF w.owned # {} THEN "second" ELSE IF w.disk["base"] = "empty" THEN "base" ELSE "numbered"
          IN /\ w.disk[name] = "empty"
             /\ Step("write", [w EXCEPT !.disk[name] = "partial", !.owned = @ \cup {name}])
    \/ /\ phase = "write"
       /\ \E n \in w.owned :
            /\ w.disk[n] = "partial"
            /\ Step(IF n # "second" THEN "render" ELSE IF q.relink THEN "load" ELSE "done",
                    [w EXCEPT !.disk[n] = w.temp, !.temp = "none"])
    \/ /\ phase = "load" /\ Step("assign", [w EXCEPT !.images = {w.disk[n] : n \in w.owned}])
    \/ /\ phase = "assign"
       /\ \E s \in Slots \ {"outside"} :
            /\ w.slots[s] = OriginalSlots[s]
            /\ Step("assign", [w EXCEPT !.slots[s] = IF @ = "color" THEN "colorCopy" ELSE "fabricCopy"])
    \/ /\ phase = "assign" /\ \A s \in Slots \ {"outside"} : w.slots[s] \in w.materials
       /\ Step("done", w)

Execute ==
    CASE q.op \in {"model", "zip", "fbx"} -> Import
      [] q.op \in {"translate", "fix"} -> SceneCopy
      [] q.op = "reduce" -> Reduce
      [] q.op = "export" -> Export
      [] q.op = "png" -> Textures

Next ==
    \/ /\ phase = "dialog" /\ ~preview /\ preview' = TRUE /\ UNCHANGED <<q, phase, rival, w>>
    \/ /\ q.op \in {"export", "png"} /\ phase \notin {"done", "failed"}
       /\ ~rival /\ w.disk["base"] = "empty" /\ rival' = TRUE
       /\ w' = [w EXCEPT !.disk["base"] = "theirs"] /\ UNCHANGED <<q, phase, preview>>
    \/ /\ UNCHANGED <<q, preview, rival>>
       /\ CASE phase = "dialog" -> IF preview THEN Abort ELSE Step("start", w)
            [] phase \in {"done", "failed"} -> UNCHANGED <<phase, w>>
            [] OTHER -> Execute \/ Abort

PreviewProtected == preview => phase \in {"dialog", "failed"}
SourcesIntact ==
    /\ \A i \in Sources : w.objects[i] = Start.objects[i] /\ w.buffers[i] = Start.buffers[i]
    /\ w.slots["outside"] = "fabric"
    /\ \A i \in Live : w.objects[i].data = i

RollbackComplete ==
    phase = "failed" => w = IF rival THEN [Start EXCEPT !.disk["base"] = "theirs"] ELSE Start

ArchiveChoice ==
    q.op = "zip" =>
        LET member == IF phase = "done" THEN w.buffers["B"].token ELSE w.temp IN
        /\ member # "none" =>
            /\ q.extra \notin {"unsafe", "duplicate", "overLimit"}
            /\ member = "A" \/ (member = "B" /\ q.extra = "B")
            /\ member = q.member \/ (q.member = "auto" /\ q.extra = "texture")
        /\ phase = "done" => member # "none" /\ w.packed

ImportDestination ==
    \* A valid FBX request must have a path through import, not only Abort.
    /\ q.op = "fbx" /\ ~preview /\ q.dest # "shared" /\
       phase \in {"dialog", "start", "fbxMesh", "finishImport"} =>
           LET successor == [dialog |-> "start", start |-> "fbxMesh",
                             fbxMesh |-> "finishImport", finishImport |-> "done"]
           IN ENABLED (Next /\ phase' = successor[phase])
    /\ q.op \in {"model", "zip", "fbx"} =>
        /\ Live # {} => q.dest # "shared"
        /\ phase = "done" =>
            /\ w.window = "home" /\ Live = {"R", "B"}
            /\ \A i \in Live : w.objects[i].links = {q.dest}
            /\ w.objects["B"].skin = "R"
            /\ q.op # "fbx" => w.active = "B" /\ w.selected = Live
            /\ w.rate = IF q.op = "fbx" /\ q.animated THEN "imported" ELSE "original"

IndependentScene ==
    phase = "done" /\ q.op \in {"fix", "translate"} =>
        /\ w.window = "new" /\ w.selected = Live
        /\ w.active = IF q.rigged THEN "R" ELSE "B"
        /\ ("R" \in Live) = q.rigged /\ "B" \in Live /\ ("T" \in Live) = ~q.join
        /\ w.buffers["B"].faces + w.buffers["T"].faces = 16
        /\ \A i \in Live :
            /\ w.objects[i].links = {"newRoot"}
            /\ i # "R" =>
                 /\ w.objects[i].skin = IF q.rigged THEN "R" ELSE "none"
                 /\ w.buffers[i].token = q.op

ReducedCopies ==
    q.op = "reduce" /\ phase = "done" =>
        /\ w.window = "home" /\ w.active = IF "B" \in Live THEN "B" ELSE "body"
        /\ q.trim \in {"saved", "protected"} => "T" \notin Live
        /\ w.selected = (Panels \ w.hidden) \cup Live
        /\ w.renderHidden = Start.renderHidden \cup w.hidden /\ w.otherHidden = Live
        /\ \A i \in Panels :
            /\ (i \in w.hidden) = (Copy[i] \in Live)
            /\ i \in w.hidden =>
                /\ w.objects[Copy[i]].links = Locations[i]
                /\ w.objects[Copy[i]].skin = "rig" /\ w.buffers[Copy[i]].faces \in 1..7
        /\ (IF "body" \in w.hidden THEN w.buffers["B"].faces ELSE 8)
           + (IF "trim" \in w.hidden THEN w.buffers["T"].faces ELSE 8) <= 12

NoOverwrite ==
    /\ rival => w.disk["base"] = "theirs" /\ "base" \notin w.owned
    /\ phase \in {"done", "failed"} => w.temp = "none"

CompleteExport ==
    q.op = "export" /\ phase = "done" =>
        /\ ~rival /\ w.disk["base"] = "complete"
        /\ q.media # "missing" /\ (q.media = "packedOnly" => q.embed)
        /\ q.media = "collision" => ~q.embed

TextureOwnership ==
    q.op = "png" =>
        /\ w.slots # OriginalSlots => q.relink /\ w.images = {"fabricPNG", "colorPNG"}
        /\ phase = "done" =>
            /\ w.disk["second"] = "colorPNG"
            /\ w.disk[IF rival THEN "numbered" ELSE "base"] = "fabricPNG"
            /\ IF q.relink THEN
                   /\ w.materials = {"fabricCopy", "colorCopy"}
                   /\ w.slots["face"] = "fabricCopy" /\ w.slots["repeat"] = w.slots["face"]
                   /\ w.slots["lining"] = "colorCopy"
               ELSE w.slots = OriginalSlots /\ w.materials = {} /\ w.images = {}
=============================================================================
