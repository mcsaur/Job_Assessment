"""Field normalization and validation. Implements 01-cleaned-schema §2 and §3.

All normalization maps live here, as data. Matching is on `value.strip().lower()`.
An unmapped value raises ValueError naming the column and value (dirty data fails loudly).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import pandas as pd

# --- 01 §2: categorical maps (raw lowercased variant -> canonical) -------------------------
NORMALIZATION_MAPS: dict[str, dict[str, str | None]] = {
    "plan": {
        "starter": "starter", "start": "starter", "tier 1": "starter",
        "pro": "pro", "professional": "pro", "tier 2": "pro",
        "enterprise": "enterprise", "ent": "enterprise", "tier 3": "enterprise",
    },
    "billing_cycle": {
        "monthly": "monthly",
        "annual": "annual", "annually": "annual", "yearly": "annual",
    },
    "status": {
        "paid": "paid", "complete": "paid", "completed": "paid", "success": "paid",
        "pending": "pending", "in_review": "pending", "awaiting": "pending",
        "failed": "failed", "declined": "failed", "error": "failed",
        "refunded": "refunded", "refund": "refunded", "charged_back": "refunded",
        "void": "void", "cancelled": "void", "canceled": "void",
    },
    "payment_method": {
        "credit_card": "credit_card", "credit card": "credit_card",
        "ach": "ach",
        "wire": "wire", "wire transfer": "wire",
        "invoice": "invoice",
    },
    "churned": {
        "true": "true", "yes": "true", "y": "true", "1": "true",
        "false": "false", "no": "false", "n": "false", "0": "false",
    },
    "region": {"na": "NA", "emea": "EMEA", "apac": "APAC", "latam": "LATAM"},
    "currency": {"usd": "USD", "eur": "EUR", "gbp": "GBP"},
}

# Columns where a null raw value is allowed (stays null). All others must be non-null.
NULLABLE_CATEGORICALS: set[str] = {"payment_method"}

CANONICAL_VALUES: dict[str, set[str]] = {
    col: {v for v in m.values() if v is not None} for col, m in NORMALIZATION_MAPS.items()
}

ALLOWED_DISCOUNTS: set[int] = {0, 10, 15, 20, 25}

# --- 01 §2a: amount symbols/codes ----------------------------------------------------------
CURRENCY_MARKERS: dict[str, str] = {"$": "USD", "€": "EUR", "£": "GBP",
                                    "USD": "USD", "EUR": "EUR", "GBP": "GBP"}
_MARKER_RE = re.compile(r"[$€£]|USD|EUR|GBP")
_AMOUNT_STRIP_RE = re.compile(r"[$€£,\s]|USD|EUR|GBP")

# --- 01 §2b: date formats, tried in order; exactly one must match --------------------------
DATE_FORMATS: list[tuple[str, re.Pattern[str], str]] = [
    ("iso", re.compile(r"^\d{4}-\d{2}-\d{2}$"), "%Y-%m-%d"),
    ("ymd_slash", re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$"), "%Y/%m/%d"),
    ("mdy_slash", re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$"), "%m/%d/%Y"),
    ("mon_d_yyyy", re.compile(r"^[A-Za-z]{3} \d{1,2} \d{4}$"), "%b %d %Y"),
    ("dmy_dash", re.compile(r"^\d{1,2}-\d{1,2}-\d{4}$"), "%d-%m-%Y"),  # day-first, 00-A5
]

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ------------------------------------------------------------------------------------------
def normalize_categorical(series: pd.Series, column: str) -> pd.Series:
    """Map raw values to canonical ones via NORMALIZATION_MAPS[column]. Implements 01 §2.

    Raises ValueError on any unmapped value, or on null where the column is not nullable."""
    mapping = NORMALIZATION_MAPS[column]

    def _one(v: object) -> str | None:
        if v is None:
            if column in NULLABLE_CATEGORICALS:
                return None
            raise ValueError(f"Null value in non-nullable column {column!r}")
        key = str(v).strip().lower()
        if key not in mapping:
            raise ValueError(f"Unmapped value in column {column!r}: {v!r}")
        return mapping[key]

    return series.map(_one)


def parse_amount(raw: str, currency: str) -> Decimal:
    """Parse a messy amount string into Decimal (2dp). Implements 01 §2a.

    Any currency symbol/code present must agree with `currency`, else ValueError."""
    if raw is None:
        raise ValueError("Null amount")
    for marker in _MARKER_RE.findall(raw):
        if CURRENCY_MARKERS[marker] != currency:
            raise ValueError(f"Amount {raw!r} marker {marker!r} disagrees with currency {currency!r}")
    cleaned = _AMOUNT_STRIP_RE.sub("", raw)
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"Unparseable amount: {raw!r}") from exc


def parse_date(raw: str) -> tuple[date, bool]:
    """Parse one date string; returns (date, ambiguous). Implements 01 §2b.

    `ambiguous` is True only for DD-MM-YYYY values where both parts are <= 12."""
    if raw is None:
        raise ValueError("Null date")
    matches = [(name, fmt) for name, pat, fmt in DATE_FORMATS if pat.match(raw)]
    if len(matches) != 1:
        raise ValueError(f"Date {raw!r} matched {len(matches)} formats (need exactly 1)")
    name, fmt = matches[0]
    parsed = datetime.strptime(raw, fmt).date()
    ambiguous = False
    if name == "dmy_dash":
        a, b, _ = (int(x) for x in raw.split("-"))
        ambiguous = a <= 12 and b <= 12
    return parsed, ambiguous


def clean_email(raw: str | None) -> tuple[str | None, bool, bool]:
    """Return (email, repaired, invalid). Implements 01 §2c."""
    if raw is None:
        return None, False, False
    repaired = "_at_" in raw
    email = raw.replace("_at_", "@")
    if not EMAIL_RE.match(email):
        return None, repaired, True
    return email, repaired, False


def _to_int(series: pd.Series, column: str, nullable: bool = False) -> pd.Series:
    def _one(v: object) -> int | None:
        if v is None:
            if nullable:
                return None
            raise ValueError(f"Null value in non-nullable column {column!r}")
        try:
            return int(str(v))
        except ValueError as exc:
            raise ValueError(f"Non-integer in column {column!r}: {v!r}") from exc
    return series.map(_one).astype("Int64")


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Apply every 01 §2 normalization. Returns a new DataFrame with typed/canonical columns."""
    out = df.copy()
    for col in NORMALIZATION_MAPS:
        out[col] = normalize_categorical(out[col], col)
    out["churned"] = out["churned"].map({"true": True, "false": False}).astype(bool)
    out["industry"] = out["industry"].map(lambda v: None if v is None else str(v).title())

    # 2a amounts
    out["amount_local"] = [parse_amount(a, c) for a, c in zip(out["amount"], out["currency"])]
    # Sign: refunded must be negative; other negatives are kept and flagged.
    neg = out["amount_local"].map(lambda d: d < 0)
    refunded = out["status"] == "refunded"
    if (refunded & ~neg).any():
        bad = out.loc[refunded & ~neg, "invoice_id"].tolist()
        raise ValueError(f"Refunded invoices with non-negative amount: {bad[:10]}")
    out["amount_sign_anomaly"] = (~refunded & neg).astype(bool)

    # 2b dates
    for col in ("signup_date", "invoice_date"):
        parsed = out[col].map(parse_date)
        out[col] = parsed.map(lambda t: t[0])
        out[f"{col}_ambiguous"] = parsed.map(lambda t: t[1]).astype(bool)

    # 2c email
    emails = out["contact_email"].map(clean_email)
    out["contact_email"] = emails.map(lambda t: t[0])
    out["email_repaired"] = emails.map(lambda t: t[1]).astype(bool)
    out["email_invalid"] = emails.map(lambda t: t[2]).astype(bool)

    # 2d numerics
    out["seats"] = _to_int(out["seats"], "seats")
    out["discount_pct"] = _to_int(out["discount_pct"], "discount_pct")
    out["support_tickets"] = _to_int(out["support_tickets"], "support_tickets")
    out["csat_score"] = _to_int(out["csat_score"], "csat_score", nullable=True)
    return out.drop(columns=["amount"])


def validate(df: pd.DataFrame) -> pd.DataFrame:
    """Raise on any rule violation. Implements 01 §3 (and the range rules of §2d)."""
    errors: list[str] = []
    for col, allowed in CANONICAL_VALUES.items():
        if col == "churned":
            continue  # already boolean
        vals = set(df[col].dropna().unique())
        if not vals <= allowed:
            errors.append(f"{col} has non-canonical values {sorted(vals - allowed)}")
        if col not in NULLABLE_CATEGORICALS and df[col].isna().any():
            errors.append(f"{col} has nulls")
    if not df["invoice_id"].str.fullmatch(r"INV-\d+").all():
        errors.append("invoice_id format")
    if not df["account_id"].str.fullmatch(r"ACC-\d+").all():
        errors.append("account_id format")
    for col in ("invoice_date", "signup_date", "amount_local"):
        if df[col].isna().any():
            errors.append(f"null {col}")
    if (df["seats"] < 1).any():
        errors.append("seats < 1")
    if not df["discount_pct"].between(0, 100).all():
        errors.append("discount_pct outside 0-100")
    if (df["support_tickets"] < 0).any():
        errors.append("support_tickets < 0")
    csat = df["csat_score"].dropna()
    if not csat.between(1, 5).all():
        errors.append("csat_score outside 1-5")
    if errors:
        raise ValueError("Validation failed: " + "; ".join(errors))
    return df
