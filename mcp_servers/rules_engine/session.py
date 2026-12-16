"""The server's state: which campaign is open, where the data lives, and how results are returned.

Tools never touch files themselves: they ask the :class:`Session` for the open
:class:`homebrew_rules.Campaign` and call its actions. :func:`respond` turns every result, or every
library error, into the same compact JSON text, so the model always sees one shape:
``{"ok": true, "summary": ..., "rolls": [...], "changes": {...}, "event": n}`` or
``{"ok": false, "error": ..., "did_you_mean": [...]}`` / ``{"ok": false, "needs_ruling": ..., "open_question": ...}``.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import traceback
from pathlib import Path
from typing import Callable

HOMEBREW_DIRECTORY = Path(__file__).resolve().parents[2]
if str(HOMEBREW_DIRECTORY / "core") not in sys.path:
    sys.path.insert(0, str(HOMEBREW_DIRECTORY / "core"))

from homebrew_rules import Campaign, InvalidAction, NotFound, RulesError, Ruleset  # noqa: E402
from homebrew_rules.ruleset import DEFAULT_DATA_DIR, DEFAULT_SETTINGS_DIR  # noqa: E402

DEFAULT_CAMPAIGNS_DIR = HOMEBREW_DIRECTORY / "campaigns"
CAMPAIGN_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class Session:
    """One open campaign at a time (a campaign folder is locked while it is open)."""

    def __init__(self, campaigns_dir: str | Path | None = None, data_dir: str | Path | None = None,
                 settings_dir: str | Path | None = None):
        self.campaigns_dir = Path(campaigns_dir) if campaigns_dir else DEFAULT_CAMPAIGNS_DIR
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.settings_dir = Path(settings_dir) if settings_dir else DEFAULT_SETTINGS_DIR
        self.campaign: Campaign | None = None
        self._rules: Ruleset | None = None

    # ---- campaigns ----
    def list_campaigns(self) -> list[str]:
        if not self.campaigns_dir.is_dir():
            return []
        return sorted(p.name for p in self.campaigns_dir.iterdir() if (p / "campaign.json").is_file())

    def folder(self, campaign_id: str) -> Path:
        cid = campaign_id.strip().lower()
        if not CAMPAIGN_ID.match(cid):
            raise InvalidAction("campaign ids use lower-case letters, digits, '-' and '_' (e.g. 'kasaa_solo')")
        return self.campaigns_dir / cid

    def open(self, campaign_id: str) -> Campaign:
        folder = self.folder(campaign_id)
        if not (folder / "campaign.json").is_file():
            raise NotFound("campaign", campaign_id, self.list_campaigns())
        if self.campaign is not None and self.campaign.folder == folder:
            return self.campaign
        self.close()
        self.campaign = Campaign(folder, self.data_dir, self.settings_dir)
        return self.campaign

    def create(self, campaign_id: str, setting: str, party: list[str], seed: int | None = None,
               name: str = "", description: str = "", scenario: str = "", goal: str = "") -> Campaign:
        folder = self.folder(campaign_id)
        if (folder / "campaign.json").exists():
            raise InvalidAction(f"campaign '{campaign_id}' already exists; open it with open_campaign")
        existed = folder.exists()
        self.close()
        try:
            self.campaign = Campaign.create(folder, folder.name, setting, party=party, seed=seed, name=name,
                                            data_dir=self.data_dir, settings_dir=self.settings_dir,
                                            description=description, scenario=scenario, goal=goal)
        except BaseException:
            if not existed:
                shutil.rmtree(folder, ignore_errors=True)
            else:
                (folder / "campaign.json").unlink(missing_ok=True)
            raise
        return self.campaign

    def require(self) -> Campaign:
        if self.campaign is None:
            raise InvalidAction("no campaign is open: call open_campaign first"
                                + (f" (available: {', '.join(self.list_campaigns())})" if self.list_campaigns() else ""))
        return self.campaign

    def ruleset(self) -> Ruleset:
        """The open campaign's rules, or the core rules when no campaign is open."""
        if self.campaign is not None:
            return self.campaign.ruleset
        if self._rules is None:
            self._rules = Ruleset(self.data_dir, settings_dir=self.settings_dir)
        return self._rules

    def close(self) -> None:
        if self.campaign is not None:
            self.campaign.close()
            self.campaign = None


SESSION = Session()


def configure(session: Session) -> None:
    """Replaces the global session (used by the entry point and by tests)."""
    global SESSION
    SESSION.close()
    SESSION = session


def current() -> Session:
    return SESSION


def respond(action: Callable[[], dict]) -> str:
    """Runs a tool body and returns its result, or the error, as compact JSON text."""
    try:
        result = action()
    except RulesError as err:
        result = err.to_dict()
        result.pop("code", None)
        for key in ("kind", "query"):
            result.pop(key, None)
        if not result.get("did_you_mean"):
            result.pop("did_you_mean", None)
    except Exception as err:  # a bug: report it instead of crashing the server
        traceback.print_exc(file=sys.stderr)
        result = {"ok": False, "error": f"internal error ({type(err).__name__}: {err}); nothing was saved"}
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def id_list(value) -> list[str] | str:
    """Accepts a list, a comma-separated string, or a group name (party, encounter, all)."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if text in ("party", "encounter", "all"):
            return text
        return [v.strip() for v in text.split(",") if v.strip()]
    return [str(v).strip() for v in value if str(v).strip()]
