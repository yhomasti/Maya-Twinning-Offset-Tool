# Maya 2026+ (Python 3)
# Minimal UI v2: Create offset group + auto-sync selected TOG_offset_* holder.
# + Added: Delete ALL offsets (restore animCurves, delete TOG nodes).

from __future__ import annotations
import maya.cmds as cmds

WC_NAME = "twinningOffsetWorkspaceControl"
WIN_TITLE = "Overlap Offset (v2)"

_UI = {
    "holder_text": None,
    "offset_field": None,
    "current_holder": None,
    "script_job_id": None,
}


# ----------------------------
# Core helpers
# ----------------------------

def _descendants_inclusive(root: str) -> list[str]:
    if not cmds.objExists(root):
        return []
    kids = cmds.listRelatives(root, ad=True, type="transform") or []
    kids.reverse()
    return [root] + kids


def _find_animcurves_for_nodes(nodes: list[str]) -> set[str]:
    """Find animCurve nodes driving keyable attrs on the given transforms (robust to invalid plugs)."""
    curves: set[str] = set()
    nodes = cmds.ls(nodes, type="transform") or []
    for n in nodes:
        attrs = cmds.listAttr(n, keyable=True) or []
        for a in attrs:
            plug = f"{n}.{a}"
            if not cmds.objExists(plug):
                continue
            try:
                conns = cmds.listConnections(plug, s=True, d=False, type="animCurve") or []
            except Exception:
                continue
            curves.update(conns)
    return curves


def _is_safe_time_source(src_plug: str) -> bool:
    if not src_plug:
        return True
    if "time1.outTime" in src_plug:
        return True

    node = src_plug.split(".")[0]
    seen = set()
    for _ in range(6):
        if node in seen:
            break
        seen.add(node)

        upstream = cmds.listConnections(node, s=True, d=False, plugs=True) or []
        if any("time1.outTime" in p for p in upstream):
            return True
        if not upstream:
            break
        node = upstream[0].split(".")[0]

    return False


def _create_offset_group(root_ctrl: str) -> str | None:
    if not root_ctrl or not cmds.objExists(root_ctrl):
        cmds.warning("Select a control (transform) first.")
        return None

    group_nodes = _descendants_inclusive(root_ctrl)
    curves = sorted(_find_animcurves_for_nodes(group_nodes))

    if not curves:
        cmds.warning("No animCurves found under selection. (Are those controls keyed?)")
        return None

    safe_name = root_ctrl.replace("|", "_").replace(":", "_")
    holder_name = f"TOG_offset_{safe_name}"
    adder_name = f"TOG_timeAdd_{safe_name}"

    # Holder
    if not cmds.objExists(holder_name):
        holder = cmds.spaceLocator(name=holder_name)[0]
        if not cmds.attributeQuery("offsetTime", node=holder, exists=True):
            cmds.addAttr(holder, longName="offsetTime", attributeType="time", keyable=True)
            cmds.setAttr(f"{holder}.offsetTime", 0)
    else:
        holder = holder_name

    # Adder
    if not cmds.objExists(adder_name):
        adder = cmds.createNode("addDoubleLinear", name=adder_name)
        if not cmds.isConnected("time1.outTime", f"{adder}.input1"):
            cmds.connectAttr("time1.outTime", f"{adder}.input1", force=True)
        if not cmds.isConnected(f"{holder}.offsetTime", f"{adder}.input2"):
            cmds.connectAttr(f"{holder}.offsetTime", f"{adder}.input2", force=True)
    else:
        adder = adder_name

    rerouted = 0
    skipped = 0

    for c in curves:
        input_plug = f"{c}.input"
        src = cmds.listConnections(input_plug, s=True, d=False, plugs=True) or []
        src_plug = src[0] if src else ""

        # already ours
        if src_plug and src_plug.startswith(f"{adder}.output"):
            continue

        if not _is_safe_time_source(src_plug):
            skipped += 1
            continue

        try:
            if src_plug:
                cmds.disconnectAttr(src_plug, input_plug)
            cmds.connectAttr(f"{adder}.output", input_plug, force=True)
            rerouted += 1
        except Exception as e:
            skipped += 1
            cmds.warning(f"Failed to reroute {c}: {e}")

    cmds.select(holder, replace=True)

    print(
        f"[Overlap Offset] Created group for '{root_ctrl}'. "
        f"Holder: {holder}.offsetTime | Rerouted: {rerouted} | Skipped: {skipped}"
    )
    return holder


# ----------------------------
# Cleanup
# ----------------------------

def _delete_all_offsets(*_):
    """
    Restore animCurve.input back to time1.outTime for any curves driven by TOG_timeAdd_*,
    then delete TOG_timeAdd_* nodes and TOG_offset_* holders.
    """
    adders = cmds.ls("TOG_timeAdd_*") or []
    holders = cmds.ls("TOG_offset_*", type="transform") or []

    restored = 0
    disconnected = 0

    # 1) restore animCurve inputs
    for adder in adders:
        if not cmds.objExists(f"{adder}.output"):
            continue

        driven = cmds.listConnections(f"{adder}.output", s=False, d=True, plugs=True) or []
        for dst_plug in driven:
            # We only expect animCurve*.input, but be safe
            try:
                if cmds.isConnected(f"{adder}.output", dst_plug):
                    cmds.disconnectAttr(f"{adder}.output", dst_plug)
                    disconnected += 1
            except Exception:
                continue

            # Reconnect time1.outTime to animCurve.input
            try:
                if cmds.objExists(dst_plug) and not cmds.isConnected("time1.outTime", dst_plug):
                    cmds.connectAttr("time1.outTime", dst_plug, force=True)
                    restored += 1
            except Exception:
                # Some curves may have had a more complex original input (unitConversion/timewarp).
                # We keep it simple for now; those would require storing original connections.
                continue

    # 2) delete adders and holders
    deleted_nodes = 0
    for n in adders + holders:
        if cmds.objExists(n):
            try:
                cmds.delete(n)
                deleted_nodes += 1
            except Exception:
                pass

    # reset UI state
    _set_current_holder(None)

    print(
        f"[Overlap Offset] Delete ALL: disconnected {disconnected}, restored {restored}, "
        f"deleted {deleted_nodes} nodes."
    )


# ----------------------------
# UI logic
# ----------------------------

def _is_offset_holder(node: str) -> bool:
    return (
        node
        and cmds.objExists(node)
        and cmds.nodeType(node) == "transform"
        and node.startswith("TOG_offset_")
        and cmds.attributeQuery("offsetTime", node=node, exists=True)
    )


def _set_current_holder(holder: str | None):
    _UI["current_holder"] = holder

    if _UI["holder_text"] and cmds.control(_UI["holder_text"], exists=True):
        label = holder if holder else "<none>"
        cmds.text(_UI["holder_text"], edit=True, label=f"Editing: {label}")

    if _UI["offset_field"] and cmds.control(_UI["offset_field"], exists=True):
        if holder and cmds.objExists(f"{holder}.offsetTime"):
            val = cmds.getAttr(f"{holder}.offsetTime")
            cmds.floatField(_UI["offset_field"], edit=True, value=float(val))
        else:
            cmds.floatField(_UI["offset_field"], edit=True, value=0.0)


def _apply_offset_value(value: float):
    holder = _UI["current_holder"]
    if not holder or not _is_offset_holder(holder):
        cmds.warning("Select a TOG_offset_* holder to edit its offset.")
        return
    try:
        cmds.setAttr(f"{holder}.offsetTime", float(value))
    except Exception as e:
        cmds.warning(f"Could not set offsetTime: {e}")
        return

    if _UI["offset_field"] and cmds.control(_UI["offset_field"], exists=True):
        cmds.floatField(_UI["offset_field"], edit=True, value=float(value))


def _on_offset_field_changed(*_):
    val = cmds.floatField(_UI["offset_field"], query=True, value=True)
    _apply_offset_value(val)


def _nudge_offset(delta: float, *_):
    holder = _UI["current_holder"]
    if not holder or not _is_offset_holder(holder):
        cmds.warning("Select a TOG_offset_* holder to edit its offset.")
        return
    current = float(cmds.getAttr(f"{holder}.offsetTime"))
    _apply_offset_value(current + float(delta))


def _on_create_clicked(*_):
    sel = cmds.ls(selection=True, type="transform") or []
    if not sel:
        cmds.warning("Select a control (transform) first.")
        return
    holder = _create_offset_group(sel[0])
    _set_current_holder(holder)


def _on_selection_changed():
    sel = cmds.ls(selection=True) or []
    if not sel:
        return
    node = sel[0]
    if _is_offset_holder(node) and _UI["current_holder"] != node:
        _set_current_holder(node)


def _install_selection_scriptjob():
    jid = _UI.get("script_job_id")
    if jid and cmds.scriptJob(exists=jid):
        try:
            cmds.scriptJob(kill=jid, force=True)
        except Exception:
            pass
        _UI["script_job_id"] = None

    jid = cmds.scriptJob(
        event=["SelectionChanged", _on_selection_changed],
        protected=True,
        parent=WC_NAME,
    )
    _UI["script_job_id"] = jid


# ----------------------------
# Entrypoint
# ----------------------------

def show():
    if cmds.workspaceControl(WC_NAME, exists=True):
        cmds.deleteUI(WC_NAME)

    wc = cmds.workspaceControl(WC_NAME, label=WIN_TITLE, retain=False)

    form = cmds.formLayout(parent=wc)
    col = cmds.columnLayout(adjustableColumn=True, rowSpacing=10, parent=form)

    cmds.text(
        label="Create an offset group, then select the TOG_offset_* holder to edit.\n"
              "Auto-sync is ON (no Refresh needed).",
        align="left",
    )

    cmds.button(
        label="Create Offset Group (Selection + Descendants)",
        height=40,
        command=_on_create_clicked,
    )

    # NEW: destructive cleanup button
    cmds.button(
        label="Delete ALL Offsets (Restore Curves + Remove Nodes)",
        height=28,
        backgroundColor=(0.35, 0.25, 0.25),
        command=_delete_all_offsets,
    )

    cmds.separator(style="in")

    _UI["holder_text"] = cmds.text(label="Editing: <none>", align="left")

    row = cmds.rowLayout(numberOfColumns=4, adjustableColumn=2)
    cmds.button(label="-1", width=50, command=lambda *_: _nudge_offset(-1.0))
    _UI["offset_field"] = cmds.floatField(value=0.0, precision=2, changeCommand=_on_offset_field_changed)
    cmds.button(label="+1", width=50, command=lambda *_: _nudge_offset(+1.0))
    cmds.setParent("..")

    cmds.text(
        label="Tip: Offsets are in frames. Example chain: COG 0, Waist +1, Chest +2, Head +3.",
        align="left",
    )

    cmds.formLayout(
        form,
        edit=True,
        attachForm=[(col, "top", 10), (col, "left", 10), (col, "right", 10)],
    )

    _set_current_holder(None)
    _install_selection_scriptjob()

    return wc
