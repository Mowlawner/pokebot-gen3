"""Every ``context.campaign_*`` name used in the code is registered session state (reset with a fresh run) or explicitly not.

The failed-run reset used to clear 8 of ~36 attributes by hand, so a new run could inherit the last run's training decision, trainer
facts and preparation plan. The reset is now ``context.campaign.reset()``; this keeps its registry complete.
"""

import re
from pathlib import Path

from modules.campaign_session import LEGACY_FIELDS, NOT_SESSION_STATE, CampaignSession

NAME = re.compile(r"\bcontext\.(campaign_[a-z0-9_]+)")
GETATTR = re.compile(r"""getattr\(\s*context\s*,\s*["'](campaign_[a-z0-9_]+)["']""")


def used_names():
    names = set()
    for path in Path("modules").rglob("*.py"):
        if path.name == "campaign_session.py":
            continue
        text = path.read_text(encoding="utf-8")
        names |= set(NAME.findall(text)) | set(GETATTR.findall(text))
    return names


def test_every_campaign_context_name_is_registered_or_explicitly_not_session_state():
    unregistered = used_names() - set(LEGACY_FIELDS) - set(NOT_SESSION_STATE)
    assert (
        not unregistered
    ), f"add to modules/campaign_session.LEGACY_FIELDS (reset per run) or NOT_SESSION_STATE: {sorted(unregistered)}"


def test_the_two_lists_do_not_overlap():
    assert not set(LEGACY_FIELDS) & set(NOT_SESSION_STATE)


def test_a_reset_returns_the_training_decision_and_the_trainer_facts_to_their_defaults():
    session = CampaignSession()
    session.preparation.training_assignment = object()
    session.trainer.defeated_ids.add("trainer:x")
    session.evidence.frontier_diagnostics_key = ("k",)
    session.reset()
    assert session.preparation.training_assignment is None
    assert session.trainer.defeated_ids == set()
    assert session.evidence.frontier_diagnostics_key is None
