-- Some categories are paid ahead for the next month (rent paid at the end of the month).
-- A transaction in such a category counts toward the month of (date + period_shift_days),
-- reported on the 1st of that month. A 15-day shift puts a late-month payment in the next
-- month and keeps an early-month posting (e.g. a 10/31 Zelle posted 11/02) in its own month.
ALTER TABLE categories ADD COLUMN period_shift_days INTEGER NOT NULL DEFAULT 0;
UPDATE categories SET period_shift_days = 15 WHERE name = 'Rent/Housing';

DROP VIEW daily_spend;
DROP VIEW v_spend;

CREATE VIEW v_spend AS
SELECT t.txn_id, t.source, t.source_ref, t.institution, t.account_hint,
       CASE WHEN c.period_shift_days > 0
            THEN date(t.posted_date, '+' || c.period_shift_days || ' days', 'start of month')
            ELSE t.posted_date END AS posted_date,          -- the date spend is reported on
       t.posted_date AS paid_date,                          -- when the money actually moved
       t.occurred_at, t.merchant_raw, t.merchant_normalized, t.amount_cents, t.direction,
       t.csv_category, t.category, t.category_source, t.status, t.needs_review,
       t.matched_txn_id, t.created_at, t.updated_at,
       CASE t.direction WHEN 'debit' THEN t.amount_cents ELSE -t.amount_cents END AS spend_cents
FROM transactions t
JOIN categories c ON c.name = t.category
WHERE c.is_spend = 1
  AND t.matched_txn_id IS NULL
  AND t.status IN ('provisional', 'posted');

CREATE VIEW daily_spend AS
SELECT posted_date AS day, SUM(spend_cents) AS spend_cents, COUNT(*) AS txn_count
FROM v_spend GROUP BY posted_date;
