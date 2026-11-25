CREATE OR REPLACE VIEW ledger_gold.rpt_balance_sheet_monthly AS
SELECT
    period,
    account_type,
    SUM(balance_cents) AS balance_cents
FROM ledger_gold.fct_trial_balance_monthly
WHERE account_type IN ('ASSET', 'LIABILITY', 'EQUITY')
GROUP BY period, account_type
UNION ALL
SELECT
    period,
    'CURRENT_EARNINGS' AS account_type,
    SUM(SUM(net_income_cents)) OVER (
        ORDER BY period
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS balance_cents
FROM ledger_gold.rpt_income_statement_monthly
GROUP BY period
