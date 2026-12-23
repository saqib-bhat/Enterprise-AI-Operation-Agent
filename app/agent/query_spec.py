"""A typed description of a business-data question, and the only code that writes SQL.

Neither the question reader nor a language model writes SQL. They fill in a
QuerySpec, pydantic checks it, and compile_sql turns it into one parameterised
SELECT statement.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MetricInfo(NamedTuple):
    table: str
    sql: str
    label: str
    money: bool = False
    additive: bool = True


# Money is stored as exact decimals, so sums are exact. Rounding matters for averages.
METRICS: dict[str, MetricInfo] = {
    "revenue": MetricInfo("sales", "ROUND(SUM(revenue), 2)", "Revenue", money=True),
    "units_sold": MetricInfo("sales", "SUM(quantity)", "Units sold"),
    "orders": MetricInfo("sales", "COUNT(*)", "Orders"),
    "average_order_value": MetricInfo(
        "sales", "ROUND(AVG(revenue), 2)", "Average revenue per order", money=True, additive=False),
    "average_unit_price": MetricInfo(
        "sales", "ROUND(AVG(unit_price), 2)", "Average unit price per order", money=True, additive=False),
    "products_sold": MetricInfo(
        "sales", "COUNT(DISTINCT product_id)", "Different products sold", additive=False),
    "inventory_cost": MetricInfo(
        "inventory", "ROUND(SUM(total_cost), 2)", "Recorded inventory cost", money=True),
    "inventory_quantity": MetricInfo("inventory", "SUM(quantity)", "Recorded inventory quantity"),
    "inventory_records": MetricInfo("inventory", "COUNT(*)", "Inventory records"),
    "average_unit_cost": MetricInfo(
        "inventory", "ROUND(AVG(unit_cost), 2)", "Average unit cost per record", money=True, additive=False),
    "products_stocked": MetricInfo(
        "inventory", "COUNT(DISTINCT product_id)", "Different products recorded", additive=False),
    "vendor_count": MetricInfo("vendors", "COUNT(*)", "Vendors"),
    "average_rating": MetricInfo(
        "vendors", "ROUND(AVG(rating), 2)", "Average vendor rating", additive=False),
}

_TIME = {
    "month": "to_char(date, 'YYYY-MM')",
    "quarter": "to_char(date, 'YYYY-\"Q\"Q')",
    "year": "to_char(date, 'YYYY')",
}
DIMENSIONS: dict[str, dict[str, str]] = {
    "sales": {**_TIME, "category": "category", "product": "product_name", "region": "region"},
    "inventory": {
        **_TIME, "category": "category", "product": "product_name", "warehouse": "warehouse",
        "vendor": "(SELECT vendor_name FROM vendors WHERE vendors.vendor_id = inventory.vendor_id)",
    },
    "vendors": {
        "category": "category", "location": "location", "contract_type": "contract_type",
        "payment_terms": "payment_terms", "vendor": "vendor_name",
    },
}
TIME_DIMENSIONS = frozenset(_TIME)

# A threshold applies to single rows: one order, one inventory record, one vendor.
THRESHOLD_COLUMNS: dict[str, tuple[str, str]] = {
    "order_value": ("sales", "revenue"),
    "order_quantity": ("sales", "quantity"),
    "record_cost": ("inventory", "total_cost"),
    "record_quantity": ("inventory", "quantity"),
    "rating": ("vendors", "rating"),
}

MetricName = Literal[
    "revenue", "units_sold", "orders", "average_order_value", "average_unit_price", "products_sold",
    "inventory_cost", "inventory_quantity", "inventory_records", "average_unit_cost",
    "products_stocked", "vendor_count", "average_rating",
]
Dimension = Literal[
    "month", "quarter", "year", "category", "product", "region", "warehouse", "vendor",
    "location", "contract_type", "payment_terms",
]


class SpecError(ValueError):
    """The question asks for something the data cannot answer. Safe to show the user."""


class Period(BaseModel):
    start: date
    end: date
    label: str = Field(min_length=1, max_length=60)
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def check_order(self) -> "Period":
        if self.start > self.end:
            raise ValueError("A period must start before it ends")
        return self


class Threshold(BaseModel):
    field: Literal["order_value", "order_quantity", "record_cost", "record_quantity", "rating"]
    op: Literal[">", ">=", "<", "<="]
    value: float
    model_config = ConfigDict(extra="forbid")


# A browser sends the last query back with a follow-up question, so its size is limited here.
Names = Annotated[list[Annotated[str, Field(max_length=255)]], Field(max_length=100)]


class QuerySpec(BaseModel):
    metrics: list[MetricName] = Field(min_length=1, max_length=4)
    filters: dict[Dimension, Names] = Field(default_factory=dict)
    exclude: dict[Dimension, Names] = Field(default_factory=dict)
    threshold: Threshold | None = None
    group_by: list[Dimension] = Field(default_factory=list, max_length=2)
    periods: list[Period] = Field(default_factory=list, max_length=24)
    pairs: list[tuple[int, int]] = Field(
        default_factory=list, description="Indexes of the periods to compare, earlier first")
    share_of: Dimension | None = Field(
        default=None, description="Also give each group's share of the total for this dimension")
    order: Literal["asc", "desc"] | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    model_config = ConfigDict(extra="forbid")

    @property
    def table(self) -> str:
        return METRICS[self.metrics[0]].table

    @model_validator(mode="after")
    def check_against_schema(self) -> "QuerySpec":
        table = self.table
        if any(METRICS[name].table != table for name in self.metrics):
            raise ValueError("One question can use figures from only one table")
        known = DIMENSIONS[table]
        for name in (*self.filters, *self.exclude, *self.group_by, *([self.share_of] if self.share_of else [])):
            if name not in known:
                raise ValueError(f"{table.capitalize()} data is not recorded by {name.replace('_', ' ')}")
        if any(name in TIME_DIMENSIONS for name in (*self.filters, *self.exclude)):
            raise ValueError("Use a period to limit dates")
        if any(not values for values in (*self.filters.values(), *self.exclude.values())):
            raise ValueError("A filter needs at least one value")
        if any(set(values) & set(self.filters.get(name, [])) for name, values in self.exclude.items()):
            raise ValueError("The question both asks for a name and leaves it out")
        if self.periods and table == "vendors":
            raise ValueError("Vendor records have no dates")
        if self.threshold and THRESHOLD_COLUMNS[self.threshold.field][0] != table:
            raise ValueError("The limit does not apply to this figure")
        if any(not 0 <= index < len(self.periods) for pair in self.pairs for index in pair):
            raise ValueError("A comparison names a period that does not exist")
        if self.share_of and (
            self.share_of not in self.group_by or not METRICS[self.metrics[0]].additive
        ):
            raise ValueError("A share needs a total that can be split by that group")
        if self.order and not self.group_by:
            raise ValueError("A ranking needs a group to rank")
        return self


def compile_sql(spec: QuerySpec) -> tuple[str, list[Any]]:
    """Return one SELECT statement and its bound values. No user text enters the SQL."""
    dimensions = DIMENSIONS[spec.table]
    params: list[Any] = []

    def where(period: Period | None, skip: str | None = None) -> str:
        conditions = []
        for name, values in spec.filters.items():
            if name == skip:
                continue
            conditions.append(f"{dimensions[name]} IN ({', '.join(['%s'] * len(values))})")
            params.extend(values)
        for name, values in spec.exclude.items():
            # Without COALESCE, rows that have no value here would be left out as well.
            conditions.append(f"COALESCE({dimensions[name]}, '') NOT IN ({', '.join(['%s'] * len(values))})")
            params.extend(values)
        if spec.threshold:
            column = THRESHOLD_COLUMNS[spec.threshold.field][1]
            conditions.append(f"{column} {spec.threshold.op} %s")
            params.append(spec.threshold.value)
        if period:
            conditions.append("date BETWEEN %s AND %s")
            params.extend([period.start.isoformat(), period.end.isoformat()])
        return f" WHERE {' AND '.join(conditions)}" if conditions else ""

    def select(period: Period | None) -> str:
        columns = []
        if len(spec.periods) > 1 and period:
            columns.append("%s::text AS period")
            params.append(period.label)
        columns.extend(f"{dimensions[name]} AS {name}" for name in spec.group_by)
        columns.extend(f"{METRICS[name].sql} AS {name}" for name in spec.metrics)
        if spec.share_of:
            raw = METRICS[spec.metrics[0]].sql.removeprefix("ROUND(").removesuffix(", 2)")
            columns.append(
                f"ROUND(100.0 * {raw} / NULLIF((SELECT {raw} FROM {spec.table}"
                f"{where(period, skip=spec.share_of)}), 0), 2) AS share_percent"
            )
        sql = f"SELECT {', '.join(columns)} FROM {spec.table}{where(period)}"
        if spec.group_by:
            sql += f" GROUP BY {', '.join(dimensions[name] for name in spec.group_by)}"
            ranking = [f"{spec.metrics[0]} {spec.order.upper()}"] if spec.order else []
            # The "C" collation gives the same order on every server, whatever its language settings.
            sql += f" ORDER BY {', '.join([*ranking, *(f'{dimensions[name]} COLLATE \"C\"' for name in spec.group_by)])}"
        if spec.limit:
            sql += " LIMIT %s"
            params.append(spec.limit)
        return sql

    if len(spec.periods) <= 1:
        return select(spec.periods[0] if spec.periods else None), params
    return " UNION ALL ".join(
        f"SELECT * FROM ({select(period)}) AS part{index}" for index, period in enumerate(spec.periods)), params


def describe(spec: QuerySpec) -> str:
    """Say in words exactly what was measured, so a reader can spot a misreading."""
    parts = [", ".join(METRICS[name].label for name in spec.metrics)]
    parts.extend(f"{name.replace('_', ' ')}: {' or '.join(values)}" for name, values in spec.filters.items())
    parts.extend(f"{name.replace('_', ' ')}: not {' or '.join(values)}" for name, values in spec.exclude.items())
    if spec.threshold:
        parts.append(f"{spec.threshold.field.replace('_', ' ')} {spec.threshold.op} {spec.threshold.value:g}")
    if spec.group_by:
        parts.append("by " + " and ".join(name.replace("_", " ") for name in spec.group_by))
    if spec.limit:
        parts.append(f"{'lowest' if spec.order == 'asc' else 'top'} {spec.limit}")
    if spec.periods:
        parts.append(" / ".join(period.label for period in spec.periods))
    elif spec.table != "vendors":
        parts.append("all recorded dates")
    return "; ".join(parts)
