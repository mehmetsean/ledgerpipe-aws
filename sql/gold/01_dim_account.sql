CREATE OR REPLACE VIEW ledger_gold.dim_account AS
SELECT
    account_id,
    account_name,
    account_type,
    normal_balance,
    role
FROM ledger_silver.chart_of_accounts
