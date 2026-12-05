"""The SQLite-to-Postgres translation in storage.postgres (no database needed)."""

from agentrace.models import Event, EventStatus, EventType, utcnow
from agentrace.storage.postgres import PostgresDatabase, _strip_nul, translate


def test_placeholders():
    assert translate("SELECT * FROM runs WHERE run_id = ? AND project_id = ?") == \
        "SELECT * FROM runs WHERE run_id = %s AND project_id = %s"
    assert translate("INSERT INTO t (a, b) VALUES (:a, :b_2)") == "INSERT INTO t (a, b) VALUES (%(a)s, %(b_2)s)"
    assert translate("UPDATE t SET x = :x WHERE k = :__key") == "UPDATE t SET x = %(x)s WHERE k = %(__key)s"
    assert translate("SELECT 'a%b' FROM t WHERE x = ?") == "SELECT 'a%%b' FROM t WHERE x = %s"
    assert translate("SELECT x::text FROM t") == "SELECT x::text FROM t"  # casts are left alone


def test_nul_characters_are_replaced_before_json_encoding():
    assert _strip_nul({"a\x00": ["x\x00y", 1, None]}) == {"a�": ["x�y", 1, None]}
    event = Event(event_id="evt_1", run_id="run_1", agent_id="a", sequence_number=0, event_type=EventType.TOOL_CALL,
                  name="read\x00", inputs={"text": "bin\x00ary"}, outputs="\x00", status=EventStatus.SUCCEEDED,
                  started_at=utcnow())
    row = PostgresDatabase._to_row(object.__new__(PostgresDatabase), event)
    assert "\\u0000" not in row["inputs"] and "\\u0000" not in row["outputs"] and "\x00" not in row["name"]
