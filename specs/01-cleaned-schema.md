# 01 — Cleaned Schema & Transformation Spec

Input: `data/cloudnova_invoices.csv` (path from config `DATA_PATH`).
Output: DuckDB file `data/cloudnova.duckdb` (config `DB_PATH`) with table `invoices`,
table `dedup_audit`, and the views defined in spec 02.

Pipeline order: **load → normalize fields → validate → dedup → derive → write**. Each step is a
function that takes and returns a DataFrame, so each can be tested on its own.

## 1. Load

- `pd.read_csv(path, dtype=str, keep_default_na=False)`. **Required:** default NA parsing
  erases region `"NA"` (North America).
- Strip whitespace from every cell. Convert empty strings to null after stripping.
- Expected raw shape: 5,125 rows × 19 columns. Missing or extra columns → raise.

## 2. Field normalization

All matching is on `value.strip().lower()`. **An unmapped value raises `ValueError` naming the
column and value.** Nothing is silently nulled.

| Column | Canonical values | Raw variants (lowercased) |
|---|---|---|
| `plan` | `starter` | starter, start, tier 1 |
| | `pro` | pro, professional, tier 2 |
| | `enterprise` | enterprise, ent, tier 3 |
| `billing_cycle` | `monthly` | monthly |
| | `annual` | annual, annually, yearly |
| `status` | `paid` | paid, complete, completed, success |
| | `pending` | pending, in_review, awaiting |
| | `failed` | failed, declined, error |
| | `refunded` | refunded, refund, charged_back |
| | `void` | void, cancelled, canceled |
| `payment_method` | `credit_card` / `ach` / `wire` / `invoice` / null | credit_card, credit card · ach · wire, wire transfer · invoice · blank |
| `churned` | `true` | true, yes, y, 1 |
| | `false` | false, no, n, 0 |
| `region` | `NA` `EMEA` `APAC` `LATAM` (uppercase) | as-is; must be one of four, non-null |
| `currency` | `USD` `EUR` `GBP` | as-is, uppercase |
| `industry` | title-case string or null | blank → null |

### 2a. Amount → `amount_local` (DECIMAL 12,2)
Raw forms seen: `4900.00`, `$4,900.00`, `$-4,900.00`, `-4900.00`, `31432`, `1,200.00 EUR`,
`€142.88`, `£…`, `… USD/GBP`.
- Remove currency symbols (`$ € £`), currency codes (`USD EUR GBP`), commas and spaces. Parse as
  Decimal. Integers mean whole units (`31432` → 31432.00).
- If a symbol/code is present it must agree with the `currency` column. Otherwise raise (0
  mismatches in current data).
- Sign: `refunded` rows must be negative. If a non-refunded row is negative, keep the sign and set
  `amount_sign_anomaly = true` (2 such rows, both resolved by dedup; see 00-A4).

### 2b. Dates → `signup_date`, `invoice_date` (DATE)
Try these formats in order. Exactly one must match; otherwise raise.

| Pattern | Example | Interpretation |
|---|---|---|
| `YYYY-MM-DD` | 2024-01-05 | ISO |
| `YYYY/MM/DD` | 2024/01/05 | year-month-day |
| `MM/DD/YYYY` | 01/05/2024 | US month-first |
| `Mon D YYYY` | Jan 5 2024 | English month abbreviation |
| `DD-MM-YYYY` | 05-01-2024 | **day-first** (00-A5) |

Set `{col}_ambiguous = true` when the value is `DD-MM-YYYY` and both parts ≤ 12.

### 2c. Email → `contact_email`
- Replace `_at_` with `@`. Set `email_repaired = true` when that happens.
- Validate against `^[^@\s]+@[^@\s]+\.[^@\s]+$`. Invalid → null with `email_invalid = true`.
- Null stays null. Email is never used in metrics.

### 2d. Numerics
- `seats` INT ≥ 1 · `discount_pct` INT in {0,10,15,20,25} (assert 0–100) · `support_tickets` INT ≥ 0
- `csat_score` INT 1–5 or null.

## 3. Validate (raise on failure)
- Every normalized categorical is in its canonical set. `region` is never null.
- `invoice_id` matches `^INV-\d+$`. `account_id` matches `^ACC-\d+$`.
- No null dates or amounts after parsing.

## 4. Dedup (00-A4)
1. Drop exact duplicate rows (all 19 raw columns equal). Expected: 82 dropped.
2. Group the remaining rows by `invoice_id`. When a group has more than one row, keep the row with the highest
   status rank `refunded(5) > paid(4) > void(3) > failed(2) > pending(1)`.
3. Write one `dedup_audit` row per collapsed invoice: `invoice_id, source_rows, statuses_seen,
   status_kept, conflict (bool)`. Expected: 43 invoices, 16 with `conflict = true`.
4. Assert `invoice_id` is unique afterwards. Expected final row count: **5,000**.

## 5. FX → `amount_usd` (00-A1)
`LOCAL_PER_USD = {USD: 1.00, EUR: 1.08, GBP: 1.27}` (config, not hardcoded in logic).
`amount_usd = round(amount_local / LOCAL_PER_USD[currency], 2)`.

## 6. Derived columns
| Column | Rule |
|---|---|
| `list_price_usd` | starter 49 · pro 99 · enterprise 299 |
| `billed_months` | monthly 1 · annual 10 |
| `expected_amount_usd` | `list_price_usd × seats × billed_months × (1 − discount_pct/100)` |
| `amount_mismatch` | `abs(abs(amount_usd) − expected_amount_usd) > max(1.00, 1% of expected)` |
| `mrr_usd` | `list_price_usd × seats × (1 − discount_pct/100)` (row-level; account MRR in spec 02) |
| `is_future_dated` | `invoice_date > AS_OF_DATE` |
| `is_revenue` | `status in ('paid','refunded') and not is_future_dated` |

## 7. Output table `invoices` (one row per invoice_id)

`invoice_id` PK · `account_id` · `account_name` · `contact_email` · `email_repaired` ·
`email_invalid` · `region` · `industry` · `plan` · `billing_cycle` · `seats` · `currency` ·
`amount_local` · `amount_usd` · `discount_pct` · `status` · `payment_method` · `signup_date` ·
`signup_date_ambiguous` · `invoice_date` · `invoice_date_ambiguous` · `churned` · `csat_score` ·
`support_tickets` · `list_price_usd` · `billed_months` · `expected_amount_usd` ·
`amount_mismatch` · `amount_sign_anomaly` · `mrr_usd` · `is_future_dated` · `is_revenue` ·
`dedup_conflict`

## 8. Acceptance checks (become `tests/test_pipeline.py`)
- Raw rows 5,125. After exact dedup 5,043. Final 5,000 unique `invoice_id`.
- `dedup_audit` has 43 rows, 16 with conflict.
- Region values are exactly {NA, EMEA, APAC, LATAM}, with no nulls, and `NA` count > 1,000.
- Every categorical is canonical. No null `invoice_date`, `amount_usd`.
- All `refunded` rows have `amount_usd < 0`.
- `amount_mismatch` rate < 1% (validates A1 FX direction and the parsing).
- Feeding an unmapped status (e.g. `"weird"`) into normalization raises `ValueError`.
