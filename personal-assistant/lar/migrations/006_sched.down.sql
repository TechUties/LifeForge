DROP TABLE IF EXISTS lar.deliveries;
DROP TABLE IF EXISTS lar.tasks;
DROP TABLE IF EXISTS lar.budget_ledger;
DROP TABLE IF EXISTS lar.triggers;
DROP TABLE IF EXISTS lar.model_posteriors;
DROP FUNCTION IF EXISTS lar.act_scope_schedule(text, text, text, text, timestamptz);
DROP FUNCTION IF EXISTS lar.act_scope_schedule(text, text, text);
DROP FUNCTION IF EXISTS lar.triggers_confirm_guard();
