"""Compatibility alias: the implementation lives in ``modules.capture_odds_policy``.

It moved out of this package because the config schema validates ``capture_min_odds`` with it, and importing
anything under ``modules.nuzlocke`` from the schema pulled in the whole package (and a circular import).
"""

import sys

from modules import capture_odds_policy as _impl

sys.modules[__name__] = _impl
