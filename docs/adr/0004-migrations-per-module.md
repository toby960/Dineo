# ADR-0004: One Alembic environment, one branch label per module
Status: accepted (2026-12-04)
Decision: `modules/<m>/migrations/versions` with `branch_labels=("<m>",)`; upgrade with
`heads`. Parallel module work never conflicts on a single linear head. Tests migrate only
enabled branches and assert zero drift between models and migrations.
