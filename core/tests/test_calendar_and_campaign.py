import json
import shutil

import pytest

from homebrew_rules import Calendar, Campaign, CampaignLocked, GameTime, InvalidAction, NotFound
from conftest import SETTINGS


@pytest.fixture(scope="module")
def elerin():
    return Calendar.load(SETTINGS, "Elerin")


def test_calendar_advance(elerin):
    t = GameTime.create(elerin, 1200, 1, 30, 22, 0)
    later = t.advance(elerin, hours=8)
    assert (later.month, later.day, later.minute) == (2, 1, 6 * 60)
    last = elerin.months[-1]
    end = GameTime.create(elerin, 1200, last, elerin.month_len[last], 23, 59)
    assert end.advance(elerin, minutes=1).to_dict() == {"year": 1201, "month": 1, "day": 1, "minute": 0}
    assert t.advance(elerin, days=elerin.year_len).year == 1201
    assert elerin.weekday(t) in elerin.weekdays and "of" in t.format(elerin)


def test_calendar_rejects_bad_dates(elerin):
    with pytest.raises(InvalidAction):
        GameTime.create(elerin, 1200, 1, 31)
    with pytest.raises(InvalidAction):
        GameTime.create(elerin, 1200, "Nomonth", 1)


@pytest.fixture
def camp(tmp_path):
    c = Campaign.create(tmp_path / "camp", "test", "Elerin", party=["kasaa"], seed=7, description="A test campaign.", scenario="The party wakes up at a crossroads.",
                        clock={"year": 1200, "month": 1, "day": 1, "minute": 8 * 60})
    yield c
    c.close()


def test_new_campaign_loads_the_party_from_the_setting(camp):
    kasaa = camp.creature("kasaa")
    assert kasaa.hp_max == 8 and kasaa.state.hp == 8
    assert (camp.folder / "state" / "kasaa.json").is_file()
    assert "Kasaa: HP 8/8" in camp.state()["summary"]


def test_a_full_fight_runs_on_campaign_calls(camp):
    camp.instantiate("bandit", count=2)
    assert {"bandit#1", "bandit#2"} <= set(camp.known_creatures())
    camp.inventory("kasaa", "add", "short_sword")
    camp.inventory("kasaa", "equip", "short_sword")
    result = camp.encounter_start(["kasaa", "bandit#1", "bandit#2"])
    assert result["ok"] and "Initiative" in result["summary"] and result["rolls"]
    for _ in range(200):
        enc = camp.encounter
        actor = enc.current
        target = "bandit#1" if actor == "kasaa" else "kasaa"
        if camp.creature("bandit#1").is_dead or camp.creature("bandit#1").is_dying:
            target = "bandit#2" if actor == "kasaa" else "kasaa"
        if camp.creature(target).is_dead or camp.creature(target).is_dying:
            break
        camp.attack(actor, target)
        camp.encounter_next()
    downed = [cid for cid in ("kasaa", "bandit#1", "bandit#2") if camp.creature(cid).state.hp <= 0]
    assert downed
    end = camp.encounter_end()
    assert "Encounter over" in end["summary"] and camp.encounter is None
    log = camp.log()
    assert log[-1]["tool"] == "encounter_end" and all("rolls" in e for e in log)


def test_rolls_are_reproducible_across_reopen(tmp_path):
    results = []
    for run in range(2):
        folder = tmp_path / f"c{run}"
        c = Campaign.create(folder, "t", "Elerin", party=["kasaa"], seed=99, description="A test campaign.", scenario="The party wakes up at a crossroads.")
        results.append([c.check("kasaa", "stealth", dc=12)["summary"] for _ in range(3)])
        c.close()
        c = Campaign(folder)
        results[-1].append(c.check("kasaa", "bluff")["summary"])
        c.close()
    assert results[0] == results[1]


def test_undo_restores_files(camp):
    camp.adjust("kasaa", hp=-5, reason="trap")
    assert camp.creature("kasaa").state.hp == 3
    camp.undo()
    camp2_hp = json.loads((camp.folder / "state" / "kasaa.json").read_text())["hp"]
    assert camp2_hp == 8 and camp.creature("kasaa").state.hp == 8
    with pytest.raises(InvalidAction):
        camp.undo()


def test_failed_action_writes_nothing(camp):
    before = (camp.folder / "state" / "kasaa.json").read_text()
    events = len(camp.log())
    with pytest.raises(InvalidAction):
        camp.cast("kasaa", "fireball", ["kasaa"])
    assert (camp.folder / "state" / "kasaa.json").read_text() == before and len(camp.log()) == events


def test_rest_restores_and_moves_the_clock(camp):
    camp.adjust("kasaa", hp=-6, drain={"strength": 2})
    r = camp.rest("party", hours=8)
    kasaa = camp.creature("kasaa")
    assert kasaa.state.hp == 8 and kasaa.state.ability_drain == {"strength": 1}
    assert camp.clock.minute == 16 * 60 and "Long rest" in r["summary"]
    short = camp.rest("party", hours=1)
    assert "Short rest" in short["summary"]


def test_advancement_never_edits_the_setting_file(camp):
    original = (SETTINGS / "Elerin" / "data" / "creatures" / "kasaa.json").read_text()
    camp.award_xp("kasaa", 175)
    camp.advance("kasaa", "skill", "stealth")
    assert (SETTINGS / "Elerin" / "data" / "creatures" / "kasaa.json").read_text() == original
    sheet = json.loads((camp.folder / "creatures" / "kasaa.json").read_text())
    assert sheet["skills"]["stealth"] == 2 and sheet["xp"]["available"] == 0


def test_campaign_lock(camp):
    with pytest.raises(CampaignLocked):
        Campaign(camp.folder)


def test_secret_check_hides_numbers(camp):
    r = camp.check("kasaa", "perception", dc=15, secret=True)
    assert r.get("secret") and "rolls" not in r
    assert camp.log()[-1]["rolls"] and camp.log()[-1]["secret"]


def test_errors_suggest_fixes(camp):
    with pytest.raises(NotFound) as err:
        camp.cast("kasaa", "Fireballl", [])
    assert "Fireball" in err.value.message
    with pytest.raises(NotFound):
        camp.creature("nobody")


def test_inventory_give_and_coins(camp):
    camp.instantiate("bandit", name="Rask")
    rask = [c for c in camp.known_creatures() if c.startswith("bandit")][0]
    camp.inventory("kasaa", "coins", qty=10, currency="silver")
    camp.inventory("kasaa", "coins", qty=4, currency="silver", to=rask)
    camp.inventory(rask, "give", "Sack", to="kasaa")
    assert camp.creature("kasaa").inventory.coins == {"silver": 6}
    assert camp.creature("kasaa").inventory.find("sack")


# ---- fixes from the first MCP server test (2026-12-12 bug report) ----

def test_undo_keeps_validate_consistent(camp):
    camp.instantiate("bandit")
    camp.adjust("bandit#1", hp=-8)
    assert camp.validate()["ok"]
    camp.rest("bandit#1", hours=8)
    camp.undo()
    assert camp.creature("bandit#1").state.hp == camp.creature("bandit#1").hp_max - 8
    assert camp.clock.minute == 8 * 60
    assert camp.validate() == {"ok": True, "summary": "campaign is consistent"}
    undo_entry = camp.log()[-1]
    assert undo_entry["tool"] == "undo" and "state/bandit-1.json" in undo_entry["files"]


def test_validate_understands_undo_entries_from_old_logs(camp):
    camp.adjust("kasaa", hp=-3)
    camp.rest("kasaa", hours=8)
    camp.undo()
    log_path = camp.folder / "log.jsonl"
    entries = camp.log()
    entries[-1]["files"] = {k: v for k, v in entries[-1]["files"].items() if k == "campaign.json"}
    log_path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    assert camp.validate()["ok"]


def test_unknown_setting_is_refused(tmp_path):
    with pytest.raises(NotFound, match="unknown setting 'test'.*Elerin"):
        Campaign.create(tmp_path / "c", "c", "test", party=["kasaa"], description="A test campaign.", scenario="The party wakes up at a crossroads.")
    assert not (tmp_path / "c" / "campaign.json").exists()
    c = Campaign.create(tmp_path / "d", "d", "elerin", party=["kasaa"], description="A test campaign.", scenario="The party wakes up at a crossroads.")
    assert c.setting == "Elerin"
    c.close()


def test_templates_join_the_party_as_instances(tmp_path):
    c = Campaign.create(tmp_path / "c", "c", "Elerin", party=["kasaa", "bandit"], seed=1, description="A test campaign.", scenario="The party wakes up at a crossroads.")
    assert c.meta["party"] == ["kasaa", "bandit#1"]
    assert not (c.folder / "state" / "bandit.json").exists()
    assert (c.folder / "state" / "bandit-1.json").is_file()
    assert c.join_party("bandit")["party"] == ["kasaa", "bandit#1", "bandit#2"]
    with pytest.raises(InvalidAction, match="template"):
        c.adjust("bandit", hp=-1)
    assert c.validate()["ok"]
    c.close()


def test_unaware_ends_when_attacked_and_round_timers_end_with_the_encounter(camp):
    camp.instantiate("bandit", count=2)
    camp.inventory("kasaa", "add", "dagger")
    camp.inventory("kasaa", "equip", "dagger")
    camp.encounter_start(["kasaa", "bandit#1", "bandit#2"])
    camp.adjust("bandit#1", add_condition="unaware")
    camp.adjust("bandit#2", add_condition="frightened", expires_round=camp.encounter.round + 3)
    camp.attack("kasaa", "bandit#1", advantage=True)
    assert not camp.creature("bandit#1").has_condition("unaware")
    camp.adjust("bandit#1", add_condition="unaware")
    camp.encounter_end()
    assert not camp.creature("bandit#1").has_condition("unaware")
    assert not camp.creature("bandit#2").has_condition("frightened")


def test_new_campaign_gets_a_default_clock(tmp_path):
    c = Campaign.create(tmp_path / "c", "c", "Elerin", party=["kasaa"], description="A test campaign.", scenario="The party wakes up at a crossroads.")
    assert c.clock_text() == "08:00 of Day of Bull 1 of Year's Midnight 1"
    c.close()


def test_rest_without_a_clock_says_so(tmp_path):
    from conftest import FIXTURE_SETTINGS
    c = Campaign.create(tmp_path / "c", "c", "Example", party=["bandit"], settings_dir=FIXTURE_SETTINGS,
                        description="A test campaign.", scenario="The party wakes up at a crossroads.")
    assert c.clock is None  # the Example setting has no calendar
    r = c.rest("party", hours=8)
    assert r["ok"] and "time" not in r and "not tracked" in r["notes"][0]
    c.close()


def test_first_award_xp_reports_only_the_changed_field(camp):
    r = camp.award_xp("kasaa", 50)
    assert list(r["changes"]["creatures/kasaa.json"]) == ["xp"]
