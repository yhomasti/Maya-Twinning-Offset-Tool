# Maya 2026+ (Python 3)
# Offset Layers - Milestone 3 (Preview Wiring)
#
# Adds:
# - Apply Preview (This Layer): time-warp evaluation of member controls' animCurves
# - Remove Preview (This Layer): restore original curve input connections + delete preview nodes
#
# Behavior:
# - Positive offset means "arrive later" (lag). Example: Start=1 End=24, offset=+1 => effectively 2..25.
#   Implemented as: effectiveTime = time - offsetFrames * gate
#
# Gate:
# - Ramp gate optional (default OFF): animCurveUU 0->1 across start..end
# - If OFF: gate is constant 1 (hard offset inside whole timeline once applied)
#
# Notes:
# - Keys do NOT move; Graph Editor remains unchanged.
# - Preview is reversible per layer.

from __future__ import annotations
import re
import maya.cmds as cmds

WC_NAME = "twinningOffsetWorkspaceControl"
WIN_TITLE = "Offset Layers (M3)"

_UI = {
    "layer_list": None,
    "name_field": None,
    "enabled_check": None,
    "start_field": None,
    "end_field": None,
    "driver_field": None,

    "member_list": None,
    "member_edit_label": None,
    "member_offset_field": None,
    "current_member": None,  # member node

    "use_ramp_check": None,
    "apply_btn": None,
    "remove_btn": None,

    "current_layer": None,   # layer node
}

LAYER_PREFIX = "TOG_LAYER_"
MEMBER_PREFIX = "TOG_MEMBER_"

PV_PREFIX = "TOG_PV_"      # all preview nodes start with this
BIND_PREFIX = "TOG_BIND_"  # binding nodes store original connections


# ----------------------------
# utilities
# ----------------------------

def _sanitize(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\s+", "_", s)
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_") or "Name"


def _as_transform_selection() -> list[str]:
    """
    Return selected transforms. If selection contains shapes, return their parent transforms.
    Unique + preserves selection order.
    """
    raw = cmds.ls(sl=True) or []
    out: list[str] = []
    for n in raw:
        try:
            nt = cmds.nodeType(n)
        except Exception:
            continue

        if nt == "transform":
            out.append(n)
        else:
            p = cmds.listRelatives(n, parent=True, type="transform") or []
            if p:
                out.append(p[0])

    return list(dict.fromkeys(out))


def _ensure_layer_attrs(node: str):
    if not cmds.attributeQuery("layerName", node=node, exists=True):
        cmds.addAttr(node, ln="layerName", dt="string")
        cmds.setAttr(f"{node}.layerName", node.replace(LAYER_PREFIX, ""), type="string")

    if not cmds.attributeQuery("enabled", node=node, exists=True):
        cmds.addAttr(node, ln="enabled", at="bool")
        cmds.setAttr(f"{node}.enabled", 1)

    if not cmds.attributeQuery("startFrame", node=node, exists=True):
        cmds.addAttr(node, ln="startFrame", at="long")
        cmds.setAttr(f"{node}.startFrame", int(cmds.currentTime(q=True)))

    if not cmds.attributeQuery("endFrame", node=node, exists=True):
        cmds.addAttr(node, ln="endFrame", at="long")
        cmds.setAttr(f"{node}.endFrame", int(cmds.currentTime(q=True)) + 12)

    # optional driver message
    if not cmds.attributeQuery("driver", node=node, exists=True):
        cmds.addAttr(node, ln="driver", at="message")

    # members message array
    if not cmds.attributeQuery("members", node=node, exists=True):
        cmds.addAttr(node, ln="members", at="message", multi=True)

    # preview bookkeeping
    if not cmds.attributeQuery("useRamp", node=node, exists=True):
        cmds.addAttr(node, ln="useRamp", at="bool")
        cmds.setAttr(f"{node}.useRamp", 0)

    if not cmds.attributeQuery("previewNodes", node=node, exists=True):
        cmds.addAttr(node, ln="previewNodes", at="message", multi=True)

    if not cmds.attributeQuery("previewBinds", node=node, exists=True):
        cmds.addAttr(node, ln="previewBinds", at="message", multi=True)


def _ensure_member_attrs(node: str):
    if not cmds.attributeQuery("offsetFrames", node=node, exists=True):
        cmds.addAttr(node, ln="offsetFrames", at="long")
        cmds.setAttr(f"{node}.offsetFrames", 0)

    if not cmds.attributeQuery("enabled", node=node, exists=True):
        cmds.addAttr(node, ln="enabled", at="bool")
        cmds.setAttr(f"{node}.enabled", 1)

    if not cmds.attributeQuery("control", node=node, exists=True):
        cmds.addAttr(node, ln="control", at="message")

    if not cmds.attributeQuery("layer", node=node, exists=True):
        cmds.addAttr(node, ln="layer", at="message")


def _layer_nodes() -> list[str]:
    nodes = cmds.ls(f"{LAYER_PREFIX}*", type="network") or []
    out = []
    for n in nodes:
        if cmds.attributeQuery("layerName", node=n, exists=True) and \
           cmds.attributeQuery("startFrame", node=n, exists=True) and \
           cmds.attributeQuery("endFrame", node=n, exists=True) and \
           cmds.attributeQuery("enabled", node=n, exists=True):
            out.append(n)
    out.sort()
    return out


def _get_layer_label(node: str) -> str:
    try:
        name = cmds.getAttr(f"{node}.layerName") or node.replace(LAYER_PREFIX, "")
    except Exception:
        name = node.replace(LAYER_PREFIX, "")
    enabled = bool(cmds.getAttr(f"{node}.enabled")) if cmds.objExists(f"{node}.enabled") else True
    s = int(cmds.getAttr(f"{node}.startFrame")) if cmds.objExists(f"{node}.startFrame") else 0
    e = int(cmds.getAttr(f"{node}.endFrame")) if cmds.objExists(f"{node}.endFrame") else 0
    flag = "✓" if enabled else "✗"
    return f"{flag} {name}    {s} → {e}"


def _member_nodes_for_layer(layer: str) -> list[str]:
    if not layer or not cmds.objExists(layer):
        return []
    if not cmds.attributeQuery("members", node=layer, exists=True):
        return []
    members = cmds.listConnections(f"{layer}.members", s=True, d=False, type="network") or []
    members = [m for m in members if m.startswith(MEMBER_PREFIX) and cmds.objExists(m)]
    members.sort()
    return members


def _member_control_name(member: str) -> str:
    if not member or not cmds.objExists(member):
        return ""
    src = cmds.listConnections(f"{member}.control", s=True, d=False) or []
    return src[0] if src else ""


def _member_label(member: str) -> str:
    ctrl = _member_control_name(member)
    try:
        off = int(cmds.getAttr(f"{member}.offsetFrames"))
    except Exception:
        off = 0
    try:
        en = bool(cmds.getAttr(f"{member}.enabled"))
    except Exception:
        en = True
    flag = "✓" if en else "✗"
    return f"{flag} {ctrl}   ({off:+d}f)"


def _refresh_layer_list(select_node: str | None = None):
    if not _UI["layer_list"] or not cmds.control(_UI["layer_list"], exists=True):
        return

    nodes = _layer_nodes()
    labels = [_get_layer_label(n) for n in nodes]

    cmds.textScrollList(_UI["layer_list"], e=True, removeAll=True)
    if labels:
        cmds.textScrollList(_UI["layer_list"], e=True, append=labels)

    target = select_node or _UI["current_layer"]
    if target and target in nodes:
        idx = nodes.index(target) + 1
        cmds.textScrollList(_UI["layer_list"], e=True, selectIndexedItem=idx)


def _refresh_member_list(select_member: str | None = None):
    if not _UI["member_list"] or not cmds.control(_UI["member_list"], exists=True):
        return

    layer = _UI["current_layer"]
    members = _member_nodes_for_layer(layer)
    labels = [_member_label(m) for m in members]

    cmds.textScrollList(_UI["member_list"], e=True, removeAll=True)
    if labels:
        cmds.textScrollList(_UI["member_list"], e=True, append=labels)

    target = select_member or _UI["current_member"]
    if target and target in members:
        idx = members.index(target) + 1
        cmds.textScrollList(_UI["member_list"], e=True, selectIndexedItem=idx)


def _selected_layer_node_from_list() -> str | None:
    if not _UI["layer_list"]:
        return None
    sel = cmds.textScrollList(_UI["layer_list"], q=True, selectIndexedItem=True) or []
    if not sel:
        return None
    idx = sel[0] - 1
    nodes = _layer_nodes()
    if 0 <= idx < len(nodes):
        return nodes[idx]
    return None


def _selected_member_node_from_list() -> str | None:
    if not _UI["member_list"]:
        return None
    sel = cmds.textScrollList(_UI["member_list"], q=True, selectIndexedItem=True) or []
    if not sel:
        return None
    idx = sel[0] - 1
    members = _member_nodes_for_layer(_UI["current_layer"])
    if 0 <= idx < len(members):
        return members[idx]
    return None


# ----------------------------
# membership connection helpers (avoid -na)
# ----------------------------

def _next_free_multi_index(node: str, attr: str) -> int:
    try:
        used = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    except Exception:
        used = []
    used_set = set(int(i) for i in used)
    i = 0
    while i in used_set:
        i += 1
    return i


def _connect_message_next(node: str, attr: str, src_plug: str):
    idx = _next_free_multi_index(node, attr)
    cmds.connectAttr(src_plug, f"{node}.{attr}[{idx}]", force=True)


# ----------------------------
# animCurve discovery (control-only)
# ----------------------------

def _find_animcurves_for_control(ctrl: str) -> set[str]:
    """
    Find animCurves driving keyable attrs on this transform.
    Robust to rigs that report invalid plugs.
    """
    curves: set[str] = set()
    if not ctrl or not cmds.objExists(ctrl):
        return curves

    if cmds.nodeType(ctrl) != "transform":
        return curves

    attrs = cmds.listAttr(ctrl, keyable=True) or []
    for a in attrs:
        plug = f"{ctrl}.{a}"
        if not cmds.objExists(plug):
            continue
        try:
            conns = cmds.listConnections(plug, s=True, d=False, type="animCurve") or []
        except Exception:
            continue
        for c in conns:
            if cmds.objExists(c) and cmds.attributeQuery("input", node=c, exists=True):
                curves.add(c)
    return curves


# ----------------------------
# preview wiring + restore
# ----------------------------

def _pv_layer_safe(layer: str) -> str:
    # stable safe id per layer node
    return _sanitize(layer)


def _pv_gate_node_name(layer: str) -> str:
    return f"{PV_PREFIX}gate_{_pv_layer_safe(layer)}"


def _pv_bind_name(layer: str, curve: str) -> str:
    # keep it shorter to avoid name-length issues
    return f"{BIND_PREFIX}{_pv_layer_safe(layer)}_{_sanitize(curve)[:40]}"


def _ensure_bind_node(layer: str, curve: str, orig_src_plug: str | None) -> str:
    """
    Create or reuse a bind node that stores original curve.input source plug.
    """
    bname = _pv_bind_name(layer, curve)
    if not cmds.objExists(bname):
        b = cmds.createNode("network", name=bname)
        if not cmds.attributeQuery("curve", node=b, exists=True):
            cmds.addAttr(b, ln="curve", at="message")
        if not cmds.attributeQuery("origSrc", node=b, exists=True):
            cmds.addAttr(b, ln="origSrc", dt="string")
        if not cmds.attributeQuery("hadSrc", node=b, exists=True):
            cmds.addAttr(b, ln="hadSrc", at="bool")
        try:
            cmds.connectAttr(f"{curve}.message", f"{b}.curve", force=True)
        except Exception:
            pass
        # register bind under layer
        try:
            _connect_message_next(layer, "previewBinds", f"{b}.message")
        except Exception:
            pass
    else:
        b = bname

    had = bool(orig_src_plug)
    try:
        cmds.setAttr(f"{b}.hadSrc", 1 if had else 0)
    except Exception:
        pass
    try:
        cmds.setAttr(f"{b}.origSrc", orig_src_plug or "", type="string")
    except Exception:
        pass
    return b


def _list_layer_preview_nodes(layer: str) -> list[str]:
    # best effort: use stored previewNodes connections
    if not layer or not cmds.objExists(layer):
        return []
    nodes = cmds.listConnections(f"{layer}.previewNodes", s=True, d=False) or []
    return [n for n in nodes if cmds.objExists(n)]


def _list_layer_bind_nodes(layer: str) -> list[str]:
    if not layer or not cmds.objExists(layer):
        return []
    nodes = cmds.listConnections(f"{layer}.previewBinds", s=True, d=False, type="network") or []
    return [n for n in nodes if cmds.objExists(n)]


def _clear_layer_message_array(layer: str, attr: str):
    # disconnect all message connections on layer.attr[*]
    plugs = cmds.listConnections(f"{layer}.{attr}", s=True, d=False, plugs=True) or []
    for p in plugs:
        try:
            cmds.disconnectAttr(p, f"{layer}.{attr}")
        except Exception:
            # if that fails because it's multi, disconnect by exact destination
            try:
                dsts = cmds.listConnections(p, s=False, d=True, plugs=True) or []
                for d in dsts:
                    if d.startswith(f"{layer}.{attr}["):
                        cmds.disconnectAttr(p, d)
            except Exception:
                pass


def _remove_preview_for_layer(layer: str):
    """
    Restore original animCurve.input connections for this layer, then delete preview nodes + bind nodes.
    """
    if not layer or not cmds.objExists(layer):
        return

    # restore curve inputs
    for b in _list_layer_bind_nodes(layer):
        curve = (cmds.listConnections(f"{b}.curve", s=True, d=False) or [None])[0]
        if not curve or not cmds.objExists(curve):
            continue

        orig = ""
        had = False
        try:
            orig = cmds.getAttr(f"{b}.origSrc") or ""
            had = bool(cmds.getAttr(f"{b}.hadSrc"))
        except Exception:
            pass

        input_plug = f"{curve}.input"

        # disconnect whatever is currently driving curve.input
        cur_srcs = cmds.listConnections(input_plug, s=True, d=False, plugs=True) or []
        for src in cur_srcs:
            try:
                cmds.disconnectAttr(src, input_plug)
            except Exception:
                pass

        # restore original if there was one
        if had and orig and cmds.objExists(orig):
            try:
                cmds.connectAttr(orig, input_plug, force=True)
            except Exception:
                pass
        else:
            # no original connection: leave unconnected (rare)
            pass

    # delete preview nodes (gate + per-member nodes)
    pv_nodes = _list_layer_preview_nodes(layer)
    # also delete any nodes matching our prefix for safety (in case message array got out of sync)
    safe = _pv_layer_safe(layer)
    pv_nodes += (cmds.ls(f"{PV_PREFIX}*{safe}*", type="dependency") or [])
    pv_nodes = list(dict.fromkeys([n for n in pv_nodes if cmds.objExists(n)]))
    if pv_nodes:
        try:
            cmds.delete(pv_nodes)
        except Exception:
            # delete individually if batch fails
            for n in pv_nodes:
                try:
                    cmds.delete(n)
                except Exception:
                    pass

    # delete bind nodes
    bind_nodes = _list_layer_bind_nodes(layer)
    bind_nodes += (cmds.ls(f"{BIND_PREFIX}{safe}*", type="network") or [])
    bind_nodes = list(dict.fromkeys([n for n in bind_nodes if cmds.objExists(n)]))
    if bind_nodes:
        try:
            cmds.delete(bind_nodes)
        except Exception:
            for n in bind_nodes:
                try:
                    cmds.delete(n)
                except Exception:
                    pass

    # clear stored message arrays
    _clear_layer_message_array(layer, "previewNodes")
    _clear_layer_message_array(layer, "previewBinds")


def _build_gate_for_layer(layer: str, use_ramp: bool) -> tuple[str | None, str]:
    """
    Return (gateNode, gateOutPlug). If not using ramp, gateOutPlug is a constant (no node).
    If using ramp, create an animCurveUU gate with keys at start(0) and end(1), linear.
    """
    if not use_ramp:
        # no node; we treat gate as constant 1.0 by returning empty node and special plug token
        return None, "__CONST_ONE__"

    gate = _pv_gate_node_name(layer)
    if cmds.objExists(gate):
        try:
            cmds.delete(gate)
        except Exception:
            pass

    gate = cmds.createNode("animCurveUU", name=gate)

    start = int(cmds.getAttr(f"{layer}.startFrame"))
    end = int(cmds.getAttr(f"{layer}.endFrame"))
    if end == start:
        end = start + 1

    # drive by time
    cmds.connectAttr("time1.outTime", f"{gate}.input", force=True)

    # keys: (start,0) -> (end,1)
    cmds.setKeyframe(gate, float=start, value=0.0)
    cmds.setKeyframe(gate, float=end, value=1.0)

    # make linear ramp
    try:
        cmds.keyTangent(gate, itt="linear", ott="linear")
    except Exception:
        pass

    # pre and post infinity constant (holds first/last key values: 0 before, 1 after)
    try:
        cmds.setInfinity(gate, pri="constant", poi="constant")
    except Exception:
        pass

    # register as preview node
    try:
        _connect_message_next(layer, "previewNodes", f"{gate}.message")
    except Exception:
        pass

    return gate, f"{gate}.output"


def _apply_preview_for_layer(layer: str):
    """
    Apply preview wiring:
    effectiveTime = time - offsetFrames * gate
    and connect effectiveTime to animCurve.input for each member control's animCurves.
    """
    if not layer or not cmds.objExists(layer):
        cmds.warning("Select a layer first.")
        return

    # clean any existing preview to avoid stacking
    _remove_preview_for_layer(layer)

    # do not apply if layer disabled (still allow; but warn)
    layer_enabled = bool(cmds.getAttr(f"{layer}.enabled")) if cmds.objExists(f"{layer}.enabled") else True
    if not layer_enabled:
        cmds.warning("Layer is disabled. Preview will wire, but effect may be unexpected. (You can enable it.)")

    use_ramp = bool(cmds.getAttr(f"{layer}.useRamp")) if cmds.objExists(f"{layer}.useRamp") else False
    _, gate_out = _build_gate_for_layer(layer, use_ramp)

    members = _member_nodes_for_layer(layer)
    if not members:
        cmds.warning("This layer has no members. Add controls first.")
        return

    total_curves = 0
    total_rerouted = 0

    for m in members:
        # skip disabled members
        try:
            if not bool(cmds.getAttr(f"{m}.enabled")):
                continue
        except Exception:
            pass

        ctrl = _member_control_name(m)
        if not ctrl or not cmds.objExists(ctrl):
            continue

        curves = sorted(_find_animcurves_for_control(ctrl))
        if not curves:
            continue

        # per-member nodes
        safe_m = _sanitize(m)
        node_neg = f"{PV_PREFIX}neg_{safe_m}"
        node_gate = f"{PV_PREFIX}gateMul_{safe_m}"
        node_add = f"{PV_PREFIX}add_{safe_m}"

        # create nodes
        neg = cmds.createNode("multiplyDivide", name=node_neg)
        cmds.setAttr(f"{neg}.operation", 1)  # multiply
        # offsetFrames * -1
        cmds.connectAttr(f"{m}.offsetFrames", f"{neg}.input1X", force=True)
        cmds.setAttr(f"{neg}.input2X", -1.0)

        if gate_out == "__CONST_ONE__":
            # no ramp, gate=1
            # we'll feed neg.outputX directly into add.input2
            gate_mul = None
            offset_plug = f"{neg}.outputX"
        else:
            gate_mul = cmds.createNode("multiplyDivide", name=node_gate)
            cmds.setAttr(f"{gate_mul}.operation", 1)
            cmds.connectAttr(f"{neg}.outputX", f"{gate_mul}.input1X", force=True)
            cmds.connectAttr(gate_out, f"{gate_mul}.input2X", force=True)
            offset_plug = f"{gate_mul}.outputX"

        add = cmds.createNode("addDoubleLinear", name=node_add)
        cmds.connectAttr("time1.outTime", f"{add}.input1", force=True)
        cmds.connectAttr(offset_plug, f"{add}.input2", force=True)

        # register preview nodes for cleanup
        try: _connect_message_next(layer, "previewNodes", f"{neg}.message")
        except Exception: pass
        if gate_mul:
            try: _connect_message_next(layer, "previewNodes", f"{gate_mul}.message")
            except Exception: pass
        try: _connect_message_next(layer, "previewNodes", f"{add}.message")
        except Exception: pass

        # reroute each curve
        for c in curves:
            total_curves += 1
            input_plug = f"{c}.input"

            # record original source
            src = cmds.listConnections(input_plug, s=True, d=False, plugs=True) or []
            src_plug = src[0] if src else ""
            _ensure_bind_node(layer, c, src_plug if src_plug else None)

            # disconnect original
            if src_plug:
                try:
                    cmds.disconnectAttr(src_plug, input_plug)
                except Exception:
                    pass

            # connect our effective time
            try:
                cmds.connectAttr(f"{add}.output", input_plug, force=True)
                total_rerouted += 1
            except Exception as e:
                cmds.warning(f"Failed to connect preview time to {c}.input: {e}")

    print(f"[Offset Layers] Preview applied for {layer} | curves found={total_curves} rerouted={total_rerouted} useRamp={use_ramp}")


# ----------------------------
# layer selection + UI binding
# ----------------------------

def _set_current_layer(node: str | None):
    _UI["current_layer"] = node
    _UI["current_member"] = None

    # layer fields
    if _UI["name_field"] and cmds.control(_UI["name_field"], exists=True):
        val = ""
        if node and cmds.objExists(f"{node}.layerName"):
            val = cmds.getAttr(f"{node}.layerName") or ""
        cmds.textField(_UI["name_field"], e=True, text=val)

    if _UI["enabled_check"] and cmds.control(_UI["enabled_check"], exists=True):
        v = False
        if node and cmds.objExists(f"{node}.enabled"):
            v = bool(cmds.getAttr(f"{node}.enabled"))
        cmds.checkBox(_UI["enabled_check"], e=True, value=v)

    if _UI["start_field"] and cmds.control(_UI["start_field"], exists=True):
        v = 0
        if node and cmds.objExists(f"{node}.startFrame"):
            v = int(cmds.getAttr(f"{node}.startFrame"))
        cmds.intField(_UI["start_field"], e=True, value=v)

    if _UI["end_field"] and cmds.control(_UI["end_field"], exists=True):
        v = 0
        if node and cmds.objExists(f"{node}.endFrame"):
            v = int(cmds.getAttr(f"{node}.endFrame"))
        cmds.intField(_UI["end_field"], e=True, value=v)

    if _UI["driver_field"] and cmds.control(_UI["driver_field"], exists=True):
        text = ""
        if node and cmds.objExists(f"{node}.driver"):
            src = cmds.listConnections(f"{node}.driver", s=True, d=False) or []
            if src:
                text = src[0]
        cmds.textField(_UI["driver_field"], e=True, text=text)

    if _UI["use_ramp_check"] and cmds.control(_UI["use_ramp_check"], exists=True):
        v = False
        if node and cmds.objExists(f"{node}.useRamp"):
            v = bool(cmds.getAttr(f"{node}.useRamp"))
        cmds.checkBox(_UI["use_ramp_check"], e=True, value=v)

    # member editor
    if _UI["member_edit_label"] and cmds.control(_UI["member_edit_label"], exists=True):
        cmds.text(_UI["member_edit_label"], e=True, label="Member: <none>")
    if _UI["member_offset_field"] and cmds.control(_UI["member_offset_field"], exists=True):
        cmds.intField(_UI["member_offset_field"], e=True, value=0)

    _refresh_layer_list(select_node=node)
    _refresh_member_list()


def _set_current_member(member: str | None):
    _UI["current_member"] = member

    if _UI["member_edit_label"] and cmds.control(_UI["member_edit_label"], exists=True):
        if member and cmds.objExists(member):
            ctrl = _member_control_name(member)
            cmds.text(_UI["member_edit_label"], e=True, label=f"Member: {ctrl}")
        else:
            cmds.text(_UI["member_edit_label"], e=True, label="Member: <none>")

    if _UI["member_offset_field"] and cmds.control(_UI["member_offset_field"], exists=True):
        v = 0
        if member and cmds.objExists(f"{member}.offsetFrames"):
            v = int(cmds.getAttr(f"{member}.offsetFrames"))
        cmds.intField(_UI["member_offset_field"], e=True, value=v)

    _refresh_member_list(select_member=member)


# ----------------------------
# layer actions
# ----------------------------

def _new_layer(*_):
    existing_names = set()
    for n in _layer_nodes():
        try:
            existing_names.add(cmds.getAttr(f"{n}.layerName"))
        except Exception:
            pass

    base = "PoseLayer"
    i = 1
    while f"{base}{i}" in existing_names:
        i += 1
    layer_name = f"{base}{i}"

    safe = _sanitize(layer_name)
    node_name = f"{LAYER_PREFIX}{safe}"
    if cmds.objExists(node_name):
        k = 2
        while cmds.objExists(f"{node_name}_{k}"):
            k += 1
        node_name = f"{node_name}_{k}"

    node = cmds.createNode("network", name=node_name)
    _ensure_layer_attrs(node)

    cmds.setAttr(f"{node}.layerName", layer_name, type="string")
    t = int(cmds.currentTime(q=True))
    cmds.setAttr(f"{node}.startFrame", t)
    cmds.setAttr(f"{node}.endFrame", t + 12)
    cmds.setAttr(f"{node}.enabled", 1)
    cmds.setAttr(f"{node}.useRamp", 0)

    _set_current_layer(node)


def _delete_layer(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        cmds.warning("No layer selected.")
        return

    # remove preview wiring first (restores curves)
    _remove_preview_for_layer(node)

    # delete members connected to this layer
    for m in _member_nodes_for_layer(node):
        if cmds.objExists(m):
            try:
                cmds.delete(m)
            except Exception:
                pass

    try:
        cmds.delete(node)
    except Exception as e:
        cmds.warning(f"Could not delete layer: {e}")
        return

    _set_current_layer(None)
    _refresh_layer_list()
    _refresh_member_list()


def _on_layer_list_clicked(*_):
    node = _selected_layer_node_from_list()
    _set_current_layer(node)


def _apply_name_from_ui(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    text = cmds.textField(_UI["name_field"], q=True, text=True).strip()
    if not text:
        return
    cmds.setAttr(f"{node}.layerName", text, type="string")
    _refresh_layer_list(select_node=node)


def _toggle_enabled_from_ui(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    v = bool(cmds.checkBox(_UI["enabled_check"], q=True, value=True))
    cmds.setAttr(f"{node}.enabled", 1 if v else 0)
    _refresh_layer_list(select_node=node)


def _set_start_from_ui(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    v = int(cmds.intField(_UI["start_field"], q=True, value=True))
    cmds.setAttr(f"{node}.startFrame", v)
    _refresh_layer_list(select_node=node)


def _set_end_from_ui(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    v = int(cmds.intField(_UI["end_field"], q=True, value=True))
    cmds.setAttr(f"{node}.endFrame", v)
    _refresh_layer_list(select_node=node)


def _set_start_to_current(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    t = int(cmds.currentTime(q=True))
    cmds.setAttr(f"{node}.startFrame", t)
    cmds.intField(_UI["start_field"], e=True, value=t)
    _refresh_layer_list(select_node=node)


def _set_end_to_current(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    t = int(cmds.currentTime(q=True))
    cmds.setAttr(f"{node}.endFrame", t)
    cmds.intField(_UI["end_field"], e=True, value=t)
    _refresh_layer_list(select_node=node)


def _use_selected_as_driver(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        cmds.warning("No layer selected.")
        return
    sel = _as_transform_selection()
    if not sel:
        cmds.warning("Select a driver control (transform) first.")
        return
    driver = sel[0]

    try:
        existing = cmds.listConnections(f"{node}.driver", s=True, d=False, plugs=True) or []
        for src_plug in existing:
            try:
                cmds.disconnectAttr(src_plug, f"{node}.driver")
            except Exception:
                pass
        cmds.connectAttr(f"{driver}.message", f"{node}.driver", force=True)
    except Exception as e:
        cmds.warning(f"Could not set driver: {e}")
        return

    cmds.textField(_UI["driver_field"], e=True, text=driver)


def _auto_start_end_from_driver_keys(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        cmds.warning("No layer selected.")
        return

    driver = ""
    src = cmds.listConnections(f"{node}.driver", s=True, d=False) or []
    if src:
        driver = src[0]
    if not driver:
        driver = cmds.textField(_UI["driver_field"], q=True, text=True).strip()

    if not driver or not cmds.objExists(driver):
        cmds.warning("Set a valid Driver first (use 'Use Selected as Driver').")
        return

    t = float(cmds.currentTime(q=True))
    try:
        key_times = cmds.keyframe(driver, q=True, tc=True) or []
    except Exception:
        key_times = []

    if not key_times:
        start = int(round(t))
        end = start + 12
    else:
        key_times = sorted(set(float(x) for x in key_times))
        prev_keys = [k for k in key_times if k <= t + 1e-6]
        start = int(round(prev_keys[-1])) if prev_keys else int(round(t))

        next_strict = [k for k in key_times if k > t + 1e-6]
        if next_strict:
            end = int(round(next_strict[0]))
        else:
            next_keys = [k for k in key_times if k >= t - 1e-6]
            end = int(round(next_keys[0])) if next_keys else start + 12

        if end == start:
            end = start + 12

    cmds.setAttr(f"{node}.startFrame", start)
    cmds.setAttr(f"{node}.endFrame", end)
    cmds.intField(_UI["start_field"], e=True, value=start)
    cmds.intField(_UI["end_field"], e=True, value=end)

    _refresh_layer_list(select_node=node)


def _toggle_use_ramp_from_ui(*_):
    node = _UI["current_layer"]
    if not node or not cmds.objExists(node):
        return
    v = bool(cmds.checkBox(_UI["use_ramp_check"], q=True, value=True))
    cmds.setAttr(f"{node}.useRamp", 1 if v else 0)


def _apply_preview_clicked(*_):
    layer = _UI["current_layer"]
    if not layer or not cmds.objExists(layer):
        cmds.warning("Select a layer first.")
        return
    _apply_preview_for_layer(layer)


def _remove_preview_clicked(*_):
    layer = _UI["current_layer"]
    if not layer or not cmds.objExists(layer):
        cmds.warning("Select a layer first.")
        return
    _remove_preview_for_layer(layer)
    print(f"[Offset Layers] Preview removed for {layer}")


# ----------------------------
# member actions (control-only)
# ----------------------------

def _find_member_for_control(layer: str, ctrl: str) -> str | None:
    for m in _member_nodes_for_layer(layer):
        if _member_control_name(m) == ctrl:
            return m
    return None


def _add_selected_members(*_):
    layer = _UI["current_layer"]
    if not layer or not cmds.objExists(layer):
        cmds.warning("Select a layer first.")
        return

    sel = _as_transform_selection()
    if not sel:
        cmds.warning("Select one or more controls to add.")
        return

    added = 0
    failed = 0
    skipped = 0

    for ctrl in sel:
        if _find_member_for_control(layer, ctrl):
            skipped += 1
            continue

        layer_short = _sanitize(cmds.getAttr(f"{layer}.layerName") or layer.replace(LAYER_PREFIX, ""))
        ctrl_short = _sanitize(ctrl)

        member_name = f"{MEMBER_PREFIX}{layer_short}_{ctrl_short}"
        if cmds.objExists(member_name):
            k = 2
            while cmds.objExists(f"{member_name}_{k}"):
                k += 1
            member_name = f"{member_name}_{k}"

        m = cmds.createNode("network", name=member_name)
        _ensure_member_attrs(m)

        try:
            _connect_message_next(layer, "members", f"{m}.message")
            cmds.connectAttr(f"{layer}.message", f"{m}.layer", force=True)
            cmds.connectAttr(f"{ctrl}.message", f"{m}.control", force=True)
        except Exception as e:
            failed += 1
            cmds.warning(f"Could not connect member '{m}': {e}")
            try:
                cmds.delete(m)
            except Exception:
                pass
            continue

        cmds.setAttr(f"{m}.offsetFrames", 0)
        cmds.setAttr(f"{m}.enabled", 1)
        added += 1

    _refresh_member_list()

    if added == 0:
        if skipped > 0 and failed == 0:
            cmds.warning("No new members added (already present).")
        else:
            cmds.warning("No new members added (already present and/or failed to connect).")

    print(f"[Offset Layers] Add Members: added={added}, skipped={skipped}, failed={failed}")


def _remove_selected_members(*_):
    layer = _UI["current_layer"]
    if not layer or not cmds.objExists(layer):
        cmds.warning("Select a layer first.")
        return

    member = _selected_member_node_from_list()
    if not member:
        cmds.warning("Select a member in the Members list to remove.")
        return

    # If preview is applied, removing member won't auto-restore its curves in this simple M3.
    # Recommendation: Remove Preview first, then remove member, then Apply Preview again.
    try:
        cmds.delete(member)
    except Exception as e:
        cmds.warning(f"Could not remove member: {e}")
        return

    _set_current_member(None)
    _refresh_member_list()


def _on_member_list_clicked(*_):
    member = _selected_member_node_from_list()
    _set_current_member(member)


def _select_member_control_in_scene(*_):
    member = _UI["current_member"]
    if not member or not cmds.objExists(member):
        cmds.warning("No member selected.")
        return
    ctrl = _member_control_name(member)
    if ctrl and cmds.objExists(ctrl):
        cmds.select(ctrl, r=True)
    else:
        cmds.warning("Member control no longer exists.")


def _apply_member_offset_from_ui(*_):
    member = _UI["current_member"]
    if not member or not cmds.objExists(member):
        return
    v = int(cmds.intField(_UI["member_offset_field"], q=True, value=True))
    cmds.setAttr(f"{member}.offsetFrames", v)
    _refresh_member_list(select_member=member)


def _nudge_member_offset(delta: int, *_):
    member = _UI["current_member"]
    if not member or not cmds.objExists(member):
        cmds.warning("Select a member first.")
        return
    cur = int(cmds.getAttr(f"{member}.offsetFrames")) if cmds.objExists(f"{member}.offsetFrames") else 0
    newv = cur + int(delta)
    cmds.setAttr(f"{member}.offsetFrames", newv)
    cmds.intField(_UI["member_offset_field"], e=True, value=newv)
    _refresh_member_list(select_member=member)


def _reset_member_offset(*_):
    member = _UI["current_member"]
    if not member or not cmds.objExists(member):
        cmds.warning("Select a member first.")
        return
    cmds.setAttr(f"{member}.offsetFrames", 0)
    cmds.intField(_UI["member_offset_field"], e=True, value=0)
    _refresh_member_list(select_member=member)


# ----------------------------
# UI entrypoint
# ----------------------------

def show():
    if cmds.workspaceControl(WC_NAME, exists=True):
        cmds.deleteUI(WC_NAME)

    cmds.workspaceControl(WC_NAME, label=WIN_TITLE, retain=False)

    form = cmds.formLayout(parent=WC_NAME)

    root = cmds.rowLayout(
        parent=form,
        numberOfColumns=2,
        adjustableColumn=2,
        columnAttach=[(1, "both", 6), (2, "both", 6)]
    )

    # ---- Left: Layers list ----
    left = cmds.columnLayout(parent=root, adjustableColumn=True, rowSpacing=8)
    cmds.text(label="Offset Layers", align="left")

    btn_row = cmds.rowLayout(parent=left, numberOfColumns=2, adjustableColumn=2)
    cmds.button(label="+ New Layer", height=28, command=_new_layer)
    cmds.button(label="Delete Layer", height=28, command=_delete_layer)
    cmds.setParent(left)

    _UI["layer_list"] = cmds.textScrollList(
        parent=left,
        numberOfRows=8,
        allowMultiSelection=False,
        selectCommand=_on_layer_list_clicked,
    )
    cmds.button(label="Refresh Layers", parent=left, height=24, command=lambda *_: _refresh_layer_list())

    cmds.separator(parent=left, style="in")

    # ---- Members (left bottom) ----
    cmds.text(parent=left, label="Members (control-only)", align="left")

    mbtn = cmds.rowLayout(parent=left, numberOfColumns=2, adjustableColumn=2)
    cmds.button(label="Add Selected", height=26, command=_add_selected_members)
    cmds.button(label="Remove Selected", height=26, command=_remove_selected_members)
    cmds.setParent(left)

    _UI["member_list"] = cmds.textScrollList(
        parent=left,
        numberOfRows=10,
        allowMultiSelection=False,
        selectCommand=_on_member_list_clicked,
    )

    cmds.button(label="Select Member Control", parent=left, height=24, command=_select_member_control_in_scene)

    # ---- Right: Layer editor ----
    right = cmds.columnLayout(parent=root, adjustableColumn=True, rowSpacing=8)
    cmds.text(label="Layer Settings", align="left")

    _UI["name_field"] = cmds.textField(placeholderText="Layer name", changeCommand=_apply_name_from_ui)
    _UI["enabled_check"] = cmds.checkBox(label="Enabled", value=True, changeCommand=_toggle_enabled_from_ui)

    se = cmds.rowLayout(parent=right, numberOfColumns=4, adjustableColumn=2)
    cmds.text(label="Start")
    _UI["start_field"] = cmds.intField(value=0, changeCommand=_set_start_from_ui)
    cmds.text(label="End")
    _UI["end_field"] = cmds.intField(value=0, changeCommand=_set_end_from_ui)
    cmds.setParent(right)

    se_btns = cmds.rowLayout(parent=right, numberOfColumns=2, adjustableColumn=2)
    cmds.button(label="Set Start = Current Frame", command=_set_start_to_current, height=26)
    cmds.button(label="Set End = Current Frame", command=_set_end_to_current, height=26)
    cmds.setParent(right)

    cmds.separator(style="in", parent=right)

    cmds.text(label="Driver (optional, for auto Start/End)", align="left", parent=right)
    _UI["driver_field"] = cmds.textField(parent=right, placeholderText="Driver control name (or use button below)")

    drv_btns = cmds.rowLayout(parent=right, numberOfColumns=2, adjustableColumn=2)
    cmds.button(label="Use Selected as Driver", command=_use_selected_as_driver, height=26)
    cmds.button(label="Auto Start/End from Driver Keys", command=_auto_start_end_from_driver_keys, height=26)
    cmds.setParent(right)

    cmds.separator(style="in", parent=right)

    # ---- Preview controls ----
    cmds.text(label="Preview (wires animCurves, keys stay put)", align="left", parent=right)
    _UI["use_ramp_check"] = cmds.checkBox(label="Use Ramp Gate (0→1 across Start→End)", value=False, changeCommand=_toggle_use_ramp_from_ui)

    pv_btns = cmds.rowLayout(parent=right, numberOfColumns=2, adjustableColumn=2)
    _UI["apply_btn"] = cmds.button(label="Apply Preview (This Layer)", height=30, command=_apply_preview_clicked)
    _UI["remove_btn"] = cmds.button(label="Remove Preview (This Layer)", height=30, command=_remove_preview_clicked)
    cmds.setParent(right)

    cmds.separator(style="in", parent=right)

    # ---- Member offset editor ----
    cmds.text(label="Member Offset Editor", align="left", parent=right)
    _UI["member_edit_label"] = cmds.text(label="Member: <none>", align="left", parent=right)

    edit_row = cmds.rowLayout(parent=right, numberOfColumns=6, adjustableColumn=3)
    cmds.button(label="-3", width=50, command=lambda *_: _nudge_member_offset(-3))
    cmds.button(label="-1", width=50, command=lambda *_: _nudge_member_offset(-1))
    _UI["member_offset_field"] = cmds.intField(value=0, changeCommand=_apply_member_offset_from_ui)
    cmds.button(label="0", width=50, command=_reset_member_offset)
    cmds.button(label="+1", width=50, command=lambda *_: _nudge_member_offset(+1))
    cmds.button(label="+3", width=50, command=lambda *_: _nudge_member_offset(+3))
    cmds.setParent(right)

    cmds.text(
        parent=right,
        label=(
            "M3 Notes:\n"
            "- Apply Preview rewires animCurve.input for member controls.\n"
            "- Positive offset delays (arrives later): effectiveTime = time - offset.\n"
            "- Remove Preview restores original connections + deletes preview nodes.\n"
            "- If you edit members/offsets after applying, Remove + Apply again."
        ),
        align="left",
    )

    cmds.formLayout(
        form,
        e=True,
        attachForm=[(root, "top", 10), (root, "left", 10), (root, "right", 10), (root, "bottom", 10)]
    )

    # init / upgrade old layers
    for n in _layer_nodes():
        _ensure_layer_attrs(n)

    _refresh_layer_list()
    _set_current_layer(None)

    return WC_NAME
