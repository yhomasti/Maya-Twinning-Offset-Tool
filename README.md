<h1>
  Overlap Offset (v2) — Maya “Twinning” Tool
</h1>

Non-destructive timing offsets for Maya animation: shift <em>evaluation</em> time so your keys stay put.

<br>

## Demo

🎥 [Twinning Plugin Demo](media/Twinning%20Plugin%20Compressed.mp4)

## Features

* Offset “layers” + per-control member offsets (frames)
* Keys and tangents remain unchanged (no sliding keyframes)
* Preview wiring is reversible (restores original `animCurve.input` connections)
* Optional ramp gate (0→1 across Start→End) to ease into the offset
* Minimal Maya UI (workspaceControl)

## Requirements

* Maya 2026+ (Python 3)

## Setup

### Option A — Quick run (if you don't want to install anything!)

1. Clone or download this repo
2. Copy the path of this project's src folder
3. In Maya → Script Editor (Python), run:

```python
import sys
sys.path.append(*PASTE HERE*)

from twinning_offset.ui import show
show()
```

### Option B — Install (copy into Maya scripts)

Copy `src/twinning_offset/` into your Maya scripts folder so you have:

* `.../scripts/twinning_offset/__init__.py`
* `.../scripts/twinning_offset/ui.py`
* etc.

Maya scripts folder locations:

* **Windows**: `Documents/maya/<version>/scripts/`
* **macOS**: `~/Library/Preferences/Autodesk/maya/<version>/scripts/`
* **Linux**: `~/maya/<version>/scripts/`

Then run:

```python
from twinning_offset.ui import show
show()
```

## How to use

1. Click **+ New Layer**
2. Select one or more controls, then click **Add Selected**
3. Set **Start / End** frame range

   * Optional: set a **Driver** and auto-pull Start/End from its keys
4. Pick a member and set its offset (frames)

   * positive = later / lag
   * negative = earlier / lead
5. Click **Apply Preview (This Layer)**
6. Click **Remove Preview (This Layer)** to restore original curve connections

> If you change members/offsets after applying preview: Remove Preview, then Apply Preview again.

## Notes

* Demo-focused: small tool, clear outcome, easy to run
* Preview computes: `effectiveTime = time - offsetFrames * gate`
* Wires `effectiveTime` into each member control’s `animCurve.input`
* Stores original connections so removal is safe

<br>

