"""Let many demo visitors ask questions at the same time, and report response times and failures.

    python scripts/load_test.py http://127.0.0.1:8000 --users 20

Each visitor opens the page, signs in to the demo account and asks 5 questions with a short pause between them.
The exit code is 1 if a request failed.
"""
from __future__ import annotations

import argparse
import math
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import requests

QUESTIONS = [
    "What was July revenue?", "Show revenue by region", "Top 3 products by revenue in 2025",
    "Summarize recorded inventory levels.", "What is the inventory reorder policy?", "Who approves large transfers?",
    "What will revenue be next year?", "What is low in WH-B?",
]


def visit(address: str, number: int, questions: int) -> list[tuple[str, int, float]]:
    """Behave like one visitor. Status 0 stands for a connection that failed or took over a minute."""
    order = random.Random(number)
    results = []
    session = requests.Session()

    def call(name: str, method: str, path: str, **options) -> None:
        started = time.monotonic()
        try:
            status = session.request(method, address + path, timeout=60, **options).status_code
        except requests.RequestException:
            status = 0
        results.append((name, status, time.monotonic() - started))

    call("page", "GET", "/login.html")
    call("sign in", "POST", "/login/demo", json={"role": "viewer"})
    # The session cookie is marked secure. Requests would not send it to http://127.0.0.1 otherwise.
    for cookie in session.cookies:
        cookie.secure = address.startswith("https")
    for question in order.choices(QUESTIONS, k=questions):
        call("question", "POST", "/chat", json={"query": question})
        time.sleep(order.uniform(1, 3))
    return results


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("address")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--questions", type=int, default=5)
    options = parser.parse_args()
    with ThreadPoolExecutor(options.users) as pool:
        visits = pool.map(lambda n: visit(options.address.rstrip("/"), n, options.questions), range(options.users))
        results = [item for items in visits for item in items]
    for name in ("page", "sign in", "question"):
        times = [seconds for kind, _, seconds in results if kind == name]
        statuses = Counter(status for kind, status, _ in results if kind == name)
        print(f"{name:9} {len(times):4} requests  median {percentile(times, .5):6.2f} s  95th percentile "
              f"{percentile(times, .95):6.2f} s  slowest {max(times):6.2f} s  statuses {dict(statuses)}")
    failed = sum(status != 200 for _, status, _ in results)
    print(f"{failed} of {len(results)} requests failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
