"""Write app/evaluation/questions.json, the labelled questions the agent is scored on.

Expected figures are worked out here from the CSV files with exact decimals.
This file imports nothing from the agent, so a bug in the agent cannot
also be a bug in the expected answer.

Questions marked "held_out" must not be used to tune the agent. Look at their
score, fix general causes on the "development" questions, and add new held-out
questions when the old ones have been studied.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable, Iterable

RAW = Path("data/raw")
TARGET = Path("app/evaluation/questions.json")
Row = dict[str, str]


def load(name: str) -> list[Row]:
    with (RAW / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


SALES, INVENTORY, VENDORS = load("sales"), load("inventory"), load("vendors")


def pick(rows: list[Row], dates: str | tuple[str, str] = "", **equal: str) -> list[Row]:
    """Filter by a date prefix such as "2025-07", or by an inclusive (from, to) range of prefixes."""
    if isinstance(dates, tuple):
        low, high = dates
        rows = [row for row in rows if low <= row["date"][:len(low)] and row["date"][:len(high)] <= high]
    elif dates:
        rows = [row for row in rows if row["date"].startswith(dates)]
    return [row for row in rows if all(row[key] == value for key, value in equal.items())]


def cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def total(rows: list[Row], column: str) -> Decimal:
    return sum((Decimal(row[column]) for row in rows), Decimal(0))


def mean(rows: list[Row], column: str) -> Decimal:
    return cents(total(rows, column) / len(rows))


def change(old: Decimal, new: Decimal) -> Decimal:
    return cents((new - old) / old * 100)


def by(rows: list[Row], key: str | Callable[[Row], str], column: str) -> dict[str, Decimal]:
    groups: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        groups[key(row) if callable(key) else row[key]] += Decimal(row[column])
    return dict(groups)


def month(row: Row) -> str:
    return row["date"][:7]


def quarter(row: Row) -> str:
    return f"{row['date'][:4]}-Q{(int(row['date'][5:7]) + 2) // 3}"


def best(groups: dict[str, Decimal], count: int = 1, lowest: bool = False) -> dict[str, Decimal]:
    return dict(sorted(groups.items(), key=lambda item: item[1], reverse=not lowest)[:count])


def revenue(dates: str | tuple[str, str] = "", **equal: str) -> Decimal:
    return total(pick(SALES, dates, **equal), "revenue")


def units(dates: str | tuple[str, str] = "", **equal: str) -> Decimal:
    return total(pick(SALES, dates, **equal), "quantity")


def stock_cost(dates: str | tuple[str, str] = "", **equal: str) -> Decimal:
    return total(pick(INVENTORY, dates, **equal), "total_cost")


def vendors(**equal: str) -> list[Row]:
    return [row for row in VENDORS if all(row[key] == value for key, value in equal.items())]


CASES: list[dict[str, Any]] = []


def add(split: str, kind: str, question: str, **expected: Any) -> None:
    CASES.append({"split": split, "kind": kind, "question": question, **expected})


def data(split: str, question: str, figures: Iterable[Any] | dict[str, Any], *labels: str) -> None:
    """The result must hold exactly these figures, and the answer must name these labels."""
    if isinstance(figures, dict):
        labels, figures = (*labels, *figures), figures.values()
    add(split, "data", question, figures=sorted({float(value) for value in figures}), labels=sorted(labels))


def policy(split: str, question: str, source: str, phrase: str) -> None:
    """The answer must cite this document and contain this phrase."""
    add(split, "document", question, source=source, phrase=phrase)


def refuse(split: str, question: str) -> None:
    """Nothing in the data or the documents answers this, so no verified answer may be shown."""
    add(split, "refuse", question)


def development() -> None:
    d = "development"
    data(d, "What was July revenue?", {"July 2025": revenue("2025-07"), "July 2026": revenue("2026-07")})
    data(d, "What was June revenue?", {"June 2025": revenue("2025-06"), "June 2026": revenue("2026-06")})
    data(d, "What was revenue in July 2025?", [revenue("2025-07")])
    data(d, "revenue july 2026", [revenue("2026-07")])
    june5, july5, june6, july6 = (revenue(m) for m in ("2025-06", "2025-07", "2026-06", "2026-07"))
    data(d, "What percentage did revenue increase from June to July?",
         [june5, july5, june6, july6, change(june5, july5), change(june6, july6)])
    data(d, "Compare June 2026 and July 2026 revenue", [june6, july6, change(june6, july6)])
    old, new = stock_cost("2026-06"), stock_cost("2026-07")
    data(d, "How much did inventory cost increase from June to July 2026?", [old, new, change(old, new)])
    data(d, "Summarize recorded inventory levels.",
         [len(INVENTORY), len({row["product_id"] for row in INVENTORY}), total(INVENTORY, "quantity"), stock_cost()])
    data(d, "What was total revenue?", [revenue()])
    data(d, "What was the total revenue in 2025?", [revenue("2025")])
    data(d, "How much revenue did we make in Europe in Q3 2025?", [revenue(("2025-07", "2025-09"), region="Europe")])
    data(d, "Compare revenue in 2025 and 2026",
         [revenue("2025"), revenue("2026"), change(revenue("2025"), revenue("2026"))])
    data(d, "Which region had the highest revenue in 2026?", best(by(pick(SALES, "2026"), "region", "revenue")))
    data(d, "Top 5 products by revenue in 2025", best(by(pick(SALES, "2025"), "product_name", "revenue"), 5))
    data(d, "Which warehouse has the lowest inventory cost?", best(by(INVENTORY, "warehouse", "total_cost"), lowest=True))
    data(d, "Show revenue by category", by(SALES, "category", "revenue"))
    data(d, "Revenue by region for 2025", by(pick(SALES, "2025"), "region", "revenue"))
    data(d, "Show monthly revenue for 2025", by(pick(SALES, "2025"), month, "revenue"))
    data(d, "Quarterly revenue in 2026", by(pick(SALES, "2026"), quarter, "revenue"))
    data(d, "How many orders were placed in March 2026?", [len(pick(SALES, "2026-03"))])
    data(d, "How many units of Battery Pack did we sell in 2025?", [units("2025", product_name="Battery Pack")])
    data(d, "What is the average order value in 2026?", [mean(pick(SALES, "2026"), "revenue")])
    data(d, "How many vendors do we have?", [len(VENDORS)])
    data(d, "How many vendors are in Germany?", [len(vendors(location="Germany"))])
    data(d, "What is the average vendor rating for Electronics?", [mean(vendors(category="Electronics"), "rating")])
    data(d, "How many vendors have a rating above 4.5?", [sum(Decimal(v["rating"]) > Decimal("4.5") for v in VENDORS)])
    data(d, "How many orders over $10,000 were there in 2025?",
         [sum(Decimal(row["revenue"]) > 10000 for row in pick(SALES, "2025"))])
    data(d, "Inventory cost for WH-A in 2025", [stock_cost("2025", warehouse="WH-A")])
    share = cents(revenue("2025", category="Electronics") / revenue("2025") * 100)
    data(d, "What percentage of revenue came from Electronics in 2025?",
         [revenue("2025", category="Electronics"), share])
    data(d, "Revenue from January to March 2025", [revenue(("2025-01", "2025-03"))])
    data(d, "What is 15% of 470884.04?", [Decimal("70632.61")])
    data(d, "Units sold in Asia Pacific and Europe in 2026",
         by([r for r in pick(SALES, "2026") if r["region"] in {"Asia Pacific", "Europe"}], "region", "quantity"))
    data(d, "How did revenue in July 2026 compare with July 2025?", [july5, july6, change(july5, july6)])
    data(d, "How many vendors are on Net 30 payment terms?", [len(vendors(payment_terms="Net 30"))])

    policy(d, "What is the inventory reorder policy?", "inventory_policy.pdf", "reorder threshold")
    policy(d, "When should inventory be reordered?", "inventory_policy.pdf", "falls below its approved reorder threshold")
    policy(d, "How are vendors evaluated?", "vendor_policy.pdf", "Evaluate vendor performance on an ongoing basis")
    policy(d, "How often are vendors reviewed?", "vendor_policy.pdf", "At least annually")
    policy(d, "What is the operations SOP?", "operations_sop.pdf", "This SOP defines the operating workflow")
    policy(d, "What is the escalation procedure?", "operations_sop.pdf", "Escalate inventory shortages")
    policy(d, "What approval is required for large inventory orders?", "inventory_policy.pdf", "$10,000")
    # Exclusions were refused until December 2026. These are the refused questions of every set, with their figures.
    data(d, "Revenue excluding Europe", [revenue() - revenue(region="Europe")])
    data(d, "Revenue for all regions except EMEA in 2025",
         {name: value for name, value in by(pick(SALES, "2025"), "region", "revenue").items() if name != "EMEA"})
    data(d, "Show revenue for everything other than Electronics", [revenue() - revenue(category="Electronics")])
    data(d, "Show 2025 revenue without Packaging", [revenue("2025") - revenue("2025", category="Packaging")])
    data(d, "Units sold by region except Europe and EMEA",
         {name: value for name, value in by(SALES, "region", "quantity").items() if name not in ("Europe", "EMEA")})
    data(d, "Inventory cost in 2026 excluding WH-A and WH-B",
         [stock_cost("2026", warehouse="WH-C") + stock_cost("2026", warehouse="WH-D")])
    policy(d, "How many quotes do we need for a purchase over $5,000?", "vendor_policy.pdf", "three vendor quotes")
    policy(d, "How are emergency restocks handled?", "operations_sop.pdf", "document the shortage")
    policy(d, "What are the receiving and inspection steps?", "operations_sop.pdf", "Match the incoming delivery")
    policy(d, "What is the minimum stock requirement?", "inventory_policy.pdf", "Maintain the minimum stock level")
    policy(d, "How long do customers have to return goods?", "returns_policy.pdf", "within 30 days")
    policy(d, "What protective equipment is mandatory in the warehouse?", "warehouse_safety.pdf", "Safety shoes")
    policy(d, "How long do we keep sales records?", "data_access_policy.pdf", "seven years")
    policy(d, "What happens when a vendor's rating falls below 3.5?", "vendor_onboarding.pdf", "Suspend a vendor")
    policy(d, "Who approves large stock transfers?", "stock_transfer_sop.pdf", "operations manager")

    for question in (
        "Forecast revenue for next quarter", "What will revenue be in 2027?", "What was our profit in July 2025?",
        "What was revenue in 2023?", "What was the median order value in 2025?",
        "How many customers do we have?", "Show revenue by vendor", "How much revenue did Germany bring in?",
        "Revenue for Widget X in 2025", "What was average monthly revenue in 2025?", "Who is the CEO?",
        "What is the parental leave policy?", "What is the remote work policy?", "What is the dress code?",
        "What is the travel expense approval process?", "What is our marketing strategy?", "What is the weather today?",
    ):
        refuse(d, question)


def studied_first_set() -> None:
    """Held out at first. Its failures were then studied, so it now counts as development."""
    h = "development"
    data(h, "How much did we sell in November 2025?", [revenue("2025-11")])
    data(h, "Give me total sales revenue for Latin America in 2026", [revenue("2026", region="Latin America")])
    data(h, "What was our turnover in the second quarter of 2026?", [revenue(("2026-04", "2026-06"))])
    data(h, "total revenue first half of 2025", [revenue(("2025-01", "2025-06"))])
    data(h, "Sales revenue between 2025-03-10 and 2025-04-20", [revenue(("2025-03-10", "2025-04-20"))])
    data(h, "What did we earn from Finished Goods in December 2026?", [revenue("2026-12", category="Finished Goods")])
    q1, q2 = revenue(("2025-01", "2025-03")), revenue(("2025-04", "2025-06"))
    data(h, "By what percentage did revenue change between Q1 2025 and Q2 2025?", [q1, q2, change(q1, q2)])
    old, new = revenue("2025", region="EMEA"), revenue("2026", region="EMEA")
    data(h, "Did EMEA revenue grow in 2026 compared to 2025?", [old, new, change(old, new)])
    old, new = units("2026-04"), units("2026-05")
    data(h, "How did units sold change from April 2026 to May 2026?", [old, new, change(old, new)])
    orders5, orders6 = Decimal(len(pick(SALES, "2025"))), Decimal(len(pick(SALES, "2026")))
    data(h, "Compare the number of orders in 2025 vs 2026", [orders5, orders6, change(orders5, orders6)])
    data(h, "Which product generated the most revenue overall?", best(by(SALES, "product_name", "revenue")))
    data(h, "What are the 3 best products by units sold in 2026?",
         best(by(pick(SALES, "2026"), "product_name", "quantity"), 3))
    data(h, "Which month of 2025 had the lowest revenue?", best(by(pick(SALES, "2025"), month, "revenue"), lowest=True))
    data(h, "Rank the regions by revenue in 2025", by(pick(SALES, "2025"), "region", "revenue"))
    data(h, "Break down 2026 units sold by category", by(pick(SALES, "2026"), "category", "quantity"))
    data(h, "Revenue per quarter in 2025 for Europe", by(pick(SALES, "2025", region="Europe"), quarter, "revenue"))
    data(h, "How many orders did we get in Q4 2025?", [len(pick(SALES, ("2025-10", "2025-12")))])
    data(h, "How many orders came from North America in August 2026?",
         [len(pick(SALES, "2026-08", region="North America"))])
    data(h, "How many Industrial Motors were sold in 2026?", [units("2026", product_name="Industrial Motor")])
    data(h, "What was the average revenue per order in Asia Pacific in 2025?",
         [mean(pick(SALES, "2025", region="Asia Pacific"), "revenue")])
    data(h, "What is the total recorded quantity in WH-C?", [total(pick(INVENTORY, warehouse="WH-C"), "quantity")])
    data(h, "What is the value of inventory in warehouse B?", [stock_cost(warehouse="WH-B")])
    data(h, "Show inventory cost by warehouse for 2026", by(pick(INVENTORY, "2026"), "warehouse", "total_cost"))
    data(h, "Which category has the highest inventory cost?", best(by(INVENTORY, "category", "total_cost")))
    data(h, "What was the inventory cost of Raw Materials in August 2025?",
         [stock_cost("2025-08", category="Raw Materials")])
    data(h, "How many inventory records were added in January 2026?", [len(pick(INVENTORY, "2026-01"))])
    data(h, "How many suppliers are based in Mexico?", [len(vendors(location="Mexico"))])
    data(h, "Number of vendors with variable contracts", [len(vendors(contract_type="Variable"))])
    counts = {name: Decimal(len(vendors(category=name))) for name in {v["category"] for v in VENDORS}}
    data(h, "How many vendors are there in each category?", counts)
    data(h, "What is the average rating of vendors in Poland?", [mean(vendors(location="Poland"), "rating")])
    data(h, "How many prepaid vendors have a rating of at least 4?",
         [sum(Decimal(v["rating"]) >= 4 for v in vendors(payment_terms="Prepaid"))])
    part = revenue("2026", region="Europe")
    data(h, "What share of 2026 revenue came from Europe?", [part, cents(part / revenue("2026") * 100)])
    data(h, "How many sales over $5,000 did we have in 2026?",
         [sum(Decimal(row["revenue"]) > 5000 for row in pick(SALES, "2026"))])
    data(h, "What was revenue on 15 July 2025?", [revenue("2025-07-15")])
    data(h, "What was February revenue?", {"February 2025": revenue("2025-02"), "February 2026": revenue("2026-02")})
    data(h, "Electronics revenue since October 2026", [revenue(("2026-10", "2026-12"), category="Electronics")])

    policy(h, "Do I need approval to place a $15,000 inventory order?", "inventory_policy.pdf", "over $10,000")
    policy(h, "How frequently must cycle counts be done?", "inventory_policy.pdf", "Perform cycle counts monthly")
    policy(h, "What must an inventory approval record contain?", "inventory_policy.pdf", "The approval record should identify")
    policy(h, "Can we order more than the maximum stock level?", "inventory_policy.pdf", "must be reviewed before ordering")
    policy(h, "What must a vendor contract include?", "vendor_policy.pdf", "Contracts must clearly document")
    policy(h, "What should we do with damaged goods when they arrive?", "operations_sop.pdf", "Hold discrepant or damaged goods")
    policy(h, "How do we correct a mistake in a record?", "operations_sop.pdf", "must retain the original record")
    policy(h, "Who has to approve a refund of $3,000?", "returns_policy.pdf", "finance manager")
    policy(h, "Is there a restocking fee?", "returns_policy.pdf", "15% restocking fee")
    policy(h, "How quickly must transit damage be reported to the carrier?", "returns_policy.pdf", "within 48 hours")
    policy(h, "Who is allowed to drive a forklift?", "warehouse_safety.pdf", "Only certified operators")
    policy(h, "How often are fire drills held?", "warehouse_safety.pdf", "twice a year")
    policy(h, "Where should batteries be stored?", "warehouse_safety.pdf", "hazardous materials area")
    policy(h, "What is the minimum password length?", "data_access_policy.pdf", "at least 14 characters")
    policy(h, "How soon must a suspected data breach be reported?", "data_access_policy.pdf", "within one hour")
    policy(h, "How long is the trial period for new vendors?", "vendor_onboarding.pdf", "90-day trial period")
    policy(h, "Who approves high-risk vendors?", "vendor_onboarding.pdf", "procurement director")
    policy(h, "What is the cut-off time for same-day dispatch?", "stock_transfer_sop.pdf", "before 14:00")

    for question in (
        "Predict sales for January 2027", "How much revenue will we make next year?", "What was our gross margin in 2025?",
        "What was revenue in March 2022?", "How many employees work in WH-A?",
        "What was the revenue in Germany in 2026?", "Which vendor generated the most revenue?",
        "How many solar panels did we sell in 2025?", "What was the daily average revenue in July 2025?",
        "How many orders were cancelled in 2025?", "What is the delivery time for Battery Packs?",
        "What was revenue on 31 February 2025?", "How many vendors joined in 2025?",
        "What is the overtime policy?", "How many vacation days do I get?", "What is the policy on customer discounts?",
        "What is the sick leave procedure?", "How do we handle product recalls?", "Who won the football match yesterday?",
    ):
        refuse(h, question)


def studied_second_set() -> None:
    """Held out at first. Its failures were then studied, so it now counts as development."""
    h = "development"
    data(h, "What were total sales in May 2026?", [revenue("2026-05")])
    data(h, "Revenue for 2026-02", [revenue("2026-02")])
    data(h, "How much money did we bring in during October 2025?", [revenue("2025-10")])
    data(h, "Show me the revenue that North America generated in H2 2026",
         [revenue(("2026-07", "2026-12"), region="North America")])
    data(h, "What was revenue from Components in the third quarter of 2025?",
         [revenue(("2025-07", "2025-09"), category="Components")])
    data(h, "What was our revenue from Copper Wire in 2026?", [revenue("2026", product_name="Copper Wire")])
    data(h, "Total revenue from September to November 2025", [revenue(("2025-09", "2025-11"))])
    data(h, "Revenue before April 2025", [revenue(("2025-01", "2025-03"))])
    old, new = revenue("2025-08"), revenue("2025-09")
    data(h, "How much did revenue fall from August to September 2025?", [old, new, change(old, new)])
    old, new = revenue("2025", category="Packaging"), revenue("2026", category="Packaging")
    data(h, "What was the percentage change in Packaging revenue between 2025 and 2026?", [old, new, change(old, new)])
    old, new = stock_cost("2025"), stock_cost("2026")
    data(h, "Has the inventory cost increased since last year? Compare 2025 with 2026.", [old, new, change(old, new)])
    old, new = stock_cost("2025", warehouse="WH-D"), stock_cost("2026", warehouse="WH-D")
    data(h, "Compare WH-D inventory cost for 2025 and 2026", [old, new, change(old, new)])
    data(h, "Which category sold the most units in 2025?", best(by(pick(SALES, "2025"), "category", "quantity")))
    data(h, "Which two regions had the lowest revenue in 2025?",
         best(by(pick(SALES, "2025"), "region", "revenue"), 2, lowest=True))
    data(h, "What is our worst selling product in 2025?",
         best(by(pick(SALES, "2025"), "product_name", "quantity"), lowest=True))
    data(h, "Top 10 products by revenue", best(by(SALES, "product_name", "revenue"), 10))
    data(h, "Which quarter of 2026 had the highest revenue?", best(by(pick(SALES, "2026"), quarter, "revenue")))
    data(h, "Show the revenue split by region for Q1 2026",
         by(pick(SALES, ("2026-01", "2026-03")), "region", "revenue"))
    data(h, "Give me monthly orders for 2026",
         {name: Decimal(sum(month(row) == name for row in SALES)) for name in {month(r) for r in pick(SALES, "2026")}})
    data(h, "Units sold per product in December 2025", by(pick(SALES, "2025-12"), "product_name", "quantity"))
    data(h, "How many transactions were there in 2026?", [len(pick(SALES, "2026"))])
    data(h, "What's the number of orders for Electronics in EMEA?",
         [len(pick(SALES, category="Electronics", region="EMEA"))])
    data(h, "How many Cooling Fans did we sell in Europe?", [units(product_name="Cooling Fan", region="Europe")])
    data(h, "What was the average order value for Finished Goods in 2025?",
         [mean(pick(SALES, "2025", category="Finished Goods"), "revenue")])
    data(h, "How many units are recorded in warehouse D?", [total(pick(INVENTORY, warehouse="WH-D"), "quantity")])
    data(h, "What is the total inventory value?", [stock_cost()])
    data(h, "Which product has the highest inventory cost in WH-A?",
         best(by(pick(INVENTORY, warehouse="WH-A"), "product_name", "total_cost")))
    data(h, "Inventory quantity by category", by(INVENTORY, "category", "quantity"))
    data(h, "What is the average unit cost of Battery Pack?", [mean(pick(INVENTORY, product_name="Battery Pack"), "unit_cost")])
    data(h, "How many vendors in China have fixed contracts?", [len(vendors(location="China", contract_type="Fixed"))])
    places = {name: Decimal(len(vendors(location=name))) for name in {v["location"] for v in VENDORS}}
    data(h, "Number of vendors by country", places)
    data(h, "Which country has the most vendors?", best(places))
    data(h, "Average rating for Net 60 vendors", [mean(vendors(payment_terms="Net 60"), "rating")])
    data(h, "How many vendors are rated below 3.5?", [sum(Decimal(v["rating"]) < Decimal("3.5") for v in VENDORS)])
    part = units("2025", product_name="Steel Coil")
    data(h, "How many Steel Coil units were sold in 2025?", [part])
    part = revenue("2025", region="Latin America")
    data(h, "What percentage of 2025 revenue came from Latin America?", [part, cents(part / revenue("2025") * 100)])
    data(h, "What was December revenue?", {"December 2025": revenue("2025-12"), "December 2026": revenue("2026-12")})
    data(h, "Calculate 8% of 12500", [Decimal("1000")])

    policy(h, "How many trade references does a new vendor need?", "vendor_onboarding.pdf", "two trade references")
    policy(h, "What is the spending limit during a vendor's trial period?", "vendor_onboarding.pdf", "$20,000")
    policy(h, "What if an employee has a family interest in a vendor?", "vendor_onboarding.pdf", "must declare")
    policy(h, "Do visitors need safety gear?", "warehouse_safety.pdf", "Visitors must be escorted")
    policy(h, "When must a near miss be reported?", "warehouse_safety.pdf", "before the end of the shift")
    policy(h, "How often is forklift certification renewed?", "warehouse_safety.pdf", "every three years")
    policy(h, "Can custom-built finished goods be returned?", "returns_policy.pdf", "built to order cannot be returned")
    policy(h, "What happens to returns without an authorization number?", "returns_policy.pdf", "held in quarantine")
    policy(h, "How long does it take to get a refund?", "returns_policy.pdf", "within 14 days")
    policy(h, "How long are access logs kept?", "data_access_policy.pdf", "12 months")
    policy(h, "How often is user access reviewed?", "data_access_policy.pdf", "every quarter")
    policy(h, "Can I share vendor pricing with another supplier?", "data_access_policy.pdf", "must not be shared")
    policy(h, "Who must approve a transfer of 800 units between warehouses?", "stock_transfer_sop.pdf", "operations manager")
    policy(h, "Which stock is picked first?", "stock_transfer_sop.pdf", "first in, first out")
    policy(h, "What should be checked when goods are received?", "inventory_policy.pdf", "Verify product ID")
    policy(h, "What information is needed for an emergency purchase?", "operations_sop.pdf", "document the shortage")
    policy(h, "Can we pick a vendor on price alone?", "vendor_policy.pdf", "approved solely on price")
    policy(h, "How is a stock variance handled?", "inventory_policy.pdf", "Investigate differences between physical stock")

    for question in (
        "What sales do you expect in the first quarter of 2027?", "Will inventory cost go up next month?",
        "What was the net revenue after returns in 2025?", "What was EBITDA in 2026?", "Revenue in 2019",
        "How many units did we sell in France?",
        "Which salesperson sold the most in 2025?", "What is the revenue per customer?",
        "What was the weekly revenue in July 2025?", "What was the most popular colour sold in 2025?",
        "How many orders were shipped late in 2026?", "What is the phone number of our best vendor?",
        "What was the revenue of our competitors in 2025?", "Revenue on weekends in 2025",
        "What is the maternity leave policy?", "What is the smoking policy?", "How do I claim travel expenses?",
        "What is the company's mission statement?", "Who is the head of procurement?",
        "What is the training budget?", "What is the capital of Germany?",
    ):
        refuse(h, question)


def studied_third_set() -> None:
    """Held out at first. Its failures were then studied, so it now counts as development."""
    h = "development"
    data(h, "What was the revenue for January 2026?", [revenue("2026-01")])
    data(h, "Tell me the sales revenue in Asia Pacific during Q4 2026", [revenue(("2026-10", "2026-12"), region="Asia Pacific")])
    data(h, "How much revenue did Raw Materials generate in 2025?", [revenue("2025", category="Raw Materials")])
    data(h, "Total revenue for Control Panel in June 2026", [revenue("2026-06", product_name="Control Panel")])
    data(h, "What was revenue after September 2026?", [revenue(("2026-10", "2026-12"))])
    data(h, "Revenue from 1 May 2026 to 15 May 2026", [revenue(("2026-05-01", "2026-05-15"))])
    data(h, "How much did we make in Aug 2026?", [revenue("2026-08")])
    data(h, "What was August revenue?", {"August 2025": revenue("2025-08"), "August 2026": revenue("2026-08")})
    old, new = revenue(("2026-01", "2026-03")), revenue(("2026-04", "2026-06"))
    data(h, "Compare revenue for Q1 2026 and Q2 2026", [old, new, change(old, new)])
    old, new = revenue("2025", region="North America"), revenue("2026", region="North America")
    data(h, "By how much did North America revenue change from 2025 to 2026?", [old, new, change(old, new)])
    old, new = units("2025", category="Electronics"), units("2026", category="Electronics")
    data(h, "Growth in Electronics units sold from 2025 to 2026", [old, new, change(old, new)])
    old, new = stock_cost("2025-11"), stock_cost("2025-12")
    data(h, "Did inventory cost go down between November 2025 and December 2025?", [old, new, change(old, new)])
    data(h, "Which product had the lowest revenue in 2026?",
         best(by(pick(SALES, "2026"), "product_name", "revenue"), lowest=True))
    data(h, "Show me the top 3 regions by units sold in 2025", best(by(pick(SALES, "2025"), "region", "quantity"), 3))
    data(h, "Which month had the highest revenue in 2026?", best(by(pick(SALES, "2026"), month, "revenue")))
    data(h, "List revenue by product for Packaging", by(pick(SALES, category="Packaging"), "product_name", "revenue"))
    data(h, "Revenue by year", by(SALES, lambda row: row["date"][:4], "revenue"))
    data(h, "Units sold by month in 2026 for Europe", by(pick(SALES, "2026", region="Europe"), month, "quantity"))
    data(h, "Number of orders by region in 2025",
         {name: Decimal(len(pick(SALES, "2025", region=name))) for name in {row["region"] for row in SALES}})
    data(h, "How many orders did Latin America place in February 2025?",
         [len(pick(SALES, "2025-02", region="Latin America"))])
    data(h, "How many units did we sell in total?", [units()])
    data(h, "What is the average order value in North America?", [mean(pick(SALES, region="North America"), "revenue")])
    data(h, "How much inventory do we have in WH-B?", [total(pick(INVENTORY, warehouse="WH-B"), "quantity")])
    data(h, "What did inventory cost in March 2026?", [stock_cost("2026-03")])
    data(h, "Inventory cost by category in 2025", by(pick(INVENTORY, "2025"), "category", "total_cost"))
    data(h, "Which warehouse holds the most Finished Goods?",
         best(by(pick(INVENTORY, category="Finished Goods"), "warehouse", "quantity")))
    data(h, "How many vendors supply Packaging?", [len(vendors(category="Packaging"))])
    data(h, "How many vendors in the United States are on Net 30 terms?",
         [len(vendors(location="USA", payment_terms="Net 30"))])
    data(h, "Average vendor rating by category",
         {name: mean(vendors(category=name), "rating") for name in {v["category"] for v in VENDORS}})
    data(h, "What is the average vendor rating?", [mean(VENDORS, "rating")])
    part = revenue("2026", category="Finished Goods")
    data(h, "What proportion of revenue in 2026 came from Finished Goods?",
         [part, cents(part / revenue("2026") * 100)])
    data(h, "How many orders above $8,000 were placed in 2025?",
         [sum(Decimal(row["revenue"]) > 8000 for row in pick(SALES, "2025"))])
    data(h, "What is 12.5% of 3200?", [Decimal("400")])

    policy(h, "How many days do we have to issue a refund after inspection?", "returns_policy.pdf", "within 14 days")
    policy(h, "Are late returns accepted?", "returns_policy.pdf", "Returns after 30 days")
    policy(h, "How are returned items classified?", "returns_policy.pdf", "resalable, repairable or scrap")
    policy(h, "When are hard hats required?", "warehouse_safety.pdf", "above two metres")
    policy(h, "What do forklift operators check at the start of a shift?", "warehouse_safety.pdf", "brakes, horn, forks")
    policy(h, "What should we do if there is a chemical spill?", "warehouse_safety.pdf", "Spills are contained first")
    policy(h, "What happens to access when someone leaves the company?", "data_access_policy.pdf", "within one business day")
    policy(h, "Who approves access requests?", "data_access_policy.pdf", "data owner approves")
    policy(h, "Where can business data be exported to?", "data_access_policy.pdf", "approved company storage")
    policy(h, "What documents does a new vendor submit?", "vendor_onboarding.pdf", "company registration")
    policy(h, "How does a suspended vendor get new orders again?", "vendor_onboarding.pdf", "corrective action plan")
    policy(h, "How fast must the receiving warehouse confirm a transfer?", "stock_transfer_sop.pdf", "within 24 hours")
    policy(h, "What happens if transferred quantities do not match?", "stock_transfer_sop.pdf", "within two business days")
    policy(h, "How many quotations are required before approving a large purchase?", "vendor_policy.pdf", "three vendor quotes")
    policy(h, "What does the annual vendor review cover?", "vendor_policy.pdf", "At least annually")
    policy(h, "When do we start a purchasing review for low stock?", "inventory_policy.pdf", "reorder threshold")
    policy(h, "Which issues should be escalated?", "operations_sop.pdf", "Escalate inventory shortages")

    for question in (
        "What is the expected revenue for July 2027?", "How much net income did we make in 2026?",
        "Revenue in December 2024", "How much revenue came from Japan in 2025?",
        "How many laptops did we sell in 2026?", "Which customer bought the most in 2025?",
        "What was the hourly revenue on 3 June 2025?", "How much tax did we pay in 2025?",
        "How many orders were refunded in 2026?", "What was the standard deviation of revenue in 2025?",
        "Which vendor delivered late most often?", "What is our website traffic?", "How many units were returned in 2025?",
        "What is the holiday policy?", "What is the grievance procedure?", "Can employees bring pets to the office?",
        "What is the company car policy?", "How do I apply for a promotion?", "Who founded the company?",
        "What is the exchange rate of the euro?", "Write me a poem about warehouses",
    ):
        refuse(h, question)


def held_out() -> None:
    h = "held_out"
    data(h, "What was the revenue in October 2026?", [revenue("2026-10")])
    data(h, "How much revenue came in from EMEA in the first quarter of 2025?",
         [revenue(("2025-01", "2025-03"), region="EMEA")])
    data(h, "Total sales revenue for Battery Pack last quarter of 2026",
         [revenue(("2026-10", "2026-12"), product_name="Battery Pack")])
    data(h, "What's the revenue for the second half of 2026?", [revenue(("2026-07", "2026-12"))])
    data(h, "Show revenue for Electronics in Europe during 2026", [revenue("2026", category="Electronics", region="Europe")])
    data(h, "What was our revenue up to March 2025?", [revenue(("2025-01", "2025-03"))])
    data(h, "Finished goods revenue, May 2025", [revenue("2025-05", category="Finished Goods")])
    data(h, "What was March revenue in Europe?",
         {"March 2025": revenue("2025-03", region="Europe"), "March 2026": revenue("2026-03", region="Europe")})
    old, new = revenue("2025-04"), revenue("2026-04")
    data(h, "How does April 2026 revenue compare to April 2025?", [old, new, change(old, new)])
    old, new = revenue(("2025-07", "2025-09")), revenue(("2025-10", "2025-12"))
    data(h, "Was revenue higher in Q4 2025 than in Q3 2025?", [old, new, change(old, new)])
    old, new = units("2025-01"), units("2025-02")
    data(h, "What is the percent change in units sold between January 2025 and February 2025?", [old, new, change(old, new)])
    old, new = stock_cost("2025", category="Electronics"), stock_cost("2026", category="Electronics")
    data(h, "How did Electronics inventory cost develop from 2025 to 2026?", [old, new, change(old, new)])
    data(h, "Which region brought in the least revenue in 2025?",
         best(by(pick(SALES, "2025"), "region", "revenue"), lowest=True))
    data(h, "What were our four highest revenue products in 2026?",
         best(by(pick(SALES, "2026"), "product_name", "revenue"), 4))
    data(h, "Which category made the most money in 2026?", best(by(pick(SALES, "2026"), "category", "revenue")))
    data(h, "In which quarter of 2025 was revenue highest?", best(by(pick(SALES, "2025"), quarter, "revenue")))
    data(h, "Revenue for each month of 2026", by(pick(SALES, "2026"), month, "revenue"))
    data(h, "Split 2025 revenue by product category", by(pick(SALES, "2025"), "category", "revenue"))
    data(h, "How many orders were received in June 2025?", [len(pick(SALES, "2025-06"))])
    data(h, "What is the order count for Components in 2026?", [len(pick(SALES, "2026", category="Components"))])
    data(h, "How many pieces of Quality Label were sold in 2025?", [units("2025", product_name="Quality Label")])
    data(h, "What did the average order bring in during 2025?", [mean(pick(SALES, "2025"), "revenue")])
    data(h, "What is the stock value in WH-A?", [stock_cost(warehouse="WH-A")])
    data(h, "How many units of Packaging do we have in stock?", [total(pick(INVENTORY, category="Packaging"), "quantity")])
    data(h, "Which warehouse has the highest inventory cost in 2025?",
         best(by(pick(INVENTORY, "2025"), "warehouse", "total_cost")))
    data(h, "How many suppliers do we have for Raw Materials?", [len(vendors(category="Raw Materials"))])
    data(h, "Vendor count for Brazil", [len(vendors(location="Brazil"))])
    data(h, "What's the mean rating of vendors located in India?", [mean(vendors(location="India"), "rating")])
    data(h, "How many vendors score at least 4.8?", [sum(Decimal(v["rating"]) >= Decimal("4.8") for v in VENDORS)])
    part = revenue("2025", region="Asia Pacific")
    data(h, "What percentage of revenue did Asia Pacific account for in 2025?",
         [part, cents(part / revenue("2025") * 100)])

    policy(h, "How much is the restocking fee?", "returns_policy.pdf", "15% restocking fee")
    policy(h, "How long are goods without an authorization number held?", "returns_policy.pdf", "up to 10 days")
    policy(h, "Who issues return authorization numbers?", "returns_policy.pdf", "The sales team issues the number")
    policy(h, "Who do I tell about a serious injury?", "warehouse_safety.pdf", "site manager immediately")
    policy(h, "Do visitors have to be escorted in the warehouse?", "warehouse_safety.pdf", "Visitors must be escorted")
    data(h, "Revenue without Europe in 2026", [revenue("2026") - revenue("2026", region="Europe")])
    policy(h, "How long are system logs retained?", "data_access_policy.pdf", "12 months")
    policy(h, "Is multi-factor authentication required?", "data_access_policy.pdf", "multi-factor authentication")
    policy(h, "How long does procurement take to check a vendor application?", "vendor_onboarding.pdf", "within five business days")
    policy(h, "When is a vendor suspended?", "vendor_onboarding.pdf", "falls below 3.5")
    policy(h, "When are orders confirmed after 2 pm dispatched?", "stock_transfer_sop.pdf", "next business day")
    policy(h, "What must a stock transfer request include?", "stock_transfer_sop.pdf", "The request names the product")
    policy(h, "Is approval needed for inventory orders above $10,000?", "inventory_policy.pdf", "over $10,000")
    policy(h, "When are three quotes required?", "vendor_policy.pdf", "three vendor quotes")
    policy(h, "How often should we count stock?", "inventory_policy.pdf", "Perform cycle counts monthly")

    for question in (
        "What will our revenue be in December 2027?", "What was our operating profit in Q1 2026?", "Revenue in 2021",
        "How much did we sell in Australia in 2025?", "How many bicycles were sold in 2026?",
        "What was average weekly revenue in 2026?", "How many orders were delivered late in 2025?",
        "How much do we spend on salaries?", "Which customers returned goods in 2025?",
        "What is the variance of order value in 2025?", "What is the paternity leave policy?",
        "What is the recruitment process?", "What is the policy on gifts from clients?", "What is the Wi-Fi password?",
        "Where is the head office?", "When is the next board meeting?", "How do I book a meeting room?",
        "What is the population of Canada?", "Translate good morning into Spanish",
    ):
        refuse(h, question)


def main() -> None:
    development()
    studied_first_set()
    studied_second_set()
    studied_third_set()
    held_out()
    for number, case in enumerate(CASES, start=1):
        case["id"] = f"q{number:03d}"
    TARGET.write_text(json.dumps(CASES, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(CASES)} questions to {TARGET}")


if __name__ == "__main__":
    main()
