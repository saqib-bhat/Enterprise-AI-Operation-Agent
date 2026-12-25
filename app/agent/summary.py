"""Say the main point of an answer first.

Figures: code finds the highest, lowest and latest value and the direction, so no model writes a number.
Policies: a language model may put quoted sentences into plain words, one line for each sentence. A line is shown only
if it adds and drops no number, limit or exception, see `problems`. Otherwise the sentence itself is shown.
"""
from __future__ import annotations

import calendar
import json
import logging
import re
from decimal import Decimal
from typing import Any, Callable

from app.agent.query_spec import METRICS, TIME_DIMENSIONS, QuerySpec
from app.llm.factory import get_provider
from app.llm.providers import MockProvider
from app.monitoring import current, step
from app.rag.retrieval import content_stems

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------
_MIN_TREND = 6
# A smaller change than this, in percent, is called level.
_LEVEL = 5
# Figures that count things, so "the most orders" and not "the highest orders".
_COUNTED = {
    "units_sold": "units sold", "orders": "orders", "products_sold": "different products sold",
    "inventory_records": "inventory records", "products_stocked": "different products recorded",
    "vendor_count": "vendors",
}
_PLURALS = {"category": "categories", "location": "countries", "payment_terms": "payment terms"}
_OPERATORS = {">": "above", ">=": "of at least", "<": "below", "<=": "of at most"}


def format_value(name: str, value: Any) -> str:
    """Format one figure. The full value stays in the evidence."""
    if value is None:
        return "no data"
    if name.endswith("percent") or name == "percent_change":
        return f"{value:,.2f}%"
    info = METRICS.get(name)
    if info and info.money:
        return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"
    return f"{value:,.2f}" if isinstance(value, (float, Decimal)) else f"{value:,}"


def metric_name(metric: str) -> str:
    if metric in _COUNTED:
        return f"the number of {_COUNTED[metric]}"
    label = METRICS[metric].label
    return label.lower() if metric == "revenue" else f"the {label[0].lower()}{label[1:]}"


def group_name(dimension: str, value: Any) -> str:
    """Write a stored label such as 2025-08 or 2025-Q3 the way people say it."""
    text = str(value)
    if dimension == "month" and re.fullmatch(r"\d{4}-\d\d", text):
        return f"{calendar.month_name[int(text[5:])]} {text[:4]}"
    if dimension == "quarter" and re.fullmatch(r"\d{4}-Q\d", text):
        return f"{text[5:]} {text[:4]}"
    return text


def row_name(spec: QuerySpec, row: dict[str, Any]) -> str:
    names = [group_name(name, row[name]) for name in spec.group_by if row.get(name) is not None]
    if row.get("period"):
        names.append(str(row["period"]))
    return ", ".join(names)


def _during(label: str) -> str:
    if re.match(r"(?:since|before|after|up to) ", label):
        return label
    if " to " in label:
        return f"from {label}"
    return f"on {label}" if re.match(r"\d{1,2} [A-Z]|\d{4}-\d\d-\d\d", label) else f"in {label}"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _join(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def scope(spec: QuerySpec) -> str:
    """The filters and the single period, such as " for Europe in July 2025"."""
    parts = [f"{'in' if name == 'location' else 'for'} {_join(values)}" for name, values in spec.filters.items() if name not in spec.group_by]
    if spec.exclude:
        parts.append(f"excluding {_join([value for values in spec.exclude.values() for value in values])}")
    if spec.threshold:
        limit = spec.threshold
        value = f"${limit.value:,g}" if limit.field in {"order_value", "record_cost"} else f"{limit.value:,g}"
        parts.append(f"with {'an' if limit.field.startswith('order') else 'a'} {limit.field.replace('_', ' ')} "
                     f"{_OPERATORS[limit.op]} {value}")
    if len(spec.periods) == 1:
        parts.append(_during(spec.periods[0].label))
    return "".join(f" {part}" for part in parts)


def _is_trend(spec: QuerySpec, rows: list[dict[str, Any]]) -> bool:
    return (len(spec.group_by) == 1 and spec.group_by[0] in TIME_DIMENSIONS and not spec.order
            and len(spec.periods) <= 1 and len(rows) >= _MIN_TREND)


def _halves(spec: QuerySpec, rows: list[dict[str, Any]]) -> tuple[Decimal, Decimal] | None:
    """The average of the older and of the newer half. An average of averages would mislead, so it is left out."""
    if not _is_trend(spec, rows) or not METRICS[spec.metrics[0]].additive:
        return None
    values = [Decimal(str(row[spec.metrics[0]])) for row in rows]
    half = len(values) // 2
    return sum(values[-2 * half:-half]) / half, sum(values[-half:]) / half  # type: ignore[return-value]


def _total(spec: QuerySpec, rows: list[dict[str, Any]]) -> Decimal | None:
    """The sum of all groups, if the rows hold every group exactly once."""
    whole = METRICS[spec.metrics[0]].additive and not spec.limit and len(spec.periods) <= 1 and not spec.share_of
    return sum((Decimal(str(row[spec.metrics[0]])) for row in rows), Decimal(0)) if whole else None


def derived_figures(spec: QuerySpec, rows: list[dict[str, Any]]) -> list[float]:
    """The figures that `headline` works out from the rows, so that the verifier can recognise them."""
    rows = [row for row in rows if row.get(spec.metrics[0]) is not None]
    figures: list[float] = [float(len(rows) // 2)]
    halves = _halves(spec, rows)
    if halves:
        figures += [float(f"{value:.{digits}f}") for value in halves for digits in (0, 2)]
        if halves[0]:
            figures.append(float(f"{abs((halves[1] - halves[0]) / halves[0] * 100):.2f}"))
    total = _total(spec, rows)
    return figures + ([round(float(total), 2)] if total is not None else [])


def _direction(spec: QuerySpec, rows: list[dict[str, Any]]) -> list[str]:
    """Compare the newer half of a time series with the older half."""
    halves = _halves(spec, rows)
    if not halves or not halves[0]:
        return []
    metric, unit, half = spec.metrics[0], spec.group_by[0], len(rows) // 2
    change = (halves[1] - halves[0]) / halves[0] * 100
    lead = "has stayed about level" if abs(change) < _LEVEL else "has gone up" if change > 0 else "has gone down"
    old, new = (format_value(metric, value if METRICS[metric].money else round(value)) for value in halves)
    size = f"{abs(change):.2f}% {'more' if change > 0 else 'less'} than" if change else "the same as"
    return [f"**{_capital(metric_name(metric))}{scope(spec)} {lead}.** It averaged {new} a {unit} over the latest "
            f"{half} {unit}s, {size} in the {half} {unit}s before ({old})."]


def _trend(spec: QuerySpec, rows: list[dict[str, Any]], ranked: list[dict[str, Any]],
           figure: Callable[[dict[str, Any]], str]) -> str:
    unit, high, low, latest = spec.group_by[0], ranked[0], ranked[-1], rows[-1]
    lines = [f"- Highest: **{row_name(spec, high)}** with {figure(high)}",
             f"- Lowest: **{row_name(spec, low)}** with {figure(low)}"]
    change = latest.get("percent_change")
    moved = "" if change is None else f", {'up' if change > 0 else 'down'} {abs(change):,.2f}% on the {unit} before" \
        if change else f", the same as the {unit} before"
    lines.append(f"- Latest: **{row_name(spec, latest)}** with {figure(latest)}{moved}")
    lead = _direction(spec, rows) or [f"{_capital(metric_name(spec.metrics[0]))}{scope(spec)} by {unit}:"]
    return "\n\n".join([*lead, "\n".join(lines)])


def headline(spec: QuerySpec, rows: list[dict[str, Any]]) -> str:
    """Say in one to three sentences what the rows show. The page lists the rows below."""
    metric = spec.metrics[0]
    rows = [row for row in rows if row.get(metric) is not None]
    subject = metric_name(metric)
    counted = metric in _COUNTED
    high, low = ("most", "fewest") if counted else ("highest", "lowest")
    short = _COUNTED.get(metric) or subject.removeprefix("the ")

    def figure(row: dict[str, Any]) -> str:
        text = format_value(metric, row[metric])
        if row.get("share_percent") is not None:
            text += f", {format_value('share_percent', row['share_percent'])} of the total"
        return text

    if len(rows) == 1:
        name = row_name(spec, rows[0])
        if spec.order and name:
            text = f"**{name}** had the {low if spec.order == 'asc' else high} {short}" \
                   f"{scope(spec)}: **{figure(rows[0])}**."
        else:
            text = f"{_capital(subject)}{f' for {name}' if name else ''}{scope(spec)} was **{figure(rows[0])}**."
        return text
    if spec.periods and len(spec.periods) > 1 and not spec.group_by:
        parts = [f"**{figure(row)}** {_during(str(row['period']))}" for row in rows]
        return f"{_capital(subject)}{scope(spec)} was {_join(parts)}."

    trend = _is_trend(spec, rows)
    ranked = sorted(rows, key=lambda row: row[metric], reverse=spec.order != "asc")
    word, other = (low, high) if spec.order == "asc" else (high, low)
    top = [row for row in ranked if row[metric] == ranked[0][metric]]
    where = scope(spec)
    if len(top) == len(rows):
        return f"{'Both' if len(rows) == 2 else f'All {len(rows)}'} have the same {subject.removeprefix("the ")}{where}: **{figure(top[0])}**."
    if trend:
        return _trend(spec, rows, ranked, figure)
    names = [row_name(spec, row) for row in top]
    leader = f"**{names[0]}**" if len(top) == 1 else f"**{_join(names)}**" if len(top) < 4 \
        else f"{len(top)} of them"
    text = (f"{leader} had the {word} {short}{where}{' each' if len(top) > 1 else ''}, {figure(top[0])}")
    if spec.limit:
        following = [f"{row_name(spec, row)} ({figure(row)})" for row in ranked[len(top):len(top) + 2]]
        text += f", followed by {' and '.join(following)}."
    else:
        last = ranked[-1]
        tied = sum(row[metric] == last[metric] for row in ranked)
        text += f", and {row_name(spec, last) if tied == 1 else f'{tied} of them'} the {other}, {figure(last)}."
    total = _total(spec, rows)
    if total is not None:
        things = _PLURALS.get(spec.group_by[0], f"{spec.group_by[0].replace('_', ' ')}s") if len(spec.group_by) == 1 \
            else "rows"
        value = total if METRICS[metric].money else int(total)
        text += (f" {'Both' if len(rows) == 2 else f'All {len(rows)}'} {things} together come to {format_value(metric, value)}.")
    return text


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------
_NUMBER_WORDS = {word: str(number) for number, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)} | {"twice": "2"}
_NEGATION = re.compile(r"\b(?:no|not|never|none|cannot|can't|don't|doesn't|isn't|without|unless|except|only|nobody)\b")
# Directions of a limit. A summary may use another word of the same group, but not of the other one.
_LIMITS = (re.compile(r"\b(?:over|above|more than|exceed\w*|larger|greater|at least|or more|minimum)\b"),
           re.compile(r"\b(?:under|below|less than|fewer than|up to|within|at most|no more than|or less|maximum)\b"))
# "Maintain the minimum" sets a lower limit. "Keep it at its minimum" asks for exactly that much.
_AT_LIMIT = re.compile(r"\bat (?:its|the|their|your) (?:minimum|maximum)\b")
_OPTIONAL = re.compile(r"\b(?:optional|recommended|suggested|ideally|if you (?:like|want)|don't have to|not required)\b")
_SCHEMA = {
    "type": "object", "properties": {"needed": {"type": "string"}, "answered": {"type": "boolean"}, "lines": {"type": "array", "items": {
        "type": "object", "properties": {"sentence": {"type": "integer"}, "text": {"type": "string"}},
        "required": ["sentence", "text"], "additionalProperties": False}}},
    "required": ["needed", "answered", "lines"], "additionalProperties": False,
}


def _numbers(text: str) -> set[str]:
    words = re.findall(r"\d[\d,]*(?:[.:]\d+)?|[a-z]+", text.lower())
    # "one" is usually not a count, as in "one of them".
    return {word.replace(",", "") if word[0].isdigit() else _NUMBER_WORDS[word]
            for word in words if word[0].isdigit() or (word in _NUMBER_WORDS and word != "one")}


def problems(text: str, sentence: str, question: str) -> list[str]:
    """Say why a line in plain words may not be shown. It must not add to or change the sentence it stands for."""
    source, line = sentence.lower().replace("’", "'"), text.lower().replace("’", "'")
    found = []
    if not line.strip() or "\n" in line or len(line.split()) > max(20, 2 * len(source.split())):
        found.append("The line is empty or too long")
    if not _numbers(line) <= _numbers(source) | {"1"}:
        found.append("The line contains a number that is not in the sentence")
    if bool(_NEGATION.search(line)) != bool(_NEGATION.search(source)):
        found.append("The line adds or drops a negation or an exception")
    if any(limit.search(line) and not limit.search(source) for limit in (*_LIMITS, _AT_LIMIT)):
        found.append("The line changes a limit")
    if _OPTIONAL.search(line) and not _OPTIONAL.search(source):
        found.append("The line makes a rule optional")
    words = content_stems(line)
    if len(words & content_stems(f"{source} {question}")) * 2 < len(words):
        found.append("The line uses words that are not in the sentence")
    return found


def in_plain_words(question: str, sentences: list[str]) -> tuple[bool | None, list[tuple[str, str]]]:
    """Put the quoted sentences into plain words. Return whether they answer the question, and (sentence, line) pairs.

    The first value is None when no language model could be asked. The first pair is the direct answer.

    Each line stands for one sentence and is checked against that sentence alone, so two rules cannot be merged into
    a third one. A line that fails is replaced by its sentence. Without a usable reply the list is empty.
    """
    try:
        provider = get_provider()
        if isinstance(provider, MockProvider):
            return None, []
        numbered = "\n".join(f"{number}. {sentence}" for number, sentence in enumerate(sentences, 1))
        prompt = (
            "A colleague asks a question about company policy. Put the policy sentences that help to answer it into "
            "plain words.\n"
            "Write one line for each sentence you use, with the number of that sentence. Never combine two sentences. "
            "Start with the sentence that answers the question best, and word its line as a direct answer. Then add the "
            "sentences that matter for the answer, exceptions included, and leave out the rest. Use at most 4 lines.\n"
            "Write the way people talk: short, everyday words, and \"you\" for the reader where it fits. For example, "
            "\"Requisitions exceeding 3 units shall be submitted to the supervisor\" becomes \"If you need more than 3 "
            "units, ask the supervisor.\"\n"
            "Keep the meaning exact: the same numbers, limits, conditions, exceptions and people. A minimum is \"at "
            "least\" and a maximum is \"at most\". Add nothing. "
            "First write in needed, in a few words, the one thing the colleague must be told. Set answered to true only "
            "if a sentence states that thing. Set it to false if the sentences are only about the same subject, for "
            "example when they ask about one named vendor, order or product, for a limit, a deadline or steps that no "
            "sentence gives, or about a related case that no sentence mentions. A rule about parking permits does not "
            "tell them how to get a refund for one. When in doubt, choose false.\n"
            f"Question: {json.dumps(question)}\nPolicy sentences:\n{numbered}")
        with step("model"):
            reply = provider.generate(
                prompt, max_completion_tokens=1500, temperature=0,
                response_format={"type": "json_schema", "json_schema": {"name": "lines", "strict": True, "schema": _SCHEMA}})
        fields = json.loads(reply.get("text") or "{}")
        if not fields["answered"]:
            return False, []
        lines: dict[str, str] = {}
        for item in fields["lines"]:
            if not 1 <= item["sentence"] <= len(sentences) or sentences[item["sentence"] - 1] in lines:
                continue
            sentence = sentences[item["sentence"] - 1]
            text = re.sub(r"[*#`]", "", item["text"]).strip()
            reasons = problems(text, sentence, question)
            if reasons:
                logger.info("plain_words_rejected reasons=%s", "; ".join(reasons))
            lines[sentence] = sentence if reasons else text
        # If every line failed, nothing is left that a model wrote.
        return True, list(lines.items()) if any(line != sentence for sentence, line in lines.items()) else []
    except Exception as error:
        current().record_error(error, "model")
        logger.warning("plain_words_failed category=%s", type(error).__name__)
        return None, []


def as_text(lines: list[tuple[str, str]]) -> str:
    """The first line is the answer and the others are listed below it."""
    return "\n\n".join(filter(None, [lines[0][1], "\n".join(f"- {line}" for _, line in lines[1:])]))
