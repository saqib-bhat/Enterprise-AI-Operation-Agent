"""Read a question into a checked QuerySpec, or say why it cannot be answered.

The reader removes every phrase it understands from the question. Whatever is
left must be ordinary filler words. If a word with possible meaning is left
over, the question is marked unclear instead of being answered without it, so
"revenue excluding Atlantis" can never return all revenue.
"""
from __future__ import annotations

import calendar
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import Any, Callable, Iterable, Literal, cast

from pydantic import ValidationError

from app.agent.query_spec import METRICS, TIME_DIMENSIONS, Period, QuerySpec, SpecError, Threshold
from app.config import settings
from app.tools import sql_tool

MONTH_WORDS = {
    **{name.lower(): number for number, name in enumerate(calendar.month_name) if name},
    **{name.lower(): number for number, name in enumerate(calendar.month_abbr) if name},
    "sept": 9,
}
_MONTH = "|".join(sorted(MONTH_WORDS, key=len, reverse=True))
_YEAR = r"20\d\d"

_FUTURE = re.compile(
    r"\b(?:next (?:week|month|quarter|year)|forecast\w*|predict\w*|projection\w*|projected|"
    r"future|will|expected|going to)\b")
_POLICY = re.compile(
    r"\b(?:polic(?:y|ies)|sops?|procedures?|rules?|process(?:es)?|approv\w*|requir\w*|re-?order\w*|"
    r"thresholds?|re-?stock\w*|replenish\w*|receiving|inspect\w*|reconcil\w*|procure\w*|purchas\w*|"
    r"quot(?:e|es|ation|ations)|escalat\w*|cycle counts?|evaluat\w*|reviewed|reviews?|document(?:s|ed|ation)?|"
    r"violat\w*|compl(?:y|ies|iance)|variances?|discrepanc\w*|should|must|allowed|permitted|guidelines?|"
    r"steps|handled?|responsib\w*|audit\w*|retain\w*|retention|minimum stock|maximum stock|workflow|"
    r"governance|conflicts? of interest|safety|incident\w*|damaged|defect\w*|return(?:s|ed)?|refunds?|"
    r"onboard\w*|access|how (?:long|soon|often)|what happens|can (?:we|i) (?!see|get|have|view|know)\w+|can [a-z -]+ be|password\w*|hazard\w*|protective equipment|ppe)\b")
_EXCLUDING = re.compile(
    r"\b(?:excluding|exclude|except(?: for)?|without|other than|apart from|not including|but not(?: for| in| from)?|minus)\b")
_LIST_GAP = re.compile(r"(?:\s|,|&|\b(?:and|or|nor|the|any)\b)*")
_CLAUSE = re.compile(
    r"[?;]+|,?\s+(?:and|also|then)\s+(?=(?:does|do|did|is|are|was|were|what|which|who|how|should|can|must|when|"
    r"explain|summari[sz]e|tell)\b)", re.IGNORECASE)
_UNRECORDED = re.compile(
    r"\b(profit\w*|margins?|ebitda|customers?|clients?|employees?|staff|headcount|salar(?:y|ies)|payroll|"
    r"budgets?|tax(?:es)?|vat|discounts?|deliver(?:y|ies)|lead times?|share price|stock price|cash flow|"
    r"market share|complaints?|invoices?|website|traffic)\b")

_DIRECTION_WORDS = (
    r"chang(?:e|ed|es|ing)|increas(?:e|ed|es|ing)|decreas(?:e|ed|es|ing)|gr[eo]w(?:n|th|ing|s)?|"
    r"declin(?:e|ed|es|ing)|drop(?:ped|s)?|f[ae]ll(?:en|s)?|r[io]se[ns]?|(?:went|go|gone|goes) (?:up|down)|"
    r"up or down|down or up|(?:up|down) (?:from|on|compared)")
# What happened to an order after it was placed is not recorded.
_STATUS = re.compile(
    r"\b(?:how many|number of|count of|how much)\b.*\b(?:orders?|units?|sales|products?|items?|shipments?|stock|goods)\b.*"
    r"\b(refunded|returned|cancell?ed|damaged|shipped|delivered|late|rejected|approved|lost|stolen|scrapped|pending)\b")
_DIRECTION = re.compile(rf"\b(?:{_DIRECTION_WORDS})\b")
_CHANGE = re.compile(
    rf"\b(?:{_DIRECTION_WORDS}|percent(?:age)?|rate|compar(?:e|ed|es|ing|ison)|versus|vs|"
    r"differ(?:s|ed|ence)?|higher|lower|more|less|better|worse|than|against)\b|%")
_HIGH = r"highest|most|top|best|largest|biggest|greatest|maximum|max|leading|strongest"
_LOW = r"lowest|least|worst|smallest|bottom|minimum|min|fewest|weakest"
_NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_COUNT = rf"\d{{1,2}}|{'|'.join(_NUMBER_WORDS)}"

# Each dimension: (singular words, plural words).
_DIMENSION_WORDS = {
    "month": ("month", "months"),
    "quarter": ("quarter", "quarters"),
    "year": ("year", "years"),
    "category": ("product category|category|product type", "product categories|categories|product types"),
    "product": ("product|item", "products|items"),
    "region": ("sales region|region|market", "sales regions|regions|markets"),
    "warehouse": ("warehouse|site", "warehouses|sites"),
    "vendor": ("vendor|supplier", "vendors|suppliers"),
    "location": ("vendor location|location|country", "vendor locations|locations|countries"),
    "contract_type": ("contract type|type of contract", "contract types|types of contract"),
    "payment_terms": ("payment term", "payment terms"),
}
_ADVERBS = {
    r"month (?:by|to) month|monthly": "month",
    r"quarterly|quarter by quarter": "quarter",
    r"yearly|annual(?:ly)?|year by year": "year",
    r"regional(?:ly)?": "region",
}

# Words that cannot change which rows are counted or how. Anything else that is
# left over makes the question unclear.
_FILLER = frozenset("""
a an the of in on at by for from to with and or is are was were be been do does did has have had our we us
i me my you your it its this that these those there they them their what whats which how much many
show tell who give list display find get calculate compute work out report provide see know want need like can could would
please total overall combined altogether sum amount amounts value values figure figures number numbers count
all everything entire whole full company business data database records recorded record table
during over period time date dates within between through throughout across each respectively both same
made make makes making generated generate earned earn brought bring came come coming held hold holds holding kept
place places placed supply supplies supplied go goes went gone achieve achieved contribute contributed book booked
register registered exist exists existing listed look looking say stand stands doing roughly approximately really actually
sold sell selling sales sale performance performing result results summary summarize summarise overview
breakdown break split broken down added analysis analyze analyse trend trends trending rank ranked ranking order ordered sorted
currently current about exactly just also then so far ever when why reason explain happened
happen quick question hi hello hey thanks s t re ve d m as up if any using based according
dollars dollar usd money terms term contract contracts type types category categories
""".split())


@dataclass
class Vocabulary:
    """Names that really occur in the data, each with the pattern that recognises it."""
    values: dict[str, dict[str, str]] = field(default_factory=dict)
    coverage: dict[str, tuple[date, date]] = field(default_factory=dict)


@dataclass
class Reading:
    """What the agent will do with one question."""
    tools: list[str]
    spec: QuerySpec | None = None
    calc_ops: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Set when nothing can be answered: a plain sentence for the user.
    message: str | None = None
    # True when the wording, not missing data, was the problem. A model may try again.
    unclear: bool = False
    # True when the question changed the query of the question before it.
    follow_up: bool = False
    # The kind of refusal, for the dashboard. The message itself may repeat words of the question.
    reason: str = ""


@dataclass
class Mention:
    """One date expression and its place in the question."""
    kind: Literal["day", "month", "quarter", "half", "year", "fixed"]
    number: int = 0
    day: int = 0
    year: int | None = None
    fixed: Period | None = None
    start: int = 0
    end: int = 0

    def period(self, year: int | None = None) -> Period:
        if self.fixed:
            return self.fixed
        year = self.year or year
        assert year is not None
        if self.kind == "day":
            try:
                day = date(year, self.number, self.day)
            except ValueError:
                raise SpecError("That date does not exist.") from None
            return Period(start=day, end=day, label=f"{day.day} {calendar.month_name[day.month]} {year}")
        if self.kind == "month":
            return _span(year, self.number, 1, f"{calendar.month_name[self.number]} {year}")
        if self.kind == "quarter":
            return _span(year, self.number * 3 - 2, 3, f"Q{self.number} {year}")
        if self.kind == "half":
            return _span(year, self.number * 6 - 5, 6, f"H{self.number} {year}")
        return _span(year, 1, 12, str(year))


def _span(year: int, month: int, months: int, label: str) -> Period:
    last = month + months - 1
    return Period(
        start=date(year, month, 1), end=date(year, last, calendar.monthrange(year, last)[1]), label=label)


def _shift_month(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _days(start: date, end: date) -> Period:
    label = start.isoformat() if start == end else f"{start.isoformat()} to {end.isoformat()}"
    return Period(start=start, end=end, label=label)


def _outside(coverage: tuple[date, date]) -> str:
    return f"The records cover {coverage[0].isoformat()} to {coverage[1].isoformat()}."


def _to_count(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBER_WORDS[word]


def today() -> date:
    return date.today()


# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------
_SYNONYMS = {
    "asia pacific": r"asia[ -]pacific|apac", "latin america": r"latin american?|latam",
    "north america": r"north american?", "europe": r"europe(?:an)?", "usa": r"usa|united states|american",
    "germany": r"german(?:y)?", "china": r"china|chinese", "brazil": r"brazil(?:ian)?", "india": r"india(?:n)?",
    "mexico": r"mexico|mexican", "canada": r"canad(?:a|ian)", "spain": r"spain|spanish", "poland": r"poland|polish",
    "vietnam": r"vietnam(?:ese)?", "electronics": r"electronics?", "raw materials": r"raw materials?",
    "components": r"components?", "finished goods": r"finished goods?|finished products?",
}
# A data load in another process shows up after this many seconds.
_VOCABULARY_SECONDS = 300
_vocabulary_cache: dict[str, tuple[float, Vocabulary]] = {}


def load_vocabulary() -> Vocabulary:
    """Read the known names and date ranges from the database, and keep them for a few minutes."""
    key = settings.readonly_database_url
    loaded, cached = _vocabulary_cache.get(key, (0.0, None))
    if cached and time.monotonic() - loaded < _VOCABULARY_SECONDS:
        return cached
    if not sql_tool.execute_select("SELECT 1")["success"]:
        # Without the names, a question would be misread instead of refused.
        raise RuntimeError("The business data cannot be read")

    def rows(query: str) -> list[tuple]:
        result = sql_tool.execute_select(query)
        return result["rows"] if result.get("success") else []

    def literal(name: str) -> str:
        return re.escape(name.lower()).replace(r"\ ", " ")

    vocabulary = Vocabulary()

    def add(dimension: str, names: Iterable[Any]) -> None:
        patterns = vocabulary.values.setdefault(dimension, {})
        for name in names:
            if name:
                patterns[str(name)] = _SYNONYMS.get(str(name).lower(), literal(str(name)))

    for table, column in (
        ("sales", "category"), ("sales", "region"), ("inventory", "category"), ("vendors", "category"),
        ("vendors", "location"), ("vendors", "contract_type"), ("vendors", "payment_terms"),
    ):
        add(column, (row[0] for row in rows(f"SELECT DISTINCT {column} FROM {table}")))
    products = vocabulary.values.setdefault("product", {})
    for code, name in rows(
        "SELECT product_id, product_name FROM sales UNION SELECT product_id, product_name FROM inventory"
    ):
        products[name] = f"{literal(name)}s?|{re.escape(code.lower())}"
    warehouses = vocabulary.values.setdefault("warehouse", {})
    for (name,) in rows("SELECT DISTINCT warehouse FROM inventory"):
        if name:
            letter = re.escape(name.lower().removeprefix("wh-"))
            warehouses[name] = (
                f"wh[- ]?{letter}|warehouse {letter}" if name.lower().startswith("wh-") else literal(name))
    vendors = vocabulary.values.setdefault("vendor", {})
    for code, name in rows("SELECT vendor_id, vendor_name FROM vendors"):
        # The reader drops full stops, so "Supply Co. 7" arrives as "supply co  7".
        vendors[name] = f"{literal(name.replace('.', ''))}|{re.escape(code.lower())}"
    for table in ("sales", "inventory"):
        found = rows(f"SELECT MIN(date), MAX(date) FROM {table}")
        if found and found[0][0]:
            vocabulary.coverage[table] = (date.fromisoformat(found[0][0]), date.fromisoformat(found[0][1]))
    if products:
        _vocabulary_cache.clear()
        _vocabulary_cache[key] = (time.monotonic(), vocabulary)
    return vocabulary


# ---------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------
@lru_cache(maxsize=4096)
def _flexible(pattern: str) -> re.Pattern[str]:
    """Match whole words, and let a space in the pattern stand for any gap.

    One question tries about 600 phrases, more than Python's own cache holds, so without this cache each question
    would compile them all again.
    """
    return re.compile(r"(?<!\w)(?:" + re.sub(r" (?![+*?])", r"\\s+", pattern) + r")(?!\w)")


class Reader:
    """Blanks out understood phrases in one question. Positions never move."""

    def __init__(self, question: str, vocabulary: Vocabulary) -> None:
        text = question.lower().replace("’", "'").replace("–", "-").replace("—", "-")
        text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
        text = re.sub(r"\by(?:/|-o-|o)y\b|\byear[- ](?:over|on)[- ]year\b", "year over year", text)
        text = re.sub(r"\bm(?:/|-o-|o)m\b|\bmonth[- ](?:over|on)[- ]month\b", "month over month", text)
        self.text = re.sub(r"\.(?!\d)|[?!\"“”()\[\]:]|'s\b|'", " ", text)
        self.vocabulary = vocabulary
        self.notes: list[str] = []

    def find(self, pattern: str) -> re.Match[str] | None:
        return _flexible(pattern).search(self.text)

    def take(self, pattern: str) -> re.Match[str] | None:
        """Find a phrase and blank it out."""
        match = self.find(pattern)
        if match:
            self.blank(match.start(), match.end())
        return match

    def blank(self, start: int, end: int) -> None:
        self.text = self.text[:start] + " " * (end - start) + self.text[end:]

    def take_exclusions(self) -> dict[str, list[str]]:
        """Take the names that follow "except", "without" and so on. A word without a known name stays in the text."""
        names: dict[str, list[str]] = {}
        position = 0
        while match := _EXCLUDING.search(self.text, position):
            position, end = match.end(), match.end()
            while True:
                gap = _LIST_GAP.match(self.text, end)
                start = gap.end() if gap else end
                known = [
                    (found.end(), dimension, value)
                    for dimension in ("vendor", "product", "warehouse", "region", "category", "location")
                    for value, pattern in self.vocabulary.values.get(dimension, {}).items()
                    if (found := _flexible(pattern).match(self.text, start))]
                if not known:
                    break
                end, dimension, value = max(known)
                names.setdefault(dimension, []).append(value)
            if end > position:
                self.blank(match.start(), end)
        return names

    def take_names(self) -> dict[str, list[str]]:
        """Take the products, regions, vendors and so on that the question names."""
        found: list[tuple[int, str, str]] = []
        for dimension in ("vendor", "product", "warehouse", "region", "category", "payment_terms",
                          "contract_type", "location"):
            for value, pattern in self.vocabulary.values.get(dimension, {}).items():
                if dimension == "contract_type":
                    if not self.find(r"contracts?|vendors?|suppliers?"):
                        continue
                    pattern = rf"(?:{pattern})(?:[- ]price)?"
                    if value.lower() == "term":
                        pattern = r"term(?= contracts?|-| and| or| vendors?| suppliers?)"
                elif dimension == "payment_terms":
                    pattern = re.sub(r"^net ", "net[- ]?", pattern)
                match = self.take(pattern)
                if match:
                    found.append((match.start(), dimension, value))
                    while self.take(pattern):
                        pass
        names: dict[str, list[str]] = {}
        for _, dimension, value in sorted(found):
            names.setdefault(dimension, []).append(value)
        return names

    def take_threshold(self) -> tuple[str, float, str] | None:
        match = self.take(
            r"(?P<op>over|above|more than|greater than|higher than|exceeding|exceeds?|at least|under|below|"
            r"less than|lower than|fewer than|at most|up to|>=|<=|>|<) ?(?!20\d\d\b)\$? ?"
            r"(?P<value>\d+(?:\.\d+)?) ?(?P<scale>k|thousand|m|million)?(?P<unit> units| pieces| stars)?")
        if not match:
            return None
        op = {
            "at least": ">=", ">=": ">=", "at most": "<=", "up to": "<=", "<=": "<=", "under": "<",
            "below": "<", "less than": "<", "lower than": "<", "fewer than": "<", "<": "<",
        }.get(re.sub(r"\s+", " ", match["op"]), ">")
        scale = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}.get(match["scale"] or "", 1)
        return op, float(match["value"]) * scale, (match["unit"] or "").strip()

    def take_dates(self) -> list[Mention]:
        mentions: list[Mention] = []

        def take_all(pattern: str, build: Callable[[re.Match[str]], Mention]) -> None:
            while match := self.take(pattern):
                mention = build(match)
                mention.start, mention.end = match.start(), match.end()
                mentions.append(mention)

        def year(match: re.Match[str]) -> int | None:
            return int(match["y"]) if match["y"] else None

        # "may" is usually a verb. Read it as a month only beside a word that fits a month.
        if not self.find(
            r"(?:in|for|during|of|from|to|and|since|through|until|between|before|after|vs|versus|than|with|by) may"
            rf"|may (?:{_YEAR}|revenue|sales|orders|inventory|and|to|vs)"
        ):
            self.take("may")

        ordinals = {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4}
        then_year = rf"(?:,? (?:of |in )?(?P<y>{_YEAR}))?"
        take_all(r"(?P<y>20\d\d)-(?P<m>0[1-9]|1[0-2])-(?P<d>[0-3]\d)",
                 lambda m: Mention("day", int(m["m"]), int(m["d"]), year(m)))
        take_all(r"(?P<y>20\d\d)-(?P<m>0[1-9]|1[0-2])|(?P<m2>0?[1-9]|1[0-2])/(?P<y2>20\d\d)",
                 lambda m: Mention("month", int(m["m"] or m["m2"]), year=int(m["y"] or m["y2"])))
        take_all(rf"(?P<d>[0-3]?\d)(?:st|nd|rd|th)?(?: of)? (?P<m>{_MONTH}){then_year}",
                 lambda m: Mention("day", MONTH_WORDS[m["m"]], int(m["d"]), year(m)))
        take_all(rf"(?P<m>{_MONTH}) (?P<d>[0-3]?\d)(?:st|nd|rd|th)?{then_year}",
                 lambda m: Mention("day", MONTH_WORDS[m["m"]], int(m["d"]), year(m)))
        take_all(rf"(?P<m>{_MONTH}){then_year}", lambda m: Mention("month", MONTH_WORDS[m["m"]], year=year(m)))
        take_all(rf"(?P<y>{_YEAR})[- ]?q(?P<q>[1-4])", lambda m: Mention("quarter", int(m["q"]), year=year(m)))
        # "The last quarter of 2025" is Q4 2025. Without a year it is relative to today, see below.
        of_year = rf"(?: of| in)? (?:the )?(?:year )?(?P<y>{_YEAR})"
        take_all(rf"(?P<o>first|last|final) (?P<unit>month|quarter|half){of_year}", lambda m: Mention(
            cast(Any, m["unit"]), 1 if m["o"] == "first" else {"month": 12, "quarter": 4, "half": 2}[m["unit"]], year=year(m)))
        take_all(rf"(?P<o>first|last|final) (?P<n>{_COUNT}) months{of_year}", self._part_of_year)
        take_all(rf"(?:q(?P<q>[1-4])|(?P<o>{'|'.join(ordinals)}) quarter){then_year}",
                 lambda m: Mention("quarter", int(m["q"] or ordinals[m["o"] or "first"]), year=year(m)))
        take_all(rf"(?:h(?P<q>[12])|(?P<o>first|second|1st|2nd) half){then_year}",
                 lambda m: Mention("half", int(m["q"] or ordinals[m["o"] or "first"]), year=year(m)))
        take_all(rf"(?:(?:the )?(?:calendar )?year )?(?P<y>{_YEAR})", lambda m: Mention("year", year=year(m)))
        take_all(r"(?P<which>this|current|last|past) (?P<unit>week|month|quarter|year)", self._relative)
        take_all(r"(?:last|past|previous) (?P<n>\d+) (?P<unit>days?|weeks?|months?)", self._last_n)
        take_all("today", lambda m: Mention("fixed", fixed=_days(today(), today())))
        take_all("yesterday", lambda m: Mention(
            "fixed", fixed=_days(today() - timedelta(days=1), today() - timedelta(days=1))))
        return sorted(mentions, key=lambda mention: mention.start)

    @staticmethod
    def _part_of_year(match: re.Match[str]) -> Mention:
        count, year = _to_count(match["n"]), int(match["y"])
        if not 1 <= count <= 12:
            raise SpecError("A year has 12 months.")
        first = 1 if match["o"] == "first" else 13 - count
        months = f"{calendar.month_name[first]} {year} to {calendar.month_name[first + count - 1]} {year}"
        return Mention("fixed", fixed=_span(year, first, count, months))

    @staticmethod
    def _relative(match: re.Match[str]) -> Mention:
        now, back = today(), int(match["which"] in {"last", "past"})
        if match["unit"] == "year":
            return Mention("year", year=now.year - back)
        if match["unit"] == "month":
            first = _shift_month(now, -back)
            return Mention("month", first.month, year=first.year)
        if match["unit"] == "quarter":
            first = _shift_month(now, -3 * back)
            return Mention("quarter", (first.month + 2) // 3, year=first.year)
        monday = now - timedelta(days=now.weekday() + 7 * back)
        return Mention("fixed", fixed=_days(monday, monday + timedelta(days=6)))

    @staticmethod
    def _last_n(match: re.Match[str]) -> Mention:
        count, now = int(match["n"]), today()
        if not 1 <= count <= 730:
            raise SpecError("That time span is not supported.")
        if match["unit"].startswith("month"):
            # The last N complete calendar months.
            return Mention("fixed", fixed=_days(_shift_month(now, -count), now.replace(day=1) - timedelta(days=1)))
        days = count * (7 if match["unit"].startswith("week") else 1)
        return Mention("fixed", fixed=_days(now - timedelta(days=days - 1), now))


def named_values(question: str, vocabulary: Vocabulary | None = None) -> dict[str, list[str]]:
    return Reader(question, vocabulary or load_vocabulary()).take_names()


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------
def _previous(period: Period, unit: str | None) -> Period:
    """The equally long period just before this one, or the one a named unit earlier."""
    months = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month + 1
    whole = period.start.day == 1 and (period.end + timedelta(days=1)).day == 1
    back = {"year": 12, "quarter": 3, "month": 1}.get(unit or "", months)
    if not whole or months not in {1, 3, 6, 12} or back < months:
        raise SpecError("Name both periods you want to compare.")
    start = _shift_month(period.start, -back)
    if months == 12:
        return Mention("year", year=start.year).period()
    if months == 1:
        return Mention("month", start.month, year=start.year).period()
    if months == 3:
        return Mention("quarter", (start.month + 2) // 3, year=start.year).period()
    return Mention("half", (start.month + 5) // 6, year=start.year).period()


def _join_ranges(
    mentions: list[Mention], original: str, comparing: bool,
) -> list[tuple[Mention, Mention | None]]:
    """Turn neighbours such as "June to July" into one range, unless they are being compared."""
    words = {"-", "through", "thru", "until", "till", "up to"}
    if not comparing or len(mentions) > 2:
        words.add("to")
    joined: list[tuple[Mention, Mention | None]] = []
    index = 0
    while index < len(mentions):
        first = mentions[index]
        if index + 1 < len(mentions):
            second = mentions[index + 1]
            gap = original[first.end:second.start].strip(" ,")
            between = not comparing and gap == "and" and original[:first.start].rstrip().endswith("between")
            if gap in words or between:
                joined.append((first, second))
                index += 2
                continue
        joined.append((first, None))
        index += 1
    return joined


def _open_range(
    reader: Reader, original: str, mention: Mention, coverage: tuple[date, date],
) -> Period | None:
    """Read "since March 2026", "before June 2025" and "March 2026 onwards"."""
    lead = re.search(r"\b(since|after|before|until|through|up to|by|starting(?: in| from)?|beginning(?: in)?)\s*$",
                     original[:mention.start])
    trail = re.match(r"\s*(onwards?|and later|or later)\b", original[mention.end:])
    if not lead and not trail:
        return None
    if mention.year is None and not mention.fixed:
        raise SpecError("Name the year as well, because the records cover more than one year.")
    if lead:
        reader.blank(lead.start(1), lead.end(1))
    if trail:
        reader.blank(mention.end + trail.start(1), mention.end + trail.end(1))
    named, word = mention.period(), lead[1] if lead else "since"
    if word == "before":
        start, end, label = coverage[0], named.start - timedelta(days=1), f"before {named.label}"
    elif word in {"until", "through", "up to", "by"}:
        start, end, label = coverage[0], named.end, f"up to {named.label}"
    elif word == "after":
        start, end, label = named.end + timedelta(days=1), coverage[1], f"after {named.label}"
    else:
        start, end, label = named.start, coverage[1], f"since {named.label}"
    if start > end:
        raise SpecError(_outside(coverage))
    return Period(start=start, end=end, label=label)


def _read_periods(
    reader: Reader, coverage: tuple[date, date], comparing: bool,
) -> tuple[list[Period], list[tuple[int, int]]]:
    """Return the periods in the question and which of them to compare."""
    unit = None
    for name in ("year", "month"):
        if reader.take(f"{name} over {name}"):
            unit = name
    shift = reader.take(r"(?:the )?(?:previous|prior|preceding) (?P<a>month|quarter|year)|"
                        r"(?:the )?(?P<b>month|quarter|year) (?:before|earlier)")
    if shift:
        unit = shift["a"] or shift["b"]
    original = reader.text
    mentions = reader.take_dates()
    if not mentions:
        if unit:
            raise SpecError("Name the period you want to compare.")
        return [], []
    comparing = comparing or unit is not None
    wants_previous = unit is not None or bool(_DIRECTION.search(original))

    joined = _join_ranges(mentions, original, comparing)
    if len(mentions) == 1:
        open_range = _open_range(reader, original, mentions[0], coverage)
        if open_range:
            return [open_range], []
    for word in ("between", "from"):
        reader.take(word)

    # A year on its own beside a month means that month in that year:
    # "July revenue for 2025 and 2026", "July 2025 compared with 2026".
    years: list[int] = []
    months = [m for m in mentions if m.kind in {"month", "quarter", "half"}]
    bare_years = [m.year for m in mentions if m.kind == "year" and m.year]
    # "2025 and Q1 2026" names the whole year first, so there the year stands for itself.
    separate = all(m.year for m in months) and mentions[0].kind == "year"
    if months and bare_years and not separate and all(end is None for _, end in joined):
        joined = [(m, None) for m in months]
        if all(m.year for m in months):
            joined += [(Mention(months[0].kind, months[0].number, year=year), None) for year in bare_years]
        else:
            years = bare_years

    # "June and July 2025": June takes the year that follows it, otherwise the one before it.
    inherited: set[int] = set()
    ordered = [mention for pair in joined for mention in pair if mention]
    if not years:
        known = [m.year for m in ordered]
        for position, mention in enumerate(ordered):
            if mention.year is None and not mention.fixed:
                later = next((y for y in known[position + 1:] if y), None)
                mention.year = later or next((y for y in reversed(known[:position]) if y), None)
                inherited.add(id(mention))
    no_year = any(m.year is None and not m.fixed for m in ordered)
    if no_year and not years:
        years = list(range(coverage[0].year, coverage[1].year + 1))
        if len(years) > 1:
            reader.notes.append("The question does not name a year, so each year is shown separately.")

    def build(start: Mention, end: Mention | None, year: int | None) -> Period:
        first = start.period(year)
        if end is None:
            return first
        last = end.period(year)
        if last.end < first.start and id(end) in inherited and last.start.day == 1:
            # "November 2025 to February" runs into the next year.
            last = Mention(end.kind, end.number, end.day, last.end.year + 1).period()
        if last.end < first.start:
            raise SpecError("The period ends before it starts.")
        return Period(start=first.start, end=last.end, label=f"{first.label} to {last.label}")

    groups = [[build(start, end, year) for start, end in joined] for year in (years if no_year else [None])]
    if no_year and unit == "year" and len(joined) == 1:
        # "July, year over year" compares the years with each other.
        groups, unit = [[period for group in groups for period in group]], None

    first_month = coverage[0].replace(day=1)
    last_day = _shift_month(coverage[1], 1) - timedelta(days=1)
    periods: list[Period] = []
    pairs: list[tuple[int, int]] = []
    skipped: list[str] = []
    for group in groups:
        group = sorted({(p.start, p.end): p for p in group}.values(), key=lambda p: (p.start, p.end))
        if comparing and len(group) == 1 and wants_previous:
            earlier = _previous(group[0], unit)
            if earlier.start < first_month:
                skipped.append(group[0].label)
                continue
            group = [earlier, *group]
        if comparing:
            pairs.extend((len(periods) + i, len(periods) + i + 1) for i in range(len(group) - 1))
        periods.extend(group)
    if skipped and not periods:
        raise SpecError(f"There is nothing before {skipped[0]} to compare with. {_outside(coverage)}")
    if skipped:
        reader.notes.append(f"{', '.join(skipped)} has no earlier records to compare with.")
    for period in periods:
        if period.start < first_month or period.start > coverage[1]:
            raise SpecError(_outside(coverage))
        if period.end > last_day:
            reader.notes.append(f"Records end on {coverage[1].isoformat()}.")
    return periods, pairs


# ---------------------------------------------------------------------------
# Figures, groups and leftovers
# ---------------------------------------------------------------------------
def _read_metrics(reader: Reader, names: dict[str, list[str]]) -> list[str]:
    """Find the figures asked for, in the order they were named."""
    stock = bool("warehouse" in names or reader.find(r"inventory|stock|stocked|warehouses?|on hand|in storage"))
    vendors = bool({"location", "contract_type", "payment_terms", "vendor"} & names.keys()
                   or reader.find(r"vendors?|suppliers?"))
    found: list[tuple[int, str]] = []

    def look(metric: str, pattern: str) -> None:
        match = reader.take(pattern)
        if match:
            found.append((match.start(), metric))

    average = r"(?:average|avg|mean|typical)"
    count = r"(?:how many|number of|count of|count|total)"
    sale = r"(?:order|sale|transaction)"
    look("average_order_value",
         rf"{average} (?:sales )?(?:{sale}|basket)(?: (?:value|size|amount|revenue))?"
         rf"|{average} (?:sales revenue|revenue|sales|value|amount)(?: (?:per|of|for) (?:an? |each |single )?(?:sales )?{sale})?"
         rf"|(?:revenue|sales|value) per (?:sales )?{sale}|aov")
    look("average_unit_cost",
         rf"(?:{average} )?(?:inventory )?(?:unit costs?|costs? per unit)|{average} (?:inventory )?costs?")
    look("average_unit_price", rf"(?:{average} )?(?:(?:selling|sales|unit) prices?|prices? per unit|prices?)")
    look("average_rating", rf"(?:{average} )?(?:(?:vendor|supplier) )?(?:ratings?|rated|scores?)")
    look("revenue", r"(?:total )?(?:sales )?(?:revenues?|rev|turnover)")
    look("inventory_cost",
         r"(?:total )?(?:recorded )?(?:inventory|stock) (?:costs?|values?|spend|spending|expenses?)"
         r"|(?:costs?|value|worth) of (?:(?:the|our|all|recorded) )*(?:inventory|stock)|(?:total )?costs?")
    if stock:
        look("inventory_cost", "worth|spent|spend")
    if stock or ("vendor" in names and not found):
        look("products_stocked", rf"{count} (?:of )?(?:different |distinct |unique )?products")
        if reader.find(rf"{count} (?:inventory |stock )?(?:records|entries|receipts)"):
            look("inventory_records", r"(?:inventory |stock )?(?:records|entries|receipts)")
        look("inventory_quantity",
             r"(?:total )?(?:recorded )?(?:(?:inventory|stock) )?(?:units|quantity|quantities|pieces)"
             r"(?: (?:of|in) (?:inventory|stock)| on hand| stocked| held)?")
    elif not vendors:
        look("products_sold", rf"{count} (?:of )?(?:different |distinct |unique )?products")
        look("units_sold",
             r"(?:total )?(?:units|quantity|quantities|pieces|items|sales volume|volume)(?: sold| ordered)?")
    if vendors and not stock:
        look("vendor_count", rf"(?:vendor|supplier) count|{count} (?:of )?(?:(?:our|the|all) )*(?:vendors|suppliers)")
    if not stock:
        look("orders", rf"{count} (?:sales orders?|orders|transactions)(?: placed)?|(?:how many|number of) sales"
                       r"|(?:order|transaction) (?:count|volume)|sales orders|orders(?: placed)?|transactions")

    if not found and not stock and not vendors:
        best = reader.find(r"(?:best|top|worst)[- ]?(?:selling|sellers?)|s(?:ells?|old) the (?:most|least)")
        if best:
            found.append((best.start(), "units_sold"))
        elif "product" in names and reader.find("how many") and reader.find("sell|sold"):
            found.append((0, "units_sold"))
        elif reader.find("how much|what did") and reader.find("sell|sold|earn|earned|make|made|generated?|bring|brought"):
            found.append((0, "revenue"))
        elif reader.find("sales") and reader.find(r"summary|summari[sz]e|overview"):
            found = [(0, "revenue"), (1, "orders"), (2, "units_sold")]
        else:
            look("revenue", r"(?:total )?sales")
    if not found and (stock or vendors):
        if stock and "product" in names and reader.find("how many"):
            return ["inventory_quantity"]
        if not reader.find(r"summary|summari[sz]e|overview|levels?|position|snapshot|status|how much|most|least|breakdown|split"):
            return []
        reader.take(r"levels?|position|snapshot|status")
        if not stock:
            return ["vendor_count"] if reader.find("most|least|breakdown|split") else ["vendor_count", "average_rating"]
        if reader.find("most|least|how much"):
            return ["inventory_quantity"]
        return ["inventory_records", "products_stocked", "inventory_quantity", "inventory_cost"]
    return list(dict.fromkeys(name for _, name in sorted(found)))


def _read_groups(reader: Reader) -> tuple[list[str], str | None, int | None]:
    """Find the grouping, the ranking direction and how many rows to keep."""
    groups: list[tuple[int, str]] = []
    plural = False
    order: str | None = None
    limit: int | None = None

    def add(name: str, position: int, many: bool) -> None:
        nonlocal plural
        if name not in {group for _, group in groups}:
            groups.append((position, name))
            plural = plural or many

    seller = reader.take(r"(?P<how>best|top|worst)[- ]?(?:selling|sellers?)|s(?:ells?|old) the (?P<most>most|least)")
    if seller:
        order = "asc" if seller["how"] == "worst" or seller["most"] == "least" else "desc"
    counted = reader.take(rf"(?P<n>{_COUNT})(?= (?:{_HIGH}|{_LOW}))")
    ranked = reader.take(rf"(?P<word>{_HIGH}|{_LOW})(?: (?P<n>{_COUNT}))?")
    if ranked:
        order = "asc" if re.fullmatch(_LOW, ranked["word"]) else "desc"
    for match in (counted, ranked):
        if match and match["n"]:
            limit = _to_count(match["n"])

    # Longer names first, so that "product category" is not read as "product".
    for name in ("category", "location", "contract_type", "payment_terms", "product", "region", "warehouse",
                 "vendor", "month", "quarter", "year"):
        one, many = _DIMENSION_WORDS[name]
        asked = reader.take(
            rf"(?:which|what) (?:of (?:our|the) )?(?:(?P<n>{_COUNT}) )?(?:(?P<many>{many})|(?:{one}))")
        if asked:
            add(name, asked.start(), bool(asked["many"]))
            if asked["n"]:
                limit = _to_count(asked["n"])
            continue
        grouped = reader.take(
            r"(?:broken down by|split by|grouped by|group by|breakdown by|by|per|for each|in each|for every|"
            rf"in every|each|every|across|for all|in all|among)(?: (?:the|our|all|different|individual))* (?:{many}|{one})"
            rf"|(?:rank|compare|list|show)(?: (?:the|our|all))* (?:{many})|(?:{one}) breakdown")
        if grouped:
            add(name, grouped.start(), True)
            continue
        following = ranked or seller
        if following and not groups:
            # "top 5 products", "the highest rated vendor": the group follows the ranking word.
            match = reader.find(rf"(?P<many>{many})|(?:{one})")
            if match and match.start() >= following.start() and not reader.text[following.end():match.start()].strip():
                reader.blank(match.start(), match.end())
                add(name, match.start(), bool(match["many"]))
    for pattern, name in _ADVERBS.items():
        match = reader.take(pattern)
        if match:
            add(name, match.start(), True)
    if groups:
        # "by category and region": the second name follows the first directly.
        for name, (one, many) in _DIMENSION_WORDS.items():
            match = reader.find(rf"and (?:by )?(?:{many}|{one})")
            if match and match.start() > min(groups)[0]:
                reader.blank(match.start(), match.end())
                add(name, match.start(), True)
    if order and limit is None and groups and not plural:
        limit = 1
    return [name for _, name in sorted(groups)], order, limit


def _leftover(reader: Reader, table: str, names: dict[str, list[str]], groups: list[str]) -> list[str]:
    """Return the words that nothing above explained."""
    relevant = {*names, *groups}
    if "category" in names:
        relevant.add("product")
    relevant |= {"vendors": {"vendor", "contract_type", "payment_terms", "location"},
                 "inventory": {"warehouse"}}.get(table, set())
    allowed = {word for name in relevant for phrase in _DIMENSION_WORDS[name]
               for option in phrase.split("|") for word in option.split()}
    if table == "inventory":
        allowed |= {"inventory", "stock", "stocked", "hand", "storage"}
    return [
        word for word in re.findall(r"[a-z0-9%<>=+*/&-]+", reader.text)
        if word.strip("-&") and word not in _FILLER and word not in allowed and not _CHANGE.fullmatch(word)
    ]


# ---------------------------------------------------------------------------
# Whole questions
# ---------------------------------------------------------------------------
def refuse(message: str, unclear: bool = False, reason: str = "") -> Reading:
    return Reading(tools=[], message=message, unclear=unclear,
                   reason=reason or ("unclear_wording" if unclear else "not_in_the_data"))


def _read_arithmetic(question: str) -> Reading | None:
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", question.lower()).replace("$", "")
    number = r"(-?\d+(?:\.\d+)?)"
    lead = r"\s*(?:what is|what's|calculate|compute|work out|find)?\s*(?:the )?"
    of = re.fullmatch(rf"{lead}{number}\s*(?:%|percent) of {number}[\s?.]*", text)
    change = re.fullmatch(
        rf"{lead}percent(?:age)? (?:change|increase|decrease|growth) (?:from|between) {number} (?:to|and) {number}[\s?.]*",
        text)
    if not of and not change:
        return None
    op, match = ("percentage_of", of) if of else ("percentage_change", change)
    assert match is not None
    return Reading(["calculator"], calc_ops=[{"op": op, "args": [float(match[1]), float(match[2])]}])


def _read_data(clause: str, vocabulary: Vocabulary) -> Reading | None:
    """Read one clause as a data question. None means that it names no figure."""
    reader = Reader(clause, vocabulary)
    exclude = reader.take_exclusions()
    names = reader.take_names()
    threshold_words = reader.take_threshold()
    trending = bool(reader.find(r"trends?|trending|over time"))
    sharing = reader.find(r"(?:percent(?:age)?|share|proportion) of|(?:what|which) (?:share|proportion)")
    comparing = bool(_CHANGE.search(reader.text))
    by_time = trending or bool(reader.find(
        r"monthly|quarterly|(?:by|per|each|every) (?:month|quarter|year)|month by month"
        r"|(?:which|what) (?:months?|quarters?|years?)"))
    average_of_periods = reader.find(
        r"average (?:monthly|quarterly|yearly|annual)|average [a-z ]*per (?:month|quarter|year)")
    unrecorded = _UNRECORDED.search(reader.text)

    metrics = _read_metrics(reader, names)
    if unrecorded and (metrics or re.search(r"\bhow (?:much|many)\b|\btotal\b|\baverage\b|\bour\b", reader.text)):
        return refuse(f"The business data has no record of {unrecorded[1]}.")
    if not metrics:
        if names or exclude or reader.find(rf"{_HIGH}|{_LOW}|average|median") or reader.take_dates():
            return refuse("Say which figure you want, for example revenue, units sold, orders or inventory cost.",
                          unclear=True)
        return None
    table = METRICS[metrics[0]].table
    if any(METRICS[name].table != table for name in metrics):
        return refuse("Sales, inventory and vendor figures are recorded separately. Ask about one of them at a time.")
    if threshold_words and len(metrics) > 1 and "average_rating" in metrics:
        # "How many vendors have a rating above 4.5?" asks for a count, not for a rating.
        metrics.remove("average_rating")
    if average_of_periods:
        return refuse("Averages over months, quarters or years are not supported yet. "
                      "Ask for the figure by month instead.", unclear=True)

    coverage = vocabulary.coverage.get(table)
    periods: list[Period] = []
    pairs: list[tuple[int, int]] = []
    if coverage:
        periods, pairs = _read_periods(reader, coverage, comparing and not sharing and not by_time)
    elif reader.take_dates():
        return refuse("Vendor records have no dates, so they cannot be limited to a period.")

    groups, order, limit = _read_groups(reader)
    share_of = None
    if sharing and not pairs:
        share_of = next(iter(names), None) or next(iter(groups), None)
        if share_of is None:
            return refuse("Say which product, category or region the share is for.", unclear=True)
        if share_of not in groups:
            groups.append(share_of)
        reader.take(r"share|proportion")
    if trending and not TIME_DIMENSIONS & set(groups):
        groups.insert(0, "month")
    # Several named values of one kind are listed one by one, never silently added up.
    groups += [name for name, values in names.items() if len(values) > 1 and name not in groups]
    if order and not groups:
        return refuse("Say what to rank, for example products, regions or months.", unclear=True)
    if pairs or trending:
        # A ranking of one period would hide the comparison, so every group is listed.
        order, limit = None, None

    leftover = _leftover(reader, table, {**names, **exclude}, groups)
    if leftover:
        words = ", ".join(f'"{word}"' for word in dict.fromkeys(leftover))
        return refuse(f"I could not match {words} to the recorded data, so I have not given a figure.", unclear=True)
    if len(groups) > 2:
        return refuse("Break the figure down by at most two things at a time.", unclear=True)
    if _DIRECTION.search(clause.lower()) and not pairs and not by_time:
        return refuse("Name the periods you want to compare.", unclear=True)

    threshold = None
    if threshold_words:
        op, value, unit = threshold_words
        # "Products with revenue over 1000" limits a total, which a limit on single rows cannot express.
        if table != "vendors" and not set(metrics) <= {"orders", "inventory_records"}:
            return refuse("Limits work only when counting orders, inventory records or vendors.", unclear=True)
        quantity = unit in {"units", "pieces"}
        target = {
            "sales": "order_quantity" if quantity else "order_value",
            "inventory": "record_quantity" if quantity else "record_cost",
            "vendors": "rating",
        }[table]
        threshold = Threshold.model_validate({"field": target, "op": op, "value": value})

    spec = QuerySpec.model_validate({
        "metrics": metrics, "filters": names, "exclude": exclude, "threshold": threshold, "group_by": groups, "periods": periods,
        "pairs": pairs, "share_of": share_of, "order": order, "limit": limit,
    })
    tools = ["data_analysis"] if trending else ["sql", "calculator"] if pairs else ["sql"]
    return Reading(tools=tools, spec=spec, notes=reader.notes)


def read_question(question: str, vocabulary: Vocabulary | None = None) -> Reading:
    """Decide which tools answer a question, using only rules and the recorded names."""
    arithmetic = _read_arithmetic(question)
    if arithmetic:
        return arithmetic
    vocabulary = vocabulary or load_vocabulary()

    data: list[Reading] = []
    documents = False
    for clause in _CLAUSE.split(question):
        if not clause.strip(" .,!"):
            continue
        reader = Reader(clause, vocabulary)
        reader.take_names()
        status = _STATUS.search(reader.text)
        if status:
            data.append(refuse(f"The business data does not record which orders or goods were {status[1]}."))
            continue
        if _POLICY.search(reader.text):
            documents = True
            continue
        try:
            reading = _read_data(clause, vocabulary)
            if reading is not None and _FUTURE.search(reader.text):
                reading = refuse("This agent reports recorded figures and does not forecast.", reason="forecast")
        except SpecError as error:
            reading = refuse(str(error))
        except ValidationError as error:
            reading = refuse(str(error.errors()[0]["msg"]).removeprefix("Value error, ") + ".")
        if reading is None:
            documents = True
        else:
            data.append(reading)

    if not data:
        return Reading(tools=["rag"])
    refused = next((reading for reading in data if reading.message), None)
    if refused:
        return refused
    if len(data) > 1:
        return refuse("Ask about one figure at a time.", unclear=True)
    reading = data[0]
    if documents:
        reading.tools = [tool for tool in reading.tools if tool != "calculator"] + ["rag"]
    return reading


_FOLLOW_UP = re.compile(
    r"\s*(?:(?:and|also|now|but|ok(?:ay)?|then|what about|how about|only|just|(?:the )?same(?: thing)?(?: again)?|instead)\b[\s,]*)+",
    re.IGNORECASE)
_SHORT = 6


def read_follow_up(question: str, before: QuerySpec, alone: Reading) -> Reading:
    """Read "and for Europe?" as a change to the query before it.

    `alone` is the question read by itself. It stays the answer if the question is complete, or if one of its words
    is not understood here.
    """
    cue = _FOLLOW_UP.match(question)
    if not cue and (alone.spec or alone.calc_ops or len(question.split()) > _SHORT):
        return alone
    text = question[cue.end():] if cue else question
    lowered = text.lower()
    if any(words.search(lowered) for words in (_POLICY, _UNRECORDED, _FUTURE, _STATUS, _CHANGE)):
        return alone

    vocabulary, table = load_vocabulary(), before.table
    years = {period.start.year for period in before.periods} | {period.end.year for period in before.periods}
    if len(years) == 1 and any(m.year is None and not m.fixed for m in Reader(text, vocabulary).take_dates()):
        # "And in June?" after a question about 2025 means June 2025.
        text += f" {years.pop()}"
    if table != "sales" and re.search(r"\b(?:units|quantit\w+|costs?|average|records|ratings?|how many)\b", lowered):
        text += " inventory" if table == "inventory" else " vendors"
    reader = Reader(text, vocabulary)
    exclude = reader.take_exclusions()
    names = reader.take_names()
    if reader.take_threshold():
        return alone
    try:
        metrics = _read_metrics(reader, names)
        if any(METRICS[name].table != table for name in metrics):
            return alone
        periods: list[Period] = []
        if table in vocabulary.coverage:
            periods, _ = _read_periods(reader, vocabulary.coverage[table], False)
        groups, order, limit = _read_groups(reader)
        if _leftover(reader, table, {**names, **exclude}, groups) or not (
                exclude or names or metrics or periods or groups or order):
            return alone

        fields = before.model_dump()
        for name, values in names.items():
            fields["filters"][name] = values
            fields["exclude"].pop(name, None)
            # "Electronics" after a question about one product asks for the whole category.
            fields["filters"].pop({"category": "product", "product": "category"}.get(name, ""), None)
            if len(values) == 1 and name in fields["group_by"] and name != fields["share_of"]:
                fields["group_by"].remove(name)
            elif len(values) > 1 and name not in (groups or fields["group_by"]):
                (groups or fields["group_by"]).append(name)
        for name, values in exclude.items():
            fields["exclude"][name] = values
            fields["filters"].pop(name, None)
        if metrics:
            fields["metrics"] = metrics
        if periods:
            fields["periods"], fields["pairs"] = periods, []
        if groups:
            fields.update(group_by=groups, order=order, limit=limit)
        elif order:
            fields.update(order=order, limit=limit or before.limit or 1)
        if fields["share_of"] not in fields["group_by"]:
            fields["share_of"] = None
        if not fields["group_by"]:
            fields.update(order=None, limit=None)
        spec = QuerySpec.model_validate(fields)
    except SpecError as error:
        return refuse(str(error))
    except ValidationError as error:
        return refuse(str(error.errors()[0]["msg"]).removeprefix("Value error, ") + ".")
    over_time = len(spec.group_by) == 1 and spec.group_by[0] in TIME_DIMENSIONS and len(spec.metrics) == 1
    tools = ["sql", "calculator"] if spec.pairs else \
        ["data_analysis"] if over_time and not spec.order and len(spec.periods) <= 1 else ["sql"]
    return Reading(tools=tools, spec=spec, follow_up=True,
                   notes=["I read this as a follow-up to your last question.", *reader.notes])
