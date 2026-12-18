"""The Light Plan layout as the config folder defines it: tests read the columns from here, never from a
hard-coded list."""

from cadence.rules.config import load_config
from tests.conftest import ROOT

LAYOUT = load_config(ROOT / "config").layout
SOURCE_COLUMNS = LAYOUT.keys
