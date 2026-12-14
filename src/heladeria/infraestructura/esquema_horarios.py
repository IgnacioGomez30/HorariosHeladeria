"""Migración del circuito manual persistente."""

from sqlite3 import Connection


def crear_horarios(con: Connection) -> None:
    con.execute("""
        CREATE TABLE schedule_revision (
            id TEXT PRIMARY KEY NOT NULL,
            parent_id TEXT REFERENCES schedule_revision(id),
            config_id TEXT NOT NULL REFERENCES config_revision(id),
            change_id TEXT NOT NULL UNIQUE, request_json TEXT NOT NULL,
            created_at TEXT NOT NULL, snapshot_json TEXT NOT NULL, digest TEXT NOT NULL
        )
    """)
    con.execute("DROP TRIGGER proteger_conjunto")
    con.execute("ALTER TABLE app_state RENAME TO app_state_v2")
    con.execute("""
        CREATE TABLE app_state (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            dataset_id TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('REAL','DEMO')),
            created_at TEXT NOT NULL,
            config_head_id TEXT REFERENCES config_revision(id),
            schedule_head_id TEXT REFERENCES schedule_revision(id),
            input_epoch INTEGER NOT NULL DEFAULT 0 CHECK (input_epoch >= 0)
        )
    """)
    con.execute("INSERT INTO app_state SELECT * FROM app_state_v2")
    con.execute("DROP TABLE app_state_v2")
    con.execute("""
        CREATE TRIGGER proteger_conjunto BEFORE UPDATE OF dataset_id, mode ON app_state
        BEGIN
            SELECT RAISE(ABORT, 'La identidad y el modo del conjunto son inmutables');
        END
    """)
    con.execute("""
        CREATE TABLE draft (
            id TEXT PRIMARY KEY NOT NULL,
            base_id TEXT REFERENCES schedule_revision(id),
            config_id TEXT REFERENCES config_revision(id),
            input_epoch INTEGER NOT NULL CHECK (input_epoch >= 0),
            generation INTEGER NOT NULL DEFAULT 0 CHECK (generation >= 0),
            cursor INTEGER NOT NULL DEFAULT 0 CHECK (cursor >= 0),
            updated_at TEXT NOT NULL,
            closed_by TEXT REFERENCES schedule_revision(id)
        )
    """)
    con.execute("""
        CREATE TABLE draft_change (
            draft_id TEXT NOT NULL REFERENCES draft(id),
            seq INTEGER NOT NULL CHECK (seq > 0), step INTEGER NOT NULL CHECK (step > 0),
            person_id TEXT NOT NULL REFERENCES person(person_id),
            op_date TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('CELL','LOCK','UNLOCK')),
            value_json TEXT NOT NULL,
            PRIMARY KEY (draft_id, seq)
        )
    """)
    con.execute("""
        CREATE TABLE revision_cell (
            revision_id TEXT NOT NULL REFERENCES schedule_revision(id),
            person_id TEXT NOT NULL, op_date TEXT NOT NULL,
            assignment_id TEXT NOT NULL,
            origin_revision_id TEXT NOT NULL REFERENCES schedule_revision(id),
            PRIMARY KEY (revision_id, person_id, op_date),
            FOREIGN KEY (assignment_id, person_id, op_date)
                REFERENCES day_assignment(id, person_id, op_date)
        )
    """)
    con.execute("CREATE INDEX revision_date ON revision_cell(revision_id, op_date)")
    con.execute("""
        CREATE TABLE revision_lock (
            revision_id TEXT NOT NULL REFERENCES schedule_revision(id),
            person_id TEXT NOT NULL, op_date TEXT NOT NULL,
            scope TEXT NOT NULL, value_json TEXT NOT NULL,
            PRIMARY KEY (revision_id, person_id, op_date, scope),
            FOREIGN KEY (revision_id, person_id, op_date)
                REFERENCES revision_cell(revision_id, person_id, op_date)
        )
    """)
    con.execute("""
        CREATE TABLE schedule_event (
            change_id TEXT PRIMARY KEY REFERENCES schedule_revision(change_id),
            revision_id TEXT NOT NULL REFERENCES schedule_revision(id),
            occurred_at TEXT NOT NULL
        )
    """)
