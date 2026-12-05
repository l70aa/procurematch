"""Embed synthetic PostgreSQL result rows as the default Power BI demo source."""
import os
import re
from datetime import date, datetime
from pathlib import Path

import psycopg


DEFINITION = Path(__file__).resolve().parent / "Invoice Match Desk.SemanticModel" / "definition"
SOURCE = re.compile(r'(\t+ +Source = )(?:if pDataMode = "Snapshot" then .*? else )?(PostgreSQL\.Database\(pServer, pDatabase, \[Query = "(.*?)"\]\))')
PARAMETER = 'expression pDataMode = "Snapshot" meta [IsParameterQuery = true, IsParameterQueryRequired = true, Type = "Text"]'
TYPES = {"string": "type text", "int64": "Int64.Type", "double": "type number", "decimal": "type number",
         "boolean": "type logical", "dateTime": "type datetime"}


def literal(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, datetime):
        return "#datetime(" + ", ".join(map(str, value.timetuple()[:6])) + ")"
    if isinstance(value, date):
        return f"#datetime({value.year}, {value.month}, {value.day}, 0, 0, 0)"
    if isinstance(value, str):
        return '"' + value.replace('"', '""') + '"'
    return str(value)


def update(connection, path):
    model = path.read_text(encoding="utf-8-sig")
    source = SOURCE.search(model)
    if not source:
        raise ValueError(f"No PostgreSQL source found in {path.name}")
    columns = dict((name, TYPES[kind]) for kind, name in re.findall(
        r'dataType: (\w+)\n(?:(?!\n\tcolumn).)*?sourceColumn: (\w+)', model, re.S))
    with connection.cursor() as cursor:
        cursor.execute(source.group(3))
        names = [column.name for column in cursor.description]
        rows = cursor.fetchall()
    names_m = ", ".join(literal(name) for name in names)
    rows_m = ", ".join("{" + ", ".join(map(literal, row)) + "}" for row in sorted(rows, key=repr))
    types_m = ", ".join("{" + literal(name) + ", " + columns[name] + "}" for name in names)
    snapshot = "Table.TransformColumnTypes(#table({" + names_m + "}, {" + rows_m + "}), {" + types_m + "})"
    replacement = source.group(1) + 'if pDataMode = "Snapshot" then ' + snapshot + " else " + source.group(2)
    path.write_text(model[:source.start()] + replacement + model[source.end():], encoding="utf-8")
    print(path.stem, len(rows))


with psycopg.connect(os.environ["DATABASE_URL"], options="-c default_transaction_read_only=on") as connection:
    for table in sorted((DEFINITION / "tables").glob("*.tmdl")):
        update(connection, table)

expressions = DEFINITION / "expressions.tmdl"
model = expressions.read_text(encoding="utf-8-sig")
if "expression pDataMode" not in model:
    expressions.write_text(model.rstrip() + "\n\n" + PARAMETER + "\n", encoding="utf-8")
