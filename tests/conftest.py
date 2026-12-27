"""Lädt die reinen Logikmodule, ohne Home Assistant zu starten."""

from pathlib import Path
import sys
import types

ROOT = Path(__file__).parent.parent
package = types.ModuleType("nd")
package.__path__ = [str(ROOT / "custom_components" / "network_dashboard")]
sys.modules.setdefault("nd", package)
sys.path.insert(0, str(Path(__file__).parent))
