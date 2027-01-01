"""Finds which of the company's own customers and items a purchase order means, and how sure that is.

Scores run from 0 to 100. A code, a part number or a name learned from a person gives 96 or more. Likeness alone
never gives more than LIKENESS_CAP, so a guess can't pass for a known match.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

LIKENESS_CAP = 94
CLOSE = 8          # a runner-up this near makes the match doubtful
DOUBTFUL_CAP = 70
SIZE_CAP = 55      # a different size or rating is usually a different product
LOWEST = 45

_SAME = {"stainless steel": "ss", "mild steel": "ms", "cast iron": "ci", "horse power": "hp", "horsepower": "hp", "millimetre": "mm", "millimeter": "mm"}
_SMALL_WORDS = {"x", "of", "the", "with", "for", "type", "size", "make", "and", "a", "no", "as", "per"}


def plain(text: Any) -> str:
    """Codes and names compared without case, spaces or signs."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def tokens(text: Any) -> List[str]:
    words = str(text or "").lower()
    for long, short in _SAME.items():
        words = words.replace(long, short)
    out = []
    for word in re.findall(r"\d+(?:\.\d+)?|[a-z]+", words):
        if word[0].isdigit():
            word = f"{float(word):g}"
        elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if word not in _SMALL_WORDS:
            out.append(word)
    return out


def _alike(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a[0].isdigit() or b[0].isdigit() or min(len(a), len(b)) < 4:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    return ratio if ratio >= 0.8 else 0.0


class Likeness:
    """Compares descriptions with catalogue names. Words found in few names count for more than common ones."""

    def __init__(self, names: Iterable[str]) -> None:
        lists = [set(tokens(n)) for n in names]
        self.total = len(lists)
        self.seen = Counter(t for words in lists for t in words)

    def weight(self, token: str) -> float:
        return 1.0 + math.log((1 + self.total) / (1 + self.seen.get(token, 0)))

    def score(self, wanted: str, name: str) -> int:
        return self.both(wanted, name)[0]

    def both(self, wanted: str, name: str) -> Tuple[int, int]:
        """The score, and the same before a different size capped it. The second tells capped ones apart."""
        a, b = tokens(wanted), tokens(name)
        if not a or not b:
            return 0, 0
        if Counter(a) == Counter(b):
            return 96, 96
        covered = sum(self.weight(t) * max(_alike(t, o) for o in a) for t in b) / sum(self.weight(t) for t in b)
        used = sum(self.weight(t) * max(_alike(t, o) for o in b) for t in a) / sum(self.weight(t) for t in a)
        value = min(LIKENESS_CAP, round(100 * (0.7 * covered + 0.3 * used)))
        sizes = {t for t in b if t[0].isdigit()}
        return (min(value, SIZE_CAP) if sizes - set(a) else value), value


Item = Dict[str, Any]  # id, sku, name, barcode, and selling_price where it is known
Name = Dict[str, Any]  # item_id, name, customer_id ("" for everyone)


class ItemMatcher:
    def __init__(self, items: Sequence[Item], names: Sequence[Name], customer_id: str) -> None:
        self.items = {i["id"]: i for i in items}
        self.codes: Dict[str, List[Tuple[int, str, str]]] = {}
        for i in items:
            self._code(i["sku"], 100, i["id"], "Your item code")
            self._code(i.get("barcode"), 100, i["id"], "Barcode")
            self._code(i["name"], 96, i["id"], "Same name as in your catalogue")
        self.spoken: Dict[str, List[str]] = {i["id"]: [i["name"]] for i in items}
        for n in names:
            if n["item_id"] not in self.items or n["customer_id"] not in ("", customer_id):
                continue
            mine = bool(n["customer_id"])
            self._code(n["name"], 101 if mine else 97, n["item_id"], "This customer's own name or part number" if mine else "Another name you saved")
            self.spoken[n["item_id"]].append(n["name"])
        self.likeness = Likeness(n for names_ in self.spoken.values() for n in names_)

    def _code(self, text: Any, score: int, item_id: str, how: str) -> None:
        key = plain(text)
        if key:
            self.codes.setdefault(key, []).append((score, item_id, how))

    def match(self, codes: Sequence[str], description: str, price: Any = None) -> Dict[str, Any]:
        """The best item with its score, how it was found, and the next best ones.

        The price on the order only chooses between items that are equally alike. It never makes a match surer.
        """
        exact: Dict[str, Tuple[int, str]] = {}
        for text in [*codes, description]:
            for score, item_id, how in self.codes.get(plain(text), []):
                if score > exact.get(item_id, (0, ""))[0]:
                    exact[item_id] = (score, how)
        wanted = description or " ".join(codes)
        found = {i: max(self.likeness.both(wanted, n) for n in names) for i, names in self.spoken.items()}
        alike = {i: score for i, (score, _) in found.items()}
        asked = float(price or 0)

        def same_price(i: str) -> bool:
            ours = float(self.items[i].get("selling_price") or 0)
            return asked > 0 and abs(ours - asked) <= asked * 0.02
        ranked = sorted(alike, key=lambda i: (-alike[i], -found[i][1], self.items[i]["sku"]))
        equal = [i for i in ranked if alike[i] == alike[ranked[0]] and found[i][1] > found[ranked[0]][1] - CLOSE]
        ranked = sorted(equal, key=lambda i: not same_price(i)) + [i for i in ranked if i not in equal]
        if exact:
            best = max(exact, key=lambda i: (exact[i][0], alike[i], self.items[i]["sku"]))
            score, how = exact[best]
            rivals = [i for i in exact if i != best and exact[i][0] == score]
            top = ranked[0]
            if rivals:
                score, how = DOUBTFUL_CAP, f"Also fits {self.items[rivals[0]]['name']}"
            elif top != best and alike[top] >= 85 and alike[best] < 50:
                score, how = 60, f"The code says {self.items[best]['name']}, but the description says {self.items[top]['name']}"
            rest = [i for i in ranked if i != best and alike[i] >= LOWEST]
            return self._answer(best, min(score, 100), how, [*rivals, *(i for i in rest if i not in rivals)], alike)
        if not ranked or alike[ranked[0]] < LOWEST:
            return self._answer(None, 0, "Not found in your catalogue", [i for i in ranked if alike[i] >= 25], alike)
        best, score = ranked[0], alike[ranked[0]]
        how = "Same words as in your catalogue" if score >= 96 else "Similar name"
        if len(ranked) > 1 and score < 96 and score - alike[ranked[1]] < CLOSE:
            score, how = min(score, DOUBTFUL_CAP), f"Could also be {self.items[ranked[1]]['name']}"
        return self._answer(best, score, how, [i for i in ranked[1:] if alike[i] >= LOWEST], alike)

    def _answer(self, best: Optional[str], score: int, how: str, others: Sequence[str], alike: Dict[str, int]) -> Dict[str, Any]:
        return {"item_id": best, "score": score, "how": how, "others": [{"item_id": i, "score": alike[i]} for i in others[:3]]}


def match_customer(customers: Sequence[Dict[str, Any]], name: str, gstins: Sequence[str], text: str) -> Dict[str, Any]:
    """By GSTIN, then name, then likeness of the name."""
    by_tax = [c for c in customers if c["gstin"] and c["gstin"].upper() in gstins]
    if len(by_tax) == 1:
        return {"customer_id": by_tax[0]["id"], "score": 100, "how": "Same GSTIN"}
    same = [c for c in (by_tax or customers) if plain(name) and plain(c["name"]) == plain(name)]
    if len(same) == 1:
        return {"customer_id": same[0]["id"], "score": 97, "how": "Same name"}
    heads = {plain(line) for line in text.splitlines()}
    headed = [c for c in (by_tax or customers) if len(plain(c["name"])) > 4 and plain(c["name"]) in heads]
    if len(headed) == 1:
        return {"customer_id": headed[0]["id"], "score": 96, "how": "The order carries this name"}
    whole = f" {' '.join(tokens(text))} "
    inside = [c for c in (by_tax or customers) if len(tokens(c["name"])) > 1 and f" {' '.join(tokens(c['name']))} " in whole]
    if len(inside) == 1:
        return {"customer_id": inside[0]["id"], "score": 90, "how": "The name appears in the order"}
    likeness = Likeness(c["name"] for c in customers)
    ranked = sorted(((likeness.score(name, c["name"]), c["name"], c["id"]) for c in customers), key=lambda r: (-r[0], r[1])) if name else []
    if ranked and ranked[0][0] >= 60 and (len(ranked) < 2 or ranked[0][0] - ranked[1][0] >= CLOSE):
        return {"customer_id": ranked[0][2], "score": min(80, ranked[0][0]), "how": "Similar name"}
    return {"customer_id": None, "score": 0, "how": "Not found among your customers"}
