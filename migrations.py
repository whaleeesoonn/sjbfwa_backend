"""Lightweight, idempotent PostgreSQL migrations.

The project uses SQLAlchemy ``create_all`` rather than Alembic. ``create_all``
creates new tables but never alters existing ones, so the statements below add
the new columns/indexes required by member archiving and automatic loan
penalties. Every statement is safe to run on every application start.
"""

from sqlalchemy import Engine, text


def run_startup_migrations(engine: Engine) -> None:
    statements = [
        # --- Admin first-time setup (admin name) ---
        "ALTER TABLE admins ADD COLUMN IF NOT EXISTS name VARCHAR(150)",
        "UPDATE admins SET name = 'Admin Officer' WHERE name IS NULL",
        "ALTER TABLE admins ALTER COLUMN name SET NOT NULL",
        # --- Member archiving (Task 7) ---
        "ALTER TABLE addmembers ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE addmembers ADD COLUMN IF NOT EXISTS permanent_delete_at TIMESTAMP WITH TIME ZONE",
        "CREATE INDEX IF NOT EXISTS ix_addmembers_archived_at ON addmembers (archived_at)",
        "CREATE INDEX IF NOT EXISTS ix_addmembers_permanent_delete_at ON addmembers (permanent_delete_at)",
        # --- Automatic loan penalties (Task 2) ---
        "ALTER TABLE penalty_records ADD COLUMN IF NOT EXISTS loan_record_id INTEGER",
        "ALTER TABLE penalty_records ADD COLUMN IF NOT EXISTS penalty_period INTEGER",
        "ALTER TABLE penalty_records ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'Manual'",
        "CREATE INDEX IF NOT EXISTS ix_penalty_records_loan_record_id ON penalty_records (loan_record_id)",
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_penalty_records_loan_record_id'
            ) THEN
                ALTER TABLE penalty_records
                ADD CONSTRAINT fk_penalty_records_loan_record_id
                FOREIGN KEY (loan_record_id)
                REFERENCES loan_records(id)
                ON DELETE SET NULL;
            END IF;
        END $$;
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_penalty_loan_period
        ON penalty_records (loan_record_id, penalty_period)
        WHERE loan_record_id IS NOT NULL AND penalty_period IS NOT NULL
        """,
        # --- Social Funds ledger (Finance Entry improvements) ---
        "ALTER TABLE grant_records ADD COLUMN IF NOT EXISTS type VARCHAR(20) NOT NULL DEFAULT 'Deposit'",
        "CREATE INDEX IF NOT EXISTS ix_grant_records_member_date ON grant_records (member_id, date)",
        # --- Pagination / server-side search indexes ---
        'CREATE INDEX IF NOT EXISTS ix_addmembers_active_memberid ON addmembers (archived_at, "MemberID")',
        "CREATE INDEX IF NOT EXISTS ix_savings_records_member_date ON savings_records (member_id, date)",
        "CREATE INDEX IF NOT EXISTS ix_loan_records_member_date ON loan_records (member_id, date)",
        "CREATE INDEX IF NOT EXISTS ix_dues_records_member_date ON dues_records (member_id, date)",
        "CREATE INDEX IF NOT EXISTS ix_penalty_records_member_date ON penalty_records (member_id, date)",
        # --- Idempotency cleanup index (table is created by SQLAlchemy create_all) ---
        "CREATE INDEX IF NOT EXISTS ix_idempotency_keys_expires_at ON idempotency_keys (expires_at)",
    ]

    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))
