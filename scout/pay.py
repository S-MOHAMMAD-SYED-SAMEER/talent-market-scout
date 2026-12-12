"""Turns pay stated in a posting into one annual number. Plain Python, no LLM.

The LLM only points at the pay text (a quote). This file checks that the quote is
really in the posting, then reads the numbers, currency and period from the quote.
"""

import re

from scout import config
from scout.state import Posting, Salary

TIMES_PER_YEAR = {"year": 1, "month": 12, "week": 52, "day": 260, "hour": 2080}
LAKH, CRORE = 100_000, 10_000_000
UNITS = {
    "k": 1_000, "l": LAKH, "lpa": LAKH, "lakh": LAKH, "lakhs": LAKH, "lac": LAKH, "lacs": LAKH,
    "cr": CRORE, "crore": CRORE, "crores": CRORE,
    "m": 1_000_000, "mn": 1_000_000, "million": 1_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
}  # fmt: skip
CURRENCY_SIGNS = {
    "us$": "USD", "c$": "CAD", "ca$": "CAD", "a$": "AUD", "au$": "AUD", "s$": "SGD",
    "₹": "INR", "rs": "INR", "rs.": "INR", "£": "GBP", "€": "EUR",
}  # fmt: skip
CURRENCY_BY_COUNTRY = {
    "in": "INR", "us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "sg": "SGD", "ae": "AED",
    "de": "EUR", "fr": "EUR", "es": "EUR", "it": "EUR", "nl": "EUR", "ie": "EUR",
}  # fmt: skip
DOLLAR_COUNTRIES = {"us", "ca", "au", "sg"}

# One amount: "$120,000", "Rs. 8,00,000", "12.5 LPA", "65K", "90,000 USD"
CURRENCY = r"(?:US\$|CA?\$|AU?\$|S\$|\$|₹|£|€|(?:USD|INR|GBP|EUR|CAD|AUD|SGD|AED|Rs\.?)(?![a-z]))"
UNIT = r"(?:lpa|lakhs?|lacs?|crores?|cr|million|billion|mn|bn|k|l|m)(?![a-z])"


def amount_pattern(n: int) -> str:
    return (
        rf"(?P<before{n}>{CURRENCY})?\s*(?P<number{n}>\d[\d,]*(?:\.\d+)?)\+?\s*"
        rf"(?P<unit{n}>{UNIT})?\s*(?P<after{n}>{CURRENCY})?"
    )


PERIOD_WORD = r"(?:hour|hr|day|week|month|mo|year|yr|annum)"
BETWEEN = rf"(?:/-)?(?:\s*(?:/|per|an?)\s*{PERIOD_WORD})?\s*(?:-|–|—|to|and)\s*"
# The last option accepts a lost dash, as in the real posting "65K80K a month".
PAY = re.compile(rf"{amount_pattern(1)}(?:(?:{BETWEEN}|(?<=[kl])){amount_pattern(2)})?", re.IGNORECASE)

PERIODS = {
    "hour": r"(?:/|per|an?)\s*(?:hour|hr)\b|\bhourly\b",
    "day": r"(?:/|per|a)\s*day\b|\bdaily\b",
    "week": r"(?:/|per|a)\s*week\b|\bweekly\b",
    "month": r"(?:/|per|a)\s*(?:month|mo)\b|\bmonthly\b|\bp\.?m\b",
    "year": r"(?:/|per|a)\s*(?:year|yr|annum)\b|\bannual(?:ly)?\b|\byearly\b|lpa\b|\bp\.?a\b|\bctc\b",
}
UPPER_LIMIT = re.compile(r"\b(?:up\s?to|max(?:imum)?|as much as)\b", re.IGNORECASE)
LOWER_LIMIT = re.compile(r"\b(?:from|starting|min(?:imum)?|at least|above|more than)\b|\d\s*\w*\+", re.IGNORECASE)
NOT_STATED_BY_EMPLOYER = re.compile(r"\b(?:estimate[ds]?|est\.|predicted|prediction)", re.IGNORECASE)


class PayRejected(Exception):
    """The pay cannot be trusted. The message is the reason, shown in the run notes."""


def salary_for(posting: Posting, quote: str, country: str, currency: str) -> Salary | None:
    """The posting's annual salary in `currency`, or None if it states no pay.

    JSearch's own salary fields come first; otherwise we use the quote from the text.
    """
    low, high = posting["min_salary"], posting["max_salary"]
    if low or high:
        period = (posting["salary_period"] or "").lower()
        fields = {
            "low": low or high, "high": high or low, "period": period,
            "currency": CURRENCY_BY_COUNTRY.get(country, "USD"), "currency_stated": False,
            "limit": "" if low and high else ("at least" if low else "up to"),
        }  # fmt: skip
        return to_annual(posting["id"], f"{low or ''}-{high or ''} {period}", "field", fields, currency)
    if not quote.strip():
        return None
    check_quote(posting, quote)
    return to_annual(posting["id"], quote.strip(), "text", parse_quote(quote, country), currency)


def check_quote(posting: Posting, quote: str) -> None:
    """The quote must be in this posting word for word, and not be an estimate."""
    text, wanted = one_line(f"{posting['title']}\n{posting['description']}"), one_line(quote)
    position = text.find(wanted)
    if position < 0:
        raise PayRejected("the quote is not in the posting")
    nearby = text[max(0, position - 60) : position + len(wanted) + 30]
    if NOT_STATED_BY_EMPLOYER.search(nearby):
        raise PayRejected("labelled as an estimate")


def one_line(text: str) -> str:
    """Line breaks and repeated spaces do not matter when comparing."""
    return " ".join(text.split())


def parse_quote(quote: str, country: str) -> dict:
    """Read amounts, currency and period from the quote itself."""
    matches = list(PAY.finditer(quote))
    with_money_sign = [m for m in matches if m["before1"] or m["after1"] or m["unit1"] or m["unit2"] or m["before2"]]
    period = find_period(quote, (with_money_sign or matches)[0].start()) if matches else ""
    if not matches or (not with_money_sign and not period):
        raise PayRejected("no pay amount in the quote")
    match = (with_money_sign or matches)[0]

    low_unit, high_unit = (match["unit1"] or "").lower(), (match["unit2"] or "").lower()
    low = to_number(match["number1"])
    high = to_number(match["number2"]) if match["number2"] else low
    # "8-12 LPA" and "$120-150k": the unit belongs to both numbers.
    if high_unit and not low_unit and low < 1000:
        low_unit = high_unit
    if match["number2"] and low_unit and not high_unit and high < 1000:
        high_unit = low_unit
    low *= UNITS.get(low_unit, 1)
    high = high * UNITS.get(high_unit, 1) if match["number2"] else low

    limit = ""
    if not match["number2"]:
        limit = "up to" if UPPER_LIMIT.search(quote) else "at least" if LOWER_LIMIT.search(quote) else ""

    signs = [match[name] for name in ("before1", "after1", "before2", "after2") if match[name]]
    if signs:
        currency = read_currency(signs[0], country)
    elif UNITS.get(low_unit or high_unit) in (LAKH, CRORE):
        currency = "INR"
    else:
        currency = CURRENCY_BY_COUNTRY.get(country, "USD")
    stated = bool(signs) or UNITS.get(low_unit or high_unit) in (LAKH, CRORE)
    return {"low": low, "high": high, "period": period, "currency": currency, "currency_stated": stated, "limit": limit}


def to_number(text: str) -> float:
    return float(text.replace(",", ""))


def read_currency(sign: str, country: str) -> str:
    """'$' means the local dollar in the US, Canada, Australia and Singapore."""
    if sign == "$":
        return CURRENCY_BY_COUNTRY[country] if country in DOLLAR_COUNTRIES else "USD"
    return CURRENCY_SIGNS.get(sign.lower(), sign.upper())


def find_period(quote: str, amount_start: int) -> str:
    """The first period after the amount ('$25/hr, 40 hours a week'), else any before it."""
    for text in (quote[amount_start:], quote[:amount_start]):
        found = [(m.start(), name) for name, pattern in PERIODS.items() if (m := re.search(pattern, text, re.IGNORECASE))]
        if found:
            return min(found)[1]
    return ""


def to_annual(posting_id: str, quote: str, source: str, pay: dict, currency: str) -> Salary:
    """Convert to a yearly amount in the brief's currency, and check it is believable."""
    usd_rate = config.UNITS_PER_USD
    if pay["currency"] not in usd_rate:
        raise PayRejected(f"no exchange rate for {pay['currency']}")

    period = pay["period"]
    if not period:
        # "$163,500 - $190,500" can only be yearly. A small amount could be anything.
        if pay["low"] < config.YEARLY_IF_ABOVE.get(pay["currency"], 15_000):
            raise PayRejected("the period (year, month, hour) is not stated")
        period = "year"
    if period not in TIMES_PER_YEAR:
        raise PayRejected(f"unknown period '{period}'")

    low, high = sorted(amount * TIMES_PER_YEAR[period] for amount in (pay["low"], pay["high"]))
    low_usd, high_usd = low / usd_rate[pay["currency"]], high / usd_rate[pay["currency"]]
    if low_usd < config.MIN_YEARLY_PAY_USD or high_usd > config.MAX_YEARLY_PAY_USD:
        raise PayRejected("not a believable salary")

    rate = usd_rate[currency]
    return Salary(
        posting_id=posting_id,
        quote=quote,
        source=source,
        low=round(low_usd * rate),
        high=round(high_usd * rate),
        value=round((low_usd + high_usd) / 2 * rate),
        stated_currency=pay["currency"],
        currency_assumed=not pay["currency_stated"],
        stated_period=period,
        period_assumed=not pay["period"],
        limit=pay["limit"],
    )


def outlier_notes(salaries: list[Salary], middle: int | None, currency: str) -> list[str]:
    """Name every salary far from the median. It stays in the data: it may be real."""
    notes = []
    for salary in salaries:
        if salary["value"] > middle * config.OUTLIER_FACTOR:
            distance = f"more than {config.OUTLIER_FACTOR} times"
        elif salary["value"] < middle / config.OUTLIER_FACTOR:
            distance = f"less than 1/{config.OUTLIER_FACTOR} of"
        else:
            continue
        notes.append(
            f'"{salary["quote"]}" is {currency} {salary["value"]:,} a year, {distance} the median ({currency} {middle:,}). '
            "It is kept in the data; using the median and the middle 50% limits its effect"
        )
    return notes


def postings(count: int) -> str:
    return "1 posting" if count == 1 else f"{count} postings"


def conversion_notes(salaries: list[Salary], currency: str) -> list[str]:
    """Every conversion and guess behind the salary numbers, for the run notes."""
    notes = []
    for period, times in TIMES_PER_YEAR.items():
        count = sum(s["stated_period"] == period for s in salaries)
        if count and times > 1:
            notes.append(f"Pay given per {period} was multiplied by {times} to get a year ({postings(count)})")
    for other in sorted({s["stated_currency"] for s in salaries} - {currency}):
        count = sum(s["stated_currency"] == other for s in salaries)
        rate = config.UNITS_PER_USD[currency] / config.UNITS_PER_USD[other]
        notes.append(f"Pay in {other} was converted at 1 {other} = {rate:.4g} {currency}, {config.RATES_DATE} ({postings(count)})")
    for count, text in (
        (sum(s["period_assumed"] for s in salaries), "No pay period was stated; the amount is only believable per year"),
        (sum(s["currency_assumed"] for s in salaries), "No currency was stated; the country's currency was assumed"),
        (sum(s["limit"] == "up to" for s in salaries), "Pay was only 'up to X'; X was used, so it may be overstated"),
        (sum(s["limit"] == "at least" for s in salaries), "Only a minimum was stated; it was used, so pay may be understated"),
    ):
        if count:
            notes.append(f"{text} ({postings(count)})")
    return notes
