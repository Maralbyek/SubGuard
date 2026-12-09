-- 10 Dec 2026: for a database created from the earlier schema.sql.
-- Safe to run more than once. `subguard-db init` applies it automatically.

-- An evaluation flow is every captured page of one business (sign-up and cancellation).
ALTER TABLE flow DROP CONSTRAINT IF EXISTS flow_flow_type_check;
ALTER TABLE flow ADD CONSTRAINT flow_flow_type_check
    CHECK (flow_type IN ('sign-up', 'cancellation', 'sign-up+cancellation'));

-- Keep the judge's reason with each finding (NFR5 auditability).
ALTER TABLE finding ADD COLUMN IF NOT EXISTS rationale TEXT;
