CREATE OR REPLACE VIEW ledger_gold.fct_gl_line AS
SELECT
    l.line_id,
    l.je_id,
    l.line_no,
    l.posting_date,
    l.period,
    l.account_id,
    a.account_name,
    a.account_type,
    a.normal_balance,
    a.role,
    l.debit_cents,
    l.credit_cents,
    CASE
        WHEN a.normal_balance = 'DEBIT' THEN l.debit_cents - l.credit_cents
        ELSE l.credit_cents - l.debit_cents
    END AS signed_cents
FROM ledger_silver.journal_lines AS l
JOIN ledger_gold.dim_account AS a ON a.account_id = l.account_id
