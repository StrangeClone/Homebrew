"""Items and inventories.

Each setting has its own item list (``data/items/<setting>.json``): weapon damage dice and armor
bonuses differ between worlds. Inventory entries may point to an item id or be free text
(Kasaa's flute).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .errors import InvalidAction, NeedsRuling

if TYPE_CHECKING:  # pragma: no cover
    from .ruleset import Ruleset


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    kind: str
    setting: str = ""
    skill: str | None = None
    damage: str | None = None
    weapon_tags: tuple[str, ...] = ()
    armor_bonus: int | None = None
    status: str = "canonical"
    summary: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Item":
        return cls(data["id"], data["name"], data["kind"], data.get("setting", ""), data.get("skill"),
                   data.get("damage"), tuple(data.get("weapon_tags", ())), data.get("armor_bonus"),
                   data.get("status", "canonical"), data.get("summary", ""))

    @property
    def is_weapon(self) -> bool:
        return self.kind == "weapon"

    @property
    def gives_armor(self) -> bool:
        return self.kind in ("armor", "shield")

    def require_damage(self) -> str:
        if not self.damage:
            raise NeedsRuling(f"{self.id}.damage", f"no damage dice for '{self.name}' in this setting's item list")
        return self.damage

    def require_armor_bonus(self) -> int:
        if self.armor_bonus is None:
            raise NeedsRuling(f"{self.id}.armor_bonus", f"no armor bonus for '{self.name}' in this setting's item list")
        return self.armor_bonus


@dataclass
class InventoryEntry:
    name: str
    item: str | None = None
    qty: int = 1
    equipped: bool = False
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "InventoryEntry":
        return cls(data["name"], data.get("item"), int(data.get("qty", 1)), bool(data.get("equipped", False)),
                   data.get("note", ""))

    def to_dict(self) -> dict:
        data = {"name": self.name}
        if self.item:
            data["item"] = self.item
        if self.qty != 1:
            data["qty"] = self.qty
        if self.equipped:
            data["equipped"] = True
        if self.note:
            data["note"] = self.note
        return data


@dataclass
class Inventory:
    """A creature's items and coins during play."""

    ruleset: "Ruleset"
    entries: list[InventoryEntry] = field(default_factory=list)
    coins: dict[str, int] = field(default_factory=dict)

    # ---- lookup ----
    def find(self, query: str) -> InventoryEntry | None:
        q = query.strip().lower()
        for e in self.entries:
            if (e.item and e.item == q) or e.name.lower() == q:
                return e
        for e in self.entries:
            if q and q in e.name.lower():
                return e
        return None

    def item_of(self, entry: InventoryEntry) -> Item | None:
        return self.ruleset.try_item(entry.item) if entry.item else None

    def equipped_items(self) -> list[Item]:
        return [i for e in self.entries if e.equipped and (i := self.item_of(e)) is not None]

    def equipped_weapon(self) -> Item | None:
        weapons = [i for i in self.equipped_items() if i.is_weapon]
        return weapons[0] if weapons else None

    def armor_bonus(self) -> int:
        return sum(i.require_armor_bonus() for i in self.equipped_items() if i.gives_armor)

    # ---- changes ----
    def add(self, name_or_id: str, qty: int = 1, note: str = "", equipped: bool = False) -> InventoryEntry:
        if qty < 1:
            raise InvalidAction("quantity must be at least 1")
        item = self.ruleset.try_item(name_or_id)
        existing = self.find(item.id if item else name_or_id)
        if existing and not equipped and not note and existing.item == (item.id if item else None):
            existing.qty += qty
            return existing
        entry = InventoryEntry(item.name if item else name_or_id.strip(), item.id if item else None, qty, equipped, note)
        self.entries.append(entry)
        return entry

    def remove(self, query: str, qty: int = 1) -> InventoryEntry:
        entry = self.require(query)
        if qty > entry.qty:
            raise InvalidAction(f"only {entry.qty} x '{entry.name}' carried")
        entry.qty -= qty
        if entry.qty == 0:
            self.entries.remove(entry)
        return entry

    def equip(self, query: str, equipped: bool = True) -> InventoryEntry:
        entry = self.require(query)
        entry.equipped = equipped
        return entry

    def change_coins(self, currency: str, amount: int) -> int:
        new = self.coins.get(currency, 0) + amount
        if new < 0:
            raise InvalidAction(f"not enough {currency}: has {self.coins.get(currency, 0)}, needs {-amount}")
        if new:
            self.coins[currency] = new
        else:
            self.coins.pop(currency, None)
        return new

    def require(self, query: str) -> InventoryEntry:
        entry = self.find(query)
        if entry is None:
            names = [e.name for e in self.entries]
            raise InvalidAction(f"'{query}' is not in the inventory (carrying: {', '.join(names) or 'nothing'})")
        return entry

    def to_list(self) -> list[dict]:
        return [e.to_dict() for e in self.entries]
