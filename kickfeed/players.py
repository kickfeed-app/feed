"""Spieler- und Vereinserkennung in Meldungen.

Grundsätze:
- Jeder Spieler hat eine eindeutige ID, Namen sind nur zur Anzeige.
- Nachnamen allein werden nur mit großem Anfangsbuchstaben erkannt.
- Nachnamen, die normale deutsche Wörter sind ("Neuer", "Koch" ...), zählen nur als voller Name.
- Ebenso Nachnamen, die gängige Vornamen sind ("Karl" in "Karl-Heinz Rummenigge").
- Ist ein Name mehrdeutig und hilft der Vereinsbezug nicht, wird NICHT geraten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Club
from .text import fold, plain_latin, slug

# Nachnamen, die gleichzeitig normale Wörter sind -> nur voller Name zählt.
COMMON_WORD_SURNAMES = {
    "neuer", "koch", "wolf", "bauer", "kaiser", "weiss", "weiß", "gross", "groß", "klein",
    "lang", "lange", "jung", "frei", "hahn", "fuchs", "vogel", "richter", "braun", "stark",
    "frank", "koenig", "könig", "berg", "junior", "júnior", "can", "sieg", "winter", "sommer",
    "stein", "kraft", "ernst", "held", "engel", "rot", "schwarz", "weis",
}
# Nachnamen, die gleichzeitig gängige Vornamen sind -> nur voller Name zählt.
# Anlass: "Karl-Heinz Rummenigge" wurde Lennart Karl zugeordnet.
# Häufige internationale Vornamen: "Archie Brown" ist nicht Bayerns Nathaniel Brown (Plettenberg-Spiegel, 12/2026)
INTERNATIONAL_FIRST_NAMES = {
    "archie", "jack", "harry", "charlie", "oliver", "george", "noah", "leo", "oscar", "freddie", "alfie", "theo",
    "arthur", "henry", "james", "william", "thomas", "joshua", "jacob", "ethan", "mason", "logan", "lucas", "liam",
    "aiden", "callum", "connor", "kieran", "declan", "reece", "rhys", "kyle", "jordan", "jake", "jamie", "ben",
    "sam", "joe", "tom", "dan", "daniel", "matthew", "michael", "chris", "christopher", "ryan", "luke", "adam",
    "marcus", "bukayo", "jude", "trent", "phil", "mason", "cole", "conor", "kai", "jesse", "nathan", "aaron",
    "marco", "luca", "matteo", "lorenzo", "federico", "alessandro", "andrea", "giovanni", "francesco", "nicolo",
    "carlos", "juan", "jose", "luis", "javier", "pablo", "sergio", "pedro", "diego", "alvaro", "rodrigo", "raul",
    "antoine", "kylian", "ousmane", "olivier", "hugo", "theo", "lucas", "pierre", "jules", "adrien", "aurelien",
    "joao", "bruno", "rafael", "gabriel", "vinicius", "neymar", "mohamed", "ahmed", "youssef", "omar", "ali",
    "erling", "martin", "kevin", "romelu", "eden", "thibaut", "virgil", "frenkie", "memphis", "matthijs",
}

FIRST_NAME_SURNAMES = {
    "karl", "heinz", "paul", "otto", "peter", "hans", "franz", "werner", "walter", "martin", "thomas",
    "michael", "daniel", "david", "simon", "jonas", "lukas", "kevin", "marco", "mario", "alexander",
    "philipp", "adam", "andreas", "jakob", "jan", "max", "moritz", "felix", "lars", "leon", "noah",
    "oliver", "robin", "sebastian", "stefan", "tobias", "vincent", "julian", "florian", "gabriel",
    "samuel", "elias", "emil", "anton", "arthur", "benjamin", "christian", "georg", "gregor", "hugo",
    "joel", "joshua", "julius", "konrad", "kilian", "linus", "louis", "luca", "manuel", "marcel",
    "matthias", "maximilian", "nico", "niklas", "patrick", "raphael", "rene", "theo", "timo",
    "valentin", "willi", "wilhelm", "uli", "uwe", "jürgen", "juergen", "dieter", "rudi", "horst",
    "klaus", "günter", "guenter", "helmut", "bernd", "rainer", "ralf", "markus", "christoph",
    "dominik", "fabian", "henrik", "jens", "jonathan", "johannes", "lennart", "marvin", "mats",
    "nils", "pascal", "sven", "tim", "tom", "ben", "finn", "joshua", "kai", "lukas", "marc",
    "mark", "martin", "nick", "phil", "roland", "sascha", "thorsten", "torsten", "vincent",
}
# Steht eines dieser Wörter direkt vor einem einzelnen Nachnamen, ist nicht der Spieler gemeint
# ("Trainer Baum" = Manuel Baum, nicht Elias Baum).
ROLE_WORDS = {
    "trainer", "cheftrainer", "co-trainer", "cotrainer", "chefcoach", "coach", "sportdirektor", "sportvorstand",
    "sportchef", "präsident", "praesident", "manager", "schiedsrichter", "referee", "boss", "geschäftsführer",
    "vorstand", "berater", "torwarttrainer", "aufsichtsrat", "vereinschef", "ex-trainer", "interimstrainer",
}
PARTICLES = {"de", "da", "di", "van", "von", "der", "den", "le", "la", "dos", "del", "ter", "ten"}


@dataclass
class Player:
    id: str
    name: str
    club_id: str
    aliases: list[str] = field(default_factory=list)


@dataclass
class Match:
    kind: str          # "player" | "club"
    ref: str           # Spieler-ID oder Vereins-ID
    start: int
    end: int
    alias: str


def surname(full_name: str) -> str:
    parts = full_name.split()
    if len(parts) <= 1:
        return full_name
    # Nachname inkl. Namenszusatz, z. B. "de Ligt", "van den Berg"
    i = len(parts) - 1
    while i - 1 >= 1 and parts[i - 1].lower() in PARTICLES:
        i -= 1
    return " ".join(parts[i:])


def make_player(name: str, club_id: str, extra_aliases: list[str] | None = None) -> Player:
    aliases = [name]
    sn = surname(name)
    if sn != name and fold(sn) not in COMMON_WORD_SURNAMES and sn.lower() not in FIRST_NAME_SURNAMES:
        aliases.append(sn)
    for a in list(aliases):                      # Schreibweise ohne Akzente ("Vuskovic")
        p = plain_latin(a)
        if p != a and p not in aliases:
            aliases.append(p)
    for a in extra_aliases or []:
        if a not in aliases:
            aliases.append(a)
    return Player(id=f"{club_id}-{slug(name)}", name=name, club_id=club_id, aliases=aliases)


def _boundary_regex(alias: str, case_sensitive: bool) -> re.Pattern:
    # Wortgrenzen, die auch Umlaute kennen; optionales Genitiv-s ("Musialas Rückkehr").
    body = re.escape(alias)
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<![\w]){body}s?(?![\w])", flags)


class Index:
    def __init__(self, clubs: list[Club], players: list[Player]):
        self.clubs = {c.id: c for c in clubs}
        self.players = {p.id: p for p in players}
        self._club_patterns: list[tuple[re.Pattern, str, str]] = []
        for c in clubs:
            for a in sorted(set(c.aliases + [c.name]), key=len, reverse=True):
                case_sensitive = a.isupper() and len(a) <= 4   # BVB, HSV, SCF ...
                self._club_patterns.append((_boundary_regex(a, case_sensitive), c.id, a))
        self._club_patterns.sort(key=lambda t: len(t[2]), reverse=True)

        self._player_patterns: list[tuple[re.Pattern, str, str]] = []
        for p in players:
            for a in p.aliases:
                is_full = " " in a and a == p.name
                # Voller Name: Schreibweise egal. Einzelner Name: nur großgeschrieben.
                case_sensitive = not is_full
                if case_sensitive and not a.split()[-1][:1].isupper():
                    continue                      # "de Ligt" ok, "keller" nicht
                self._player_patterns.append((_boundary_regex(a, case_sensitive), p.id, a))
                folded = fold(a)
                if folded != a.lower():   # Variante ohne Umlaute ("Mueller")
                    alt = a.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
                    self._player_patterns.append((_boundary_regex(alt, case_sensitive), p.id, alt))
        self._player_patterns.sort(key=lambda t: len(t[2]), reverse=True)
        # Vornamen (aller Spieler + gängige), um "Manuel Baum" von Spieler "Elias Baum" zu unterscheiden
        self._first_names = set(FIRST_NAME_SURNAMES) | INTERNATIONAL_FIRST_NAMES | {
            p.name.split()[0].lower() for p in players if " " in p.name and len(p.name.split()[0]) > 2}

    # ------------------------------------------------------------------
    def find_clubs(self, text: str) -> list[Match]:
        return self._find(text, self._club_patterns, "club")

    def find_players(self, text: str) -> list[Match]:
        found = self._find(text, self._player_patterns, "player")
        return [m for m in found if not self._other_person(text, m)]

    _PREV_WORD = re.compile(r"([A-Za-zÄÖÜäöüßÀ-ÿ'-]+)\W{0,2}$")

    def _other_person(self, text: str, m: Match) -> bool:
        """Einzelner Nachname, vor dem ein anderer Vorname oder eine Funktion steht
        ("Manuel Baum", "Trainer Baum") -> anderer Mensch, nicht der Spieler."""
        if " " in m.alias:
            return False
        prev = self._PREV_WORD.search(text[max(0, m.start - 40):m.start])
        if not prev:
            return False
        word = prev.group(1)
        low = word.lower()
        if low in ROLE_WORDS:
            return True
        if not word[:1].isupper():
            return False
        player = self.players.get(m.ref)
        own_first = player.name.split()[0].lower() if player and " " in player.name else ""
        return low != own_first and low in self._first_names

    @staticmethod
    def _find(text: str, patterns, kind: str) -> list[Match]:
        taken: list[tuple[int, int]] = []
        found: list[Match] = []
        for rx, ref, alias in patterns:          # längste Aliase zuerst
            for m in rx.finditer(text):
                if any(m.start() < e and m.end() > s for s, e in taken):
                    continue
                taken.append((m.start(), m.end()))
                found.append(Match(kind, ref, m.start(), m.end(), alias))
        found.sort(key=lambda m: m.start)
        return found

    # ------------------------------------------------------------------
    def resolve_players(self, text: str, club_ids: set[str]) -> tuple[list[Player], list[str]]:
        """Gibt (eindeutig erkannte Spieler, mehrdeutige Namen) zurück."""
        matches = self.find_players(text)
        by_alias: dict[str, list[str]] = {}
        for m in matches:
            by_alias.setdefault(fold(m.alias), [])
            if m.ref not in by_alias[fold(m.alias)]:
                by_alias[fold(m.alias)].append(m.ref)

        # Alle Spieler, die denselben Alias tragen (auch wenn nur einer gematcht wurde)
        resolved: list[Player] = []
        ambiguous: list[str] = []
        for alias_key, _refs in by_alias.items():
            candidates = [
                p for p in self.players.values()
                if any(fold(a) == alias_key or fold(a.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))) == alias_key for a in p.aliases)
            ]
            if len(candidates) == 1:
                pick = candidates
            else:
                pick = [p for p in candidates if p.club_id in club_ids]
            if len(pick) == 1:
                if pick[0] not in resolved:
                    resolved.append(pick[0])
            elif candidates:
                ambiguous.append(alias_key)
        return resolved, ambiguous
