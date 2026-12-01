-- Josh's usage: Venmo/Zelle are split costs with friends (spend, reimbursements reduce it);
-- loan payments are their own budgetable expense category.
INSERT INTO categories (name, is_spend) VALUES ('Shared Expenses', 1);
UPDATE categories SET is_spend = 1 WHERE name = 'Loan Payments';
