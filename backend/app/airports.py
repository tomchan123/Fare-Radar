"""Search the local airport catalogue using the watch validator's IATA codes."""

from dataclasses import dataclass
from functools import cache
from heapq import nsmallest
from unicodedata import combining, normalize

import airportsdata

from app.domain import AIRPORTS


@dataclass(frozen=True)
class Airport:
    code: str
    name: str
    city: str
    country: str


def search_text(value: str) -> str:
    folded = normalize("NFKD", value.casefold())
    spaced = "".join(
        character if character.isalnum() else " "
        for character in folded
        if not combining(character)
    )
    return " ".join(spaced.split())


@cache
def airport_data():
    return airportsdata.load("IATA")


@cache
def search_index():
    entries = []
    data = airport_data()
    for code in sorted(AIRPORTS):
        row = data.get(code)
        airport = (
            Airport(code, row["name"], row["city"], row["country"])
            if row
            else Airport(code, "", "", "")
        )
        city = search_text(airport.city)
        name = search_text(airport.name)
        words = set(f"{code.lower()} {city} {name} {airport.country.lower()}".split())
        entries.append((airport, city, name, words))
    return entries


def search_airports(query: str) -> list[Airport]:
    term = search_text(query)
    if len(term) < 2:
        return []
    tokens = term.split()
    matches = []
    for airport, city, name, words in search_index():
        code = airport.code.lower()
        if code == term:
            rank = 0
        elif city == term:
            rank = 1
        elif code.startswith(term):
            rank = 2
        elif city.startswith(term) or name.startswith(term):
            rank = 3
        elif all(any(word.startswith(token) for word in words) for token in tokens):
            rank = 4
        else:
            continue
        matches.append(
            ((rank, "international" not in words, not name.startswith(term), name, code), airport)
        )
    return [airport for _, airport in nsmallest(8, matches, key=lambda item: item[0])]
