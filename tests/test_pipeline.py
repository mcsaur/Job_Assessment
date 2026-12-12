"""Pipeline data-quality assertions. One or more per rule in 01-cleaned-schema (esp. §8)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from app.config import LOCAL_PER_USD
from app.pipeline import clean, dedup, model


# --- §1 Load -------------------------------------------------------------------------------
def test_raw_shape(raw):
    assert raw.shape == (5125, 19)


def test_region_na_survives_load(raw):
    """Landmine 1: default NA parsing would null North America."""
    assert raw["region"].isna().sum() == 0
    assert (raw["region"] == "NA").sum() > 1000


def test_blanks_become_null_and_cells_stripped(raw):
    assert raw["contact_email"].isna().any()
    assert not (raw.astype(str) == "").any().any()
    sample = raw["status"].dropna()
    assert (sample == sample.str.strip()).all()


def test_wrong_columns_raise(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("invoice_id,foo\nINV-1,x\n")
    from app.pipeline.load import load_raw
    with pytest.raises(ValueError, match="Unexpected columns"):
        load_raw(p)


# --- §2 Normalization ----------------------------------------------------------------------
def test_unmapped_status_raises():
    with pytest.raises(ValueError, match="status.*weird"):
        clean.normalize_categorical(pd.Series(["paid", "weird"]), "status")


def test_null_in_non_nullable_raises():
    with pytest.raises(ValueError, match="region"):
        clean.normalize_categorical(pd.Series(["NA", None]), "region")


@pytest.mark.parametrize("col,raw_value,expected", [
    ("plan", "Tier 2", "pro"), ("plan", "ENT", "enterprise"), ("plan", "start", "starter"),
    ("billing_cycle", "Yearly", "annual"), ("status", "charged_back", "refunded"),
    ("status", "in_review", "pending"), ("status", "canceled", "void"),
    ("status", "Complete", "paid"), ("status", "declined", "failed"),
    ("payment_method", "Wire Transfer", "wire"), ("churned", "Y", "true"),
    ("churned", "0", "false"), ("region", "na", "NA"), ("currency", "gbp", "GBP"),
])
def test_normalization_map(col, raw_value, expected):
    assert clean.normalize_categorical(pd.Series([raw_value]), col).iloc[0] == expected


def test_all_categoricals_canonical(invoices):
    for col, allowed in clean.CANONICAL_VALUES.items():
        if col == "churned":
            assert invoices[col].map(type).eq(bool).all()
            continue
        assert set(invoices[col].dropna().unique()) <= allowed, col
    assert set(invoices["region"]) == {"NA", "EMEA", "APAC", "LATAM"}
    assert invoices["region"].notna().all()
    assert (invoices["region"] == "NA").sum() > 1000


def test_payment_method_blank_is_null(invoices):
    assert invoices["payment_method"].isna().any()


@pytest.mark.parametrize("raw_value,currency,expected", [
    ("4900.00", "USD", "4900.00"), ("$4,900.00", "USD", "4900.00"),
    ("$-4,900.00", "USD", "-4900.00"), ("-4900.00", "USD", "-4900.00"),
    ("31432", "USD", "31432.00"), ("1,200.00 EUR", "EUR", "1200.00"),
    ("€142.88", "EUR", "142.88"), ("£10.50", "GBP", "10.50"), ("99.00 GBP", "GBP", "99.00"),
])
def test_parse_amount(raw_value, currency, expected):
    assert clean.parse_amount(raw_value, currency) == Decimal(expected)


def test_amount_marker_must_match_currency():
    with pytest.raises(ValueError, match="disagrees"):
        clean.parse_amount("€100.00", "USD")


def test_refunded_negative_and_sign_anomalies_resolved(invoices):
    ref = invoices[invoices["status"] == "refunded"]
    assert (ref["amount_usd"] < 0).all()
    # 2 raw anomalies, both removed by dedup (00-A4)
    assert not invoices["amount_sign_anomaly"].any()


def test_sign_anomaly_flagged_before_dedup(raw):
    norm = clean.normalize(dedup.drop_exact_duplicates(raw))
    assert norm["amount_sign_anomaly"].sum() == 2


@pytest.mark.parametrize("raw_value,expected,ambiguous", [
    ("2024-01-05", date(2024, 1, 5), False),
    ("2024/01/05", date(2024, 1, 5), False),
    ("01/05/2024", date(2024, 1, 5), False),     # US month-first
    ("Jan 5 2024", date(2024, 1, 5), False),
    ("05-01-2024", date(2024, 1, 5), True),      # day-first, ambiguous (00-A5)
    ("25-01-2024", date(2024, 1, 25), False),    # day-first, unambiguous
])
def test_parse_date(raw_value, expected, ambiguous):
    assert clean.parse_date(raw_value) == (expected, ambiguous)


def test_unparseable_date_raises():
    with pytest.raises(ValueError):
        clean.parse_date("2024.01.05")


def test_ambiguous_date_counts(invoices, raw):
    """88 raw invoice dates are ambiguous dash dates (00-A5); some lost to dedup."""
    raw_amb = sum(clean.parse_date(v)[1] for v in raw["invoice_date"])
    assert raw_amb == 88
    assert 0 < invoices["invoice_date_ambiguous"].sum() <= 88
    assert invoices["signup_date_ambiguous"].sum() > 0


def test_no_null_dates_or_amounts(invoices):
    for col in ("invoice_date", "signup_date", "amount_local", "amount_usd"):
        assert invoices[col].notna().all(), col


def test_clean_email():
    assert clean.clean_email("billing_at_acme.com") == ("billing@acme.com", True, False)
    assert clean.clean_email("not-an-email") == (None, False, True)
    assert clean.clean_email(None) == (None, False, False)
    assert clean.clean_email("a@b.co") == ("a@b.co", False, False)


def test_emails_repaired_in_data(invoices):
    assert invoices["email_repaired"].sum() > 0
    valid = invoices["contact_email"].dropna()
    assert valid.str.match(clean.EMAIL_RE.pattern).all()
    assert not valid.str.contains("_at_").any()


def test_numeric_ranges(invoices):
    assert (invoices["seats"] >= 1).all()
    assert set(invoices["discount_pct"].unique()) <= clean.ALLOWED_DISCOUNTS
    assert (invoices["support_tickets"] >= 0).all()
    assert invoices["csat_score"].dropna().between(1, 5).all()
    assert invoices["csat_score"].isna().any()


# --- §3 Validate ---------------------------------------------------------------------------
def test_validate_rejects_bad_id(invoices):
    bad = invoices.copy()
    bad.loc[bad.index[0], "invoice_id"] = "X-1"
    with pytest.raises(ValueError, match="invoice_id"):
        clean.validate(bad)


def test_id_formats(invoices):
    assert invoices["invoice_id"].str.fullmatch(r"INV-\d+").all()
    assert invoices["account_id"].str.fullmatch(r"ACC-\d+").all()


# --- §4 Dedup ------------------------------------------------------------------------------
def test_dedup_counts(raw, invoices, audit):
    assert len(dedup.drop_exact_duplicates(raw)) == 5043
    assert len(invoices) == 5000
    assert invoices["invoice_id"].is_unique
    assert len(audit) == 43
    assert audit["conflict"].sum() == 16
    assert invoices["dedup_conflict"].sum() == 16


def test_dedup_precedence():
    df = pd.DataFrame({
        "invoice_id": ["INV-1", "INV-1", "INV-2", "INV-2", "INV-3", "INV-3", "INV-4"],
        "status": ["pending", "paid", "paid", "refunded", "failed", "void", "pending"],
    })
    kept, audit = dedup.resolve_near_duplicates(df)
    got = dict(zip(kept["invoice_id"], kept["status"]))
    assert got == {"INV-1": "paid", "INV-2": "refunded", "INV-3": "void", "INV-4": "pending"}
    assert audit["conflict"].all() and len(audit) == 3


def test_audit_status_kept_is_highest_rank(audit):
    for _, row in audit.iterrows():
        seen = row["statuses_seen"].split(",")
        assert row["status_kept"] == max(seen, key=dedup.STATUS_RANK.get)


# --- §5 FX ---------------------------------------------------------------------------------
def test_fx_divides():
    """Landmine 2: divide by local-per-USD, never multiply."""
    assert model.to_usd(Decimal("108.00"), "EUR", LOCAL_PER_USD) == Decimal("100.00")
    assert model.to_usd(Decimal("127.00"), "GBP", LOCAL_PER_USD) == Decimal("100.00")
    assert model.to_usd(Decimal("-50.00"), "USD", LOCAL_PER_USD) == Decimal("-50.00")


def test_amount_mismatch_rate_low(invoices):
    """Validates A1 FX direction and amount parsing end-to-end."""
    assert invoices["amount_mismatch"].mean() < 0.01


# --- §6 Derived ----------------------------------------------------------------------------
def test_derived_columns(invoices):
    row = invoices.iloc[0]
    assert row["list_price_usd"] == model.LIST_PRICE_USD[row["plan"]]
    assert row["billed_months"] == model.BILLED_MONTHS[row["billing_cycle"]]
    disc = 1 - row["discount_pct"] / 100
    assert row["mrr_usd"] == pytest.approx(row["list_price_usd"] * row["seats"] * disc, abs=0.01)
    assert row["expected_amount_usd"] == pytest.approx(row["mrr_usd"] * row["billed_months"], abs=0.02)


def test_future_dated_and_is_revenue(invoices, settings):
    fut = invoices["invoice_date"] > settings.as_of_date
    assert (invoices["is_future_dated"] == fut).all()
    assert fut.sum() > 0
    expected = invoices["status"].isin(["paid", "refunded"]) & ~fut
    assert (invoices["is_revenue"] == expected).all()


# --- §7 Output table + spec 02 views ------------------------------------------------------
def test_db_table_columns(con):
    cols = [r[0] for r in con.execute("DESCRIBE invoices").fetchall()]
    assert cols == model.INVOICE_COLUMNS
    types = dict((r[0], r[1]) for r in con.execute("DESCRIBE invoices").fetchall())
    assert types["amount_usd"].startswith("DECIMAL") and types["invoice_date"] == "DATE"


def test_revenue_events_view(con):
    bad = con.execute(
        "SELECT count(*) FROM revenue_events WHERE status NOT IN ('paid','refunded') OR is_future_dated"
    ).fetchone()[0]
    assert bad == 0


def test_accounts_view(con):
    n, distinct = con.execute(
        "SELECT count(*), count(DISTINCT account_id) FROM accounts").fetchone()
    assert n == distinct
    churned_mrr = con.execute("SELECT sum(mrr_usd) FROM accounts WHERE churned").fetchone()[0]
    assert churned_mrr == 0
    # accounts with only future-dated invoices are excluded
    only_future = con.execute("""
        SELECT count(*) FROM (SELECT account_id FROM invoices GROUP BY 1
                              HAVING bool_and(is_future_dated)) f
        JOIN accounts USING (account_id)""").fetchone()[0]
    assert only_future == 0


def test_accounts_latest_invoice_attributes(con, invoices):
    """00-A2: attributes from the latest non-future invoice, tie-break highest invoice_id."""
    inv = invoices[~invoices["is_future_dated"]].copy()
    inv["_n"] = inv["invoice_id"].str[4:].astype(int)
    latest = inv.sort_values(["invoice_date", "_n"]).groupby("account_id").tail(1)
    expected = dict(zip(latest["account_id"], latest["plan"]))
    got = dict(con.execute("SELECT account_id, plan FROM accounts").fetchall())
    assert got == expected


def test_accounts_net_revenue_reconciles(con):
    total_acc = con.execute("SELECT sum(net_revenue_usd) FROM accounts").fetchone()[0]
    total_rev = con.execute("SELECT sum(amount_usd) FROM revenue_events").fetchone()[0]
    assert total_acc == total_rev
