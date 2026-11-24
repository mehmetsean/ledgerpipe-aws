CREATE OR REPLACE VIEW ledger_gold.rpt_ar_aging AS
WITH month_ends AS (
    SELECT DISTINCT
        period,
        CAST(CAST(period || '-01' AS DATE) + INTERVAL '1' MONTH - INTERVAL '1' DAY AS DATE) AS month_end
    FROM ledger_silver.journal_lines
),
balances AS (
    SELECT
        m.period,
        m.month_end,
        i.invoice_id,
        i.customer_id,
        i.due_date,
        i.amount_cents - COALESCE(SUM(p.amount_cents), 0) AS balance_cents
    FROM month_ends AS m
    JOIN ledger_silver.ar_invoices AS i ON i.invoice_date <= m.month_end
    LEFT JOIN ledger_silver.ar_receipts AS p
        ON p.invoice_id = i.invoice_id AND p.receipt_date <= m.month_end
    GROUP BY m.period, m.month_end, i.invoice_id, i.customer_id, i.due_date, i.amount_cents
),
aged AS (
    SELECT *, date_diff('day', due_date, month_end) AS days_past_due
    FROM balances
    WHERE balance_cents <> 0
)
SELECT
    period,
    month_end,
    invoice_id,
    customer_id,
    due_date,
    balance_cents,
    days_past_due,
    CASE
        WHEN days_past_due <= 0 THEN 'CURRENT'
        WHEN days_past_due <= 30 THEN 'DAYS_1_30'
        WHEN days_past_due <= 60 THEN 'DAYS_31_60'
        WHEN days_past_due <= 90 THEN 'DAYS_61_90'
        ELSE 'OVER_90'
    END AS aging_bucket
FROM aged
