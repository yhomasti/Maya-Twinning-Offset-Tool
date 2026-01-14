# Maya 2026+ (Python 3)
# Minimal UI v4: Offsets list + integer frame editing (+/-1, +/-3, reset).
# Keys stay put; evaluation time shifts by rerouting animCurve.input.

from __future__ import annotations
import maya.cmds as cmds

WC_NAME = "twinningOffsetWorkspaceControl"
WIN_TITLE = "Overlap Offset (v4)"

_UI = {
    "holder_text": None,
    "offset_int": None,
    "current_holder": None,
    "script_job_id": None,
    "group_list": None,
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
    """Robust animCurve finder: skip invalid plugs (common on constraint-heavy rigs)."""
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
    """Skip curves already time-warped by some custom setup; allow time1 or no source."""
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
    """Create/reuse an offset group for root_ctrl + descendants; returns holder name."""
    if not root_ctrl or not cmds.objExists(root_ctrl):
        cmds.warning("Select a control (transform) to create an offset group.")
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
            cmds.addAttr(holder, ln="offsetTime", at="time", keyable=True)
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
        if src_plug.startswith(f"{adder}.output"):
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
    print(f"[Overlap Offset] Group '{holder}' | Rerouted: {rerouted} | Skipped: {skipped}")
    return holder


# ----------------------------
# Offset group discovery
# ----------------------------

def _is_offset_holder(node: str) -> bool:
    return (
        node
        and cmds.objExists(node)
        and cmds.nodeType(node) == "transform"
        and node.startswith("TOG_offset_")
        and cmds.attributeQuery("offsetTime", node=node, exists=True)
    )


def _scan_offset_holders() -> list[str]:
    candidates = cmds.ls("TOG_offset_*", type="transform") or []
    holders = [n for n in candidates if _is_offset_holder(n)]
    holders.sort()
    return holders


def _get_offset_int(holder: str) -> int:
    try:
        v = float(cmds.getAttr(f"{holder}.offsetTime"))
    except Exception:
        v = 0.0
    return int(round(v))


def _format_holder_label(holder: str) -> str:
    v = _get_offset_int(holder)
    return f"{holder}   ({v:+d}f)"


def _refresh_group_list(select_holder: str | None = None):
    if not _UI["group_list"] or not cmds.control(_UI["group_list"], exists=True):
        return

    holders = _scan_offset_holders()
    labels = [_format_holder_label(h) for h in holders]

    cmds.textScrollList(_UI["group_list"], edit=True, removeAll=True)
    if labels:
        cmds.textScrollList(_UI["group_list"], edit=True, append=labels)

    target = select_holder or _UI["current_holder"]
    if target and target in holders:
        idx = holders.index(target) + 1
        cmds.textScrollList(_UI["group_list"], edit=True, selectIndexedItem=idx)


# ----------------------------
# UI logic
# ----------------------------

def _set_current_holder(holder: str | None):
    _UI["current_holder"] = holder

    if _UI["holder_text"] and cmds.control(_UI["holder_text"], exists=True):
        cmds.text(_UI["holder_text"], edit=True, label=f"Editing: {holder or '<none>'}")

    if _UI["offset_int"] and cmds.control(_UI["offset_int"], exists=True):
        if holder and cmds.objExists(f"{holder}.offsetTime"):
            cmds.intField(_UI["offset_int"], edit=True, value=_get_offset_int(holder))
        else:
            cmds.intField(_UI["offset_int"], edit=True, value=0)

    _refresh_group_list(select_holder=holder)


def _apply_offset_int(value: int):
    holder = _UI["current_holder"]
    if not holder or not _is_offset_holder(holder):
        cmds.warning("Pick an offset group from the list (or select a TOG_offset_* holder).")
        return

    v = int(value)
    try:
        cmds.setAttr(f"{holder}.offsetTime", v)
    except Exception as e:
        cmds.warning(f"Could not set offsetTime: {e}")
        return

    if _UI["offset_int"] and cmds.control(_UI["offset_int"], exists=True):
        cmds.intField(_UI["offset_int"], edit=True, value=v)

    _refresh_group_list(select_holder=holder)


def _on_offset_int_changed(*_):
    val = cmds.intField(_UI["offset_int"], query=True, value=True)
    _apply_offset_int(val)


def _nudge_offset(delta: int, *_):
    holder = _UI["current_holder"]
    if not holder or not _is_offset_holder(holder):
        cmds.warning("Pick an offset group from the list (or select a TOG_offset_* holder).")
        return
    current = _get_offset_int(holder)
    _apply_offset_int(current + int(delta))


def _on_create_clicked(*_):
    sel = cmds.ls(selection=True, type="transform") or []
    if not sel:
        cmds.warning("Select a control (transform) first.")
        return
    holder = _create_offset_group(sel[0])
    _set_current_holder(holder)


def _on_group_list_select(*_):
    if not _UI["group_list"]:
        return
    sel = cmds.textScrollList(_UI["group_list"], query=True, selectItem=True) or []
    if not sel:
        return
    holder = sel[0].split("   (", 1)[0]
    if _is_offset_holder(holder):
        _set_current_holder(holder)
        try:
            cmds.select(holder, replace=True)
        except Exception:
            pass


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

    cmds.workspaceControl(WC_NAME, label=WIN_TITLE, retain=False)

    form = cmds.formLayout(parent=WC_NAME)
    col = cmds.columnLayout(adjustableColumn=True, rowSpacing=10, parent=form)

    cmds.text(
        label="Offsets Editor: all TOG_offset_* groups live here.\n"
              "Keys stay aligned in Graph Editor; offsets shift evaluation time.",
        align="left",
    )

    cmds.button(
        label="Create Offset Group (Selection + Descendants)",
        height=40,
        command=_on_create_clicked,
    )

    cmds.separator(style="in")

    cmds.rowLayout(numberOfColumns=2, adjustableColumn=1, columnAlign2=("left", "right"))
    cmds.text(label="Offsets:", align="left")
    cmds.button(label="Refresh List", width=100, command=lambda *_: _refresh_group_list())
    cmds.setParent("..")

    _UI["group_list"] = cmds.textScrollList(
        numberOfRows=8,
        allowMultiSelection=False,
        selectCommand=_on_group_list_select,
    )

    cmds.separator(style="in")

    _UI["holder_text"] = cmds.text(label="Editing: <none>", align="left")

    # Editor row: -3 -1 [int] 0 +1 +3
    row = cmds.rowLayout(numberOfColumns=6, adjustableColumn=3)
    cmds.button(label="-3", width=50, command=lambda *_: _nudge_offset(-3))
    cmds.button(label="-1", width=50, command=lambda *_: _nudge_offset(-1))
    _UI["offset_int"] = cmds.intField(value=0, changeCommand=_on_offset_int_changed)
    cmds.button(label="0", width=50, command=lambda *_: _apply_offset_int(0))
    cmds.button(label="+1", width=50, command=lambda *_: _nudge_offset(+1))
    cmds.button(label="+3", width=50, command=lambda *_: _nudge_offset(+3))
    cmds.setParent("..")

    cmds.text(label="Offset units: frames (f). Example chain: COG 0, Waist +1, Chest +2, Head +3.", align="left")

    cmds.formLayout(
        form,
        edit=True,
        attachForm=[(col, "top", 10), (col, "left", 10), (col, "right", 10)],
    )

    _set_current_holder(None)
    _refresh_group_list()
    _install_selection_scriptjob()

    return WC_NAME
