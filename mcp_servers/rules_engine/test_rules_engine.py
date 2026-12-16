"""Tests for the rules_engine tools, called directly (no MCP transport needed)."""
import json
from pathlib import Path

import pytest

import author_tools as A
import play_tools as P
import session

HOMEBREW = Path(__file__).resolve().parents[2]
FIXTURE_SETTINGS = HOMEBREW / "core" / "tests" / "fixtures" / "settings"
RESULT_BUDGET_TOKENS = 500
BRIEF_BUDGET_TOKENS = 1500  # open_campaign: the session brief (about 1,200 tokens) plus the party's state
SCHEMA_BUDGET_TOKENS = 2000


def tokens(text: str) -> int:
    """Rough token count (about 3.5 characters per token for JSON and English); no model needed."""
    return int(len(text) / 3.5) + 1


def call(fn, *args, **kwargs) -> dict:
    text = fn(*args, **kwargs)
    budget = BRIEF_BUDGET_TOKENS if fn is P.open_campaign else RESULT_BUDGET_TOKENS
    assert tokens(text) <= budget, f"{fn.__name__} result over budget: {text[:200]}..."
    return json.loads(text)


@pytest.fixture
def s(tmp_path):
    sess = session.Session(tmp_path / "campaigns")
    session.configure(sess)
    yield sess
    sess.close()


@pytest.fixture
def camp(s):
    r = call(A.new_campaign, "test_run", "Elerin", ["kasaa"], "A test campaign.", "The party wakes up at a crossroads.", seed=11, year=1200, month=1, day=1)
    assert r["ok"], r
    return s.campaign


def test_open_campaign_lists_and_opens(s, camp):
    s.close()
    r = call(P.open_campaign)
    assert r["campaigns"] == ["test_run"]
    r = call(P.open_campaign, "test_run")
    assert r["ok"] and r["setting"] == "Elerin" and r["party"] == ["kasaa"] and "Kasaa" in r["summary"]
    assert r["description"] == "A test campaign." and r["scenario"].startswith("The party wakes up")
    assert "time" in r
    assert call(P.open_campaign, "../etc")["ok"] is False
    assert "did you mean" in call(P.open_campaign, "test_rum")["error"]


def test_tools_need_an_open_campaign(s):
    r = call(P.get_state)
    assert not r["ok"] and "open_campaign" in r["error"]
    assert call(P.lookup, "item", "dagger")["damage"] == "1d4"  # lookups work without a campaign


def test_full_fight_bandit_vs_kasaa(camp):
    assert call(A.instantiate_template, "bandit")["ok"]
    r = call(P.encounter, "start", ["kasaa", "bandit#1"])
    assert r["ok"] and "Initiative" in r["summary"] and len(r["rolls"]) >= 2
    order = camp.encounter.order()
    hp = {cid: camp.creature(cid).state.hp for cid in order}
    for _ in range(40):
        actor = camp.encounter.current
        target = "bandit#1" if actor == "kasaa" else "kasaa"
        r = call(P.attack, actor, target)
        assert r["ok"], r
        new_hp = camp.creature(target).state.hp
        if "hits" in r["summary"]:
            assert new_hp < hp[target]
            damage = hp[target] - new_hp
            assert sum(roll["total"] for roll in r["rolls"][1:]) == damage
        else:
            assert new_hp == hp[target]
        hp[target] = new_hp
        if new_hp <= 0:
            break
        assert call(P.encounter, "next")["ok"]
    else:
        pytest.fail("nobody went down in 40 turns")
    downed = target
    state = call(P.get_state, "encounter")
    assert "dying" in state["summary"] or "dead" in state["summary"]
    end = call(P.encounter, "end")
    assert end["ok"] and "Encounter over" in end["summary"]
    assert call(A.validate) == {"ok": True, "summary": "campaign is consistent"}
    before = camp.creature(downed).state.hp
    assert call(A.undo)["ok"]           # undo the encounter end
    assert camp.encounter is not None and camp.creature(downed).state.hp == before


def test_check_cast_adjust_rest_clock(camp):
    r = call(P.check, "kasaa", "Stealth", dc=12)
    assert r["ok"] and "margin" in r
    r = call(P.check, "kasaa", "perception", dc=15, secret=True)
    assert r["secret"] and "rolls" not in r
    r = call(P.cast_spell, "kasaa", "Fireballl", ["kasaa"])
    assert not r["ok"] and "Fireball" in r["did_you_mean"]
    r = call(P.cast_spell, "kasaa", "fireball", "kasaa")
    assert not r["ok"] and "does not know" in r["error"]
    r = call(P.adjust, "kasaa", hp=-3, drain={"strength": 1}, add_condition="frightened", reason="trap")
    assert r["ok"] and camp.creature("kasaa").state.hp == 5
    r = call(P.rest, "party", 8)
    assert r["ok"] and r["summary"].startswith("Long rest") and camp.creature("kasaa").state.hp == 8
    assert "drain" not in camp.creature("kasaa").summary()
    t0 = call(P.clock)["summary"]
    assert call(P.clock, "advance", hours=2)["ok"] and call(P.clock)["summary"] != t0
    assert not call(P.adjust, "kasaa", add_condition="frightened", rounds=2)["ok"]  # rounds need an encounter


def test_inventory_lookup_log(camp):
    assert call(P.inventory, "kasaa", "add", "short_sword")["ok"]
    r = call(P.inventory, "kasaa", "equip", "short_sword")
    assert r["ok"] and "AC" in r["summary"]
    assert call(P.inventory, "kasaa", "coins", qty=12, currency="silver")["ok"]
    assert not call(P.inventory, "kasaa", "juggle", "flute")["ok"]
    r = call(P.lookup, "spell", "burning hands")
    assert r["range"] == "self (4.5 meter cone)" and r["damage"] == "2d6 fire"
    assert call(P.lookup, "rule", "initiative")["ok"]
    assert call(P.story, "note", text="Met the ferryman", tags=["npc"])["ok"]
    assert camp.log()[-1]["tool"] == "log_event"


def test_author_tools(camp):
    sheet = {"name": "Tavi", "kind": "pc", "species": "Kasun", "abilities": {"Intelligence": 15},
             "skills": {"Evocation": 1, "Vitality": 1, "Willpower": 1}}
    r = call(A.create_creature, json.dumps(sheet), join_party=True)
    assert r["ok"] and camp.meta["party"] == ["kasaa", "tavi"]
    assert call(A.award_xp, "tavi", 500)["ok"]
    r = call(A.advance, "tavi", "skill", "evocation")
    assert r["ok"] and camp.creature("tavi").skill_level("magic.evocation") == 2
    r = call(A.learn_spell, "tavi", "Mage Light")
    assert r["ok"] and "mage_light" in camp.creature("tavi").sheet.spells
    r = call(P.cast_spell, "tavi", "mage light")
    assert r["ok"] and ("casts" in r["summary"] or "fails" in r["summary"])
    assert call(A.roll, "4d6kh3", "test")["rolls"][0]["dice"] == "4d6kh3"
    assert call(A.party, "tavi", leave=True)["party"] == ["kasaa"]
    assert not call(A.create_creature, "{not json")["ok"]
    assert call(A.validate)["ok"]


def test_needs_ruling_and_ruling(tmp_path):
    sess = session.Session(tmp_path / "campaigns", settings_dir=FIXTURE_SETTINGS)
    session.configure(sess)
    sheet = {"name": "Brute", "items": [{"id": "club", "equipped": True}], "skills": {"Maces": 2}}
    target = {"name": "Dummy"}
    assert call(A.new_campaign, "ruling", "Example", ["bandit"], "A test campaign.", "The party wakes up at a crossroads.", seed=3)["ok"]
    assert call(A.create_creature, json.dumps(sheet))["ok"]
    assert call(A.create_creature, json.dumps(target))["ok"]
    r = call(P.attack, "brute", "dummy")
    assert not r["ok"] and r["needs_ruling"] == "club.damage"
    r = call(P.attack, "brute", "dummy", damage="1d6")
    assert r["ok"]
    sess.close()


def test_campaign_lock_and_failed_create(s, camp, tmp_path):
    other = session.Session(s.campaigns_dir)
    with pytest.raises(Exception, match="another process|open"):
        other.open("test_run")
    r = call(A.new_campaign, "broken", "Elerin", ["nobody"], "A test campaign.", "The party wakes up at a crossroads.")
    assert not r["ok"] and not (s.campaigns_dir / "broken").exists()


def test_tool_schemas_fit_the_budget():
    pytest.importorskip("mcp.server.fastmcp")
    import asyncio
    import server
    for profile, limit in (("play", SCHEMA_BUDGET_TOKENS), ("author", None)):
        mcp = server.build_server(profile)
        tools = asyncio.run(mcp.list_tools())
        text = json.dumps([{"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
                           for t in tools], separators=(",", ":"))
        if limit:
            assert tokens(text) <= limit, f"{profile}: {tokens(text)} tokens"
        assert len(tools) == (12 if profile == "play" else 23)
    assert tokens(server.INSTRUCTIONS) <= 400


def test_new_campaign_checks_setting_date_and_templates(s):
    r = call(A.new_campaign, "typo", "test", ["kasaa"], "A test campaign.", "The party wakes up at a crossroads.")
    assert not r["ok"] and "unknown setting 'test'" in r["error"] and "Elerin" in r["error"]
    assert not (s.campaigns_dir / "typo").exists()
    r = call(A.new_campaign, "half_date", "Elerin", ["kasaa"], "A test campaign.", "The party wakes up at a crossroads.", year=1200)
    assert not r["ok"] and "year, month and day" in r["error"]
    r = call(A.new_campaign, "mixed", "Elerin", ["kasaa", "bandit"], "A test campaign.", "The party wakes up at a crossroads.", seed=42)
    assert r["ok"] and r["party"] == ["kasaa", "bandit#1"] and r["time"].startswith("08:00")
    assert call(A.validate)["ok"]


def test_new_campaign_needs_a_description_and_a_scenario(s):
    r = call(A.new_campaign, "bare", "Elerin", ["kasaa"], "", "The party starts in a tavern.")
    assert not r["ok"] and "description" in r["error"] and not (s.campaigns_dir / "bare").exists()
    r = call(A.new_campaign, "bare", "Elerin", ["kasaa"], "A heist in the capital.", "   ")
    assert not r["ok"] and "scenario" in r["error"]
    r = call(A.new_campaign, "long", "Elerin", ["kasaa"], "x" * 601, "A tavern.")
    assert not r["ok"] and "under 600" in r["error"]
    assert call(A.new_campaign, "ok", "Elerin", ["kasaa"], "A heist in the capital.", "A tavern at night.")["ok"]
    assert s.campaign.meta["scenario"] == "A tavern at night." and call(A.validate)["ok"]


ADVENTURE = {
    "id": "ferry", "title": "The Last Ferry", "premise": "The ferryman vanished and the river spirits are restless.",
    "hook": "The village elder offers Kasaa silver to find the ferryman.",
    "beats": [{"id": "search", "text": "Search the ferry house"}, {"id": "spirits", "text": "Bargain with the river spirits"}],
    "win": {"primary": "Bring the ferryman back"}, "lose": "The river floods the village",
    "cast": [{"id": "ferryman", "name": "Old Bren", "role": "missing", "secret": "He made a pact with the river"}],
    "locations": [{"id": "ferry-house", "name": "Ferry house", "description": "Wet planks, a cold stove."}],
    "encounters": [{"id": "drowned", "name": "Drowned guards", "type": "combat", "trigger": "night falls",
                    "success": "The spirits listen", "failure": "Kasaa is dragged into the river"}],
}


def test_adventure_flow_through_the_tools(s, camp):
    assert "no adventures" in call(A.adventure, "list")["summary"]
    r = call(A.adventure, "create", data=json.dumps(ADVENTURE))
    assert r["ok"] and "ferryman" in r["summary"], r
    assert not call(A.adventure, "create", data='{"title": "x"}')["ok"]
    assert call(A.adventure, "activate", "ferry")["ok"]
    s.close()
    r = call(P.open_campaign, "test_run")
    brief = r["brief"]
    assert brief["session"] == 1 and brief["adventure"]["hook"].startswith("The village elder")
    assert "scenario" in r  # until the first session is over
    assert call(P.story, "mark", "search")["next"][0]["id"] == "spirits"
    assert call(P.story, "npc", "ferryman", fields={"status": "found", "last_seen": "the river bank"})["ok"]
    assert call(P.story, "npc", "ferryman", fields='{"attitude": "ashamed"}')["ok"]
    assert call(P.story, "thread", "river-pact", text="What did Bren promise the river?")["ok"]
    assert call(P.story, "recall", "drowned")["encounter"]["failure"].startswith("Kasaa is dragged")
    assert call(P.story, "recall", text="cold stove")["found"][0].startswith("location ferry-house")
    assert not call(P.story, "dance")["ok"]
    r = call(P.story, "end_session", text="Kasaa found Bren on the river bank.", status="completed")
    assert r["ok"] and "adventure(close)" in r["summary"]
    s.close()
    r = call(P.open_campaign, "test_run")
    assert r["brief"]["session"] == 2 and r["brief"]["last_session"].startswith("#1: Kasaa found Bren")
    assert "scenario" not in r
    r = call(A.adventure, "close", summary="Kasaa brought Bren home; the river pact is still unpaid.",
             consequences=json.dumps({"threads": [{"id": "river-pact", "status": "open"}],
                                      "facts": ["Bren owes the river a life"]}))
    assert r["ok"], r
    assert "Last Ferry" in call(A.adventure, "list")["summary"]
    assert json.loads(A.adventure("show", "ferry"))["adventure"]["status"] == "completed"
    r = call(P.open_campaign, "test_run")
    assert r["brief"]["chronicle"][0].startswith("The Last Ferry (completed)")
    assert r["brief"]["adventure"].startswith("none active")
    assert call(A.validate)["ok"]
