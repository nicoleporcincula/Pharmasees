
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "pharmaSees.db"
BUSY_TIMEOUT = 15000


def get_connection():
    conn = sqlite3.connect(
        DB_PATH,
        timeout=BUSY_TIMEOUT / 1000,
        check_same_thread=True
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT};")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def add_missing_columns(conn, table, columns):
    existing = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }

    for name, definition in columns:
        if name not in existing:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
            )

def migrate_transactions_table(conn):
    table_sql = conn.execute(
        """
        SELECT sql
        FROM sqlite_master
        WHERE type = 'table' AND name = 'transactions'
        """
    ).fetchone()

    if not table_sql:
        return

    sql = table_sql["sql"] or ""

    # Skip migration if the table already supports
    # Unauthorized Removal and platform_id.
    if (
        "Unauthorized Removal" in sql
        and "platform_id" in sql
    ):
        return

    conn.execute("""
        CREATE TABLE transactions_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trx_number TEXT UNIQUE NOT NULL,
            med_code TEXT NOT NULL,
            medicine_name TEXT NOT NULL,
            brand TEXT NOT NULL,
            counter_id INTEGER,
            platform_id INTEGER,
            quantity INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            result TEXT NOT NULL CHECK(
                result IN (
                    'Verified',
                    'Not Verified',
                    'Unauthorized Removal'
                )
            ),
            FOREIGN KEY (counter_id) REFERENCES counters(id)
        );
    """)

    conn.execute("""
        INSERT INTO transactions_new (
            id,
            trx_number,
            med_code,
            medicine_name,
            brand,
            counter_id,
            quantity,
            created_at,
            result
        )
        SELECT
            id,
            trx_number,
            med_code,
            medicine_name,
            brand,
            counter_id,
            quantity,
            created_at,
            result
        FROM transactions;
    """)

    conn.execute("DROP TABLE transactions;")

    conn.execute("""
        ALTER TABLE transactions_new
        RENAME TO transactions;
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_counter
        ON transactions (counter_id, id);
    """)

def init_db():
    conn = get_connection()

    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS medicines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                brand TEXT NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'Available',
                compartment INTEGER UNIQUE NOT NULL,
                image_file TEXT
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS counters (
                id INTEGER PRIMARY KEY,
                counter_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Idle'
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trx_number TEXT UNIQUE NOT NULL,
                med_code TEXT NOT NULL,
                medicine_name TEXT NOT NULL,
                brand TEXT NOT NULL,
                counter_id INTEGER,
                platform_id INTEGER,
                quantity INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                result TEXT NOT NULL CHECK(
                    result IN (
                        'Verified',
                        'Not Verified',
                        'Unauthorized Removal'
                    )
                ),
                FOREIGN KEY (counter_id) REFERENCES counters(id)
            );
        """)


        cursor.execute("""
            CREATE TABLE IF NOT EXISTS retrievals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_code TEXT NOT NULL,
                compartment INTEGER NOT NULL,
                counter_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'Waiting for Verification',
                requested_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (med_code) REFERENCES medicines(med_code),
                FOREIGN KEY (counter_id) REFERENCES counters(id)
            );
        """)


        cursor.execute("""
            CREATE TABLE IF NOT EXISTS restock_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_code TEXT NOT NULL,
                medicine_name TEXT NOT NULL,
                quantity_added INTEGER NOT NULL,
                previous_stock INTEGER NOT NULL,
                new_stock INTEGER NOT NULL,
                restocked_at TEXT NOT NULL,
                FOREIGN KEY (med_code) REFERENCES medicines(med_code)
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stockin_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_code TEXT NOT NULL,
                counter_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                quantity_added INTEGER DEFAULT 0,
                weight_before REAL,
                weight_after REAL,
                verification_message TEXT,
                requested_at TEXT DEFAULT (datetime('now', 'localtime')),
                completed_at TEXT,
                FOREIGN KEY (med_code) REFERENCES medicines(med_code),
                FOREIGN KEY (counter_id) REFERENCES counters(id)
            );
        """)

        add_missing_columns(conn, "medicines", [
            ("barcode", "TEXT")
        ])

        add_missing_columns(conn, "retrievals", [
            ("queue_state", "TEXT NOT NULL DEFAULT 'Queued'"),
            ("pos_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("sensor_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("weight_before", "REAL"),
            ("weight_after", "REAL"),
            ("verification_message", "TEXT"),
            ("started_at", "TEXT"),
            ("completed_at", "TEXT"),
            ("updated_at", "TEXT")
        ])

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS platform_readings (
                platform_id INTEGER PRIMARY KEY,
                weight REAL NOT NULL DEFAULT 0,
                detected_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now', 'localtime'))
            );
        """)

        cursor.executemany("""
            INSERT OR IGNORE INTO platform_readings (
                platform_id, weight, detected_count
            )
            VALUES (?, 0, 0);
        """, [(1,), (2,), (3,)])

        cursor.execute("""
            UPDATE medicines
            SET barcode = med_code
            WHERE barcode IS NULL OR barcode = '';
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_retrievals_compartment_queue
            ON retrievals (compartment, queue_state, id);
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_retrievals_counter
            ON retrievals (counter_id, id);
        """)


        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_retrievals_med_status
            ON retrievals (med_code, status);
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_stockin_counter_status
            ON stockin_requests (counter_id, status);
        """)

        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_one_pending_stockin_per_counter
            ON stockin_requests (counter_id)
            WHERE status = 'Pending';
        """)

        migrate_transactions_table(conn)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def seed_initial_data():
    conn = get_connection()

    try:
        cursor = conn.cursor()

        counters = [
            (1, "Counter 1", "Idle"),
            (2, "Counter 2", "Idle"),
            (3, "Counter 3", "Idle"),
        ]

        cursor.executemany("""
            INSERT OR IGNORE INTO counters (id, counter_name, status)
            VALUES (?, ?, ?);
        """, counters)

        med_count = cursor.execute(
            "SELECT COUNT(*) FROM medicines"
        ).fetchone()[0]

        if med_count == 0:
            medicines = [
                (
                    "MED-001",
                    "Paracetamol 500 mg",
                    "Paracetamol",
                    24,
                    "Available",
                    1,
                    "paracetamol.jpg"
                ),
                (
                    "MED-002",
                    "Enervon 10 mg",
                    "Enervon",
                    8,
                    "Low Stock",
                    2,
                    "enervon.jpg"
                ),
                (
                    "MED-003",
                    "Biogesic 500 mg",
                    "Biogesic",
                    31,
                    "Available",
                    3,
                    "biogesic.jpg"
                )
            ]

            cursor.executemany("""
                INSERT OR IGNORE INTO medicines (
                    med_code,
                    name,
                    brand,
                    stock,
                    status,
                    compartment,
                    image_file
                )
                VALUES (?, ?, ?, ?, ?, ?, ?);
            """, medicines)

        cursor.execute("""
            UPDATE medicines
            SET barcode = med_code
            WHERE barcode IS NULL OR barcode = '';
        """)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    seed_initial_data()
    print(f"Database initialized successfully at: {DB_PATH}")
