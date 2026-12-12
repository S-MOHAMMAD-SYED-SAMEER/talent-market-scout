"""Pay quotes: verification, parsing and conversion."""

import pytest

from scout.jsearch import to_posting
from scout.pay import PayRejected, conversion_notes, outlier_notes, salary_for


def posting(text="", **fields):
    return to_posting({"job_id": "1", "job_title": "Data Analyst", "job_description": text, **fields})


def salary(quote, country="us", currency=None, text=None):
    currency = currency or {"in": "INR", "us": "USD", "gb": "GBP"}[country]
    return salary_for(posting(text or f"We offer: {quote} and more."), quote, country, currency)


@pytest.mark.parametrize(
    "quote, country, low, high",
    [
        # Real postings from JSearch
        ("$300/hr", "us", 624_000, 624_000),
        ("$110,000–$120,000 annually", "us", 110_000, 120_000),
        ("$163,500 – $190,500, depending on levels of skills", "us", 163_500, 190_500),
        ("65K80K a month", "in", 780_000, 960_000),
        # Indian formats
        ("8-12 LPA", "in", 800_000, 1_200_000),
        ("₹ 12.5 LPA", "in", 1_250_000, 1_250_000),
        ("INR 8,00,000 - 12,00,000 per annum", "in", 800_000, 1_200_000),
        ("6 lakhs to 9 lakhs per year", "in", 600_000, 900_000),
        ("1.2 Cr CTC", "in", 12_000_000, 12_000_000),
        ("Rs. 50,000/- to Rs. 60,000/- per month", "in", 600_000, 720_000),
        ("between 10 and 15 LPA", "in", 1_000_000, 1_500_000),
        ("50000 - 1 lakh per month", "in", 600_000, 1_200_000),
        # Other formats
        ("$120-150k", "us", 120_000, 150_000),
        ("$50/hr - $60/hr", "us", 104_000, 124_800),
        ("$25 per hour, 40 hours a week", "us", 52_000, 52_000),
        ("90,000 USD per year", "us", 90_000, 90_000),
        ("£400 per day", "gb", 104_000, 104_000),
        ("monthly salary: $5,000", "us", 60_000, 60_000),
    ],
)
def test_reads_the_quote(quote, country, low, high):
    result = salary(quote, country)
    assert (result["low"], result["high"]) == (low, high)
    assert result["value"] == (low + high) / 2
    assert result["source"] == "text"


def test_one_sided_amounts_are_marked():
    assert salary("up to $150,000 per year")["limit"] == "up to"
    assert salary("Upto 10 LPA", "in")["limit"] == "up to"
    assert salary("starting at $90,000 a year")["limit"] == "at least"
    assert salary("10+ LPA", "in")["limit"] == "at least"


@pytest.mark.parametrize(
    "quote, text, reason",
    [
        ("$120,000 a year", "We pay $110,000 a year.", "not in the posting"),
        ("$120,000 a year", "Estimated salary: $120,000 a year", "estimate"),
        ("$120,000 a year", "$120,000 a year (predicted)", "estimate"),
        ("$30 billion", "NTT DATA is a $30 billion business", "not a believable salary"),
        ("$5,000", "Signing bonus $5,000", "period"),
        ("5-8 years", "5-8 years of experience", "no pay amount"),
        ("Competitive salary", "Competitive salary", "no pay amount"),
    ],
)
def test_rejects_what_cannot_be_trusted(quote, text, reason):
    with pytest.raises(PayRejected, match=reason):
        salary(quote, text=text)


def test_line_breaks_in_the_posting_do_not_matter():
    assert salary("$110,000 - $120,000 a year", text="Pay:\n$110,000 -\n  $120,000 a year")["low"] == 110_000


def test_no_quote_means_no_salary():
    assert salary_for(posting("No pay here"), "", "us", "USD") is None


def test_jsearch_fields_win_over_the_text():
    job = posting("$1 per hour", job_min_salary=40, job_max_salary=50, job_salary_period="HOUR")
    result = salary_for(job, "$1 per hour", "us", "USD")
    assert (result["source"], result["low"], result["high"]) == ("field", 83_200, 104_000)


def test_conversions_are_recorded():
    converted = salary("$50 per hour", "us", currency="INR")
    assert converted["low"] == round(50 * 2080 * 92.42)
    notes = " ".join(conversion_notes([converted, salary("up to 10 LPA", "in")], "INR"))
    assert "per hour was multiplied by 2080" in notes
    assert "1 USD = 92.42 INR" in notes
    assert "up to X" in notes


def test_outliers_are_flagged_but_not_exactly_at_the_limit():
    quotes = ["$300/hr", "$177,000 a year", "$531,000 a year", "$59,000 a year", "$58,000 a year"]
    notes = outlier_notes([salary(quote) for quote in quotes], 177_000, "USD")
    assert len(notes) == 2  # 531,000 is exactly 3x and 59,000 exactly a third
    assert '"$300/hr" is USD 624,000 a year, more than 3 times the median (USD 177,000)' in notes[0]
    assert '"$58,000 a year"' in notes[1] and "less than 1/3 of the median" in notes[1]


def test_no_salaries_have_no_outliers():
    assert outlier_notes([], None, "USD") == []
