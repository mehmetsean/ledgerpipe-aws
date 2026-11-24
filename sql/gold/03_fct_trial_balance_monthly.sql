CREATE OR REPLACE VIEW ledger_gold.fct_trial_balance_monthly AS
WITH periods AS (
    SELECT DISTINCT period FROM ledger_gold.fct_gl_line
),
grid AS (
    SELECT a.account_id, a.account_name, a.account_type, a.normal_balance, a.role, p.period
    FROM ledger_gold.dim_account AS a
    CROSS JOIN periods AS p
),
monthly AS (
    SELECT
        account_id,
        period,
        SUM(debit_cents) AS debit_cents,
        SUM(credit_cents) AS credit_cents,
        SUM(signed_cents) AS movement_cents
    FROM ledger_gold.fct_gl_line
    GROUP BY account_id, period
),
filled AS (
    SELECT
        g.account_id,
        g.account_name,
        g.account_type,
        g.normal_balance,
        g.role,
        g.period,
        COALESCE(m.debit_cents, 0) AS debit_cents,
        COALESCE(m.credit_cents, 0) AS credit_cents,
        COALESCE(m.movement_cents, 0) AS movement_cents
    FROM grid AS g
    LEFT JOIN monthly AS m ON m.account_id = g.account_id AND m.period = g.period
)
SELECT
    account_id,
    account_name,
    account_type,
    normal_balance,
    role,
    period,
    debit_cents,
    credit_cents,
    movement_cents,
    SUM(movement_cents) OVER (
        PARTITION BY account_id
        ORDER BY period
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS balance_cents
FROM filled
