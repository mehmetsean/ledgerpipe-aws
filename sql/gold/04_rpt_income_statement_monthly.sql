CREATE OR REPLACE VIEW ledger_gold.rpt_income_statement_monthly AS
SELECT
    period,
    SUM(CASE WHEN account_type = 'REVENUE' THEN movement_cents ELSE 0 END) AS revenue_cents,
    SUM(CASE WHEN account_type = 'EXPENSE' THEN movement_cents ELSE 0 END) AS expense_cents,
    SUM(CASE WHEN account_type = 'REVENUE' THEN movement_cents ELSE 0 END)
        - SUM(CASE WHEN account_type = 'EXPENSE' THEN movement_cents ELSE 0 END) AS net_income_cents
FROM ledger_gold.fct_trial_balance_monthly
GROUP BY period
