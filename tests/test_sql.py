import re

import pytest

from tests.testmodels import CharPkModel, Drink, Event, IntFields, Tournament
from tortoise import connections
from tortoise.backends.psycopg.client import PsycopgClient
from tortoise.expressions import F
from tortoise.functions import Coalesce, Concat


@pytest.fixture
def sql_context(db):
    """Fixture providing database connection, dialect and psycopg flag."""
    db_conn = connections.get("models")
    dialect = db_conn.schema_generator.DIALECT
    is_psycopg = isinstance(db_conn, PsycopgClient)
    return db_conn, dialect, is_psycopg


def test_filter(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = CharPkModel.all().filter(id="123").sql()
    if dialect == "mysql":
        expected = "SELECT `id` FROM `charpkmodel` WHERE `id`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=%s'
        else:
            expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=$1'
    else:
        expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=?'

    assert sql == expected


def test_filter_with_limit_offset(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = CharPkModel.all().filter(id="123").limit(10).offset(0).sql()
    if dialect == "mysql":
        expected = "SELECT `id` FROM `charpkmodel` WHERE `id`=%s LIMIT %s OFFSET %s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=%s LIMIT %s OFFSET %s'
        else:
            expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=$1 LIMIT $2 OFFSET $3'
    elif dialect == "mssql":
        expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=? ORDER BY (SELECT 0) OFFSET ? ROWS FETCH NEXT ? ROWS ONLY'
    else:
        expected = 'SELECT "id" FROM "charpkmodel" WHERE "id"=? LIMIT ? OFFSET ?'

    assert sql == expected


def test_group_by(sql_context):
    _db, dialect, _is_psycopg = sql_context
    sql = IntFields.all().group_by("intnum").values("intnum").sql()
    if dialect == "mysql":
        expected = "SELECT `intnum` `intnum` FROM `intfields` GROUP BY `intnum`"
    else:
        expected = 'SELECT "intnum" "intnum" FROM "intfields" GROUP BY "intnum"'
    assert sql == expected


def test_annotate(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = CharPkModel.all().annotate(id_plus_one=Concat(F("id"), "_postfix")).sql()
    if dialect == "mysql":
        expected = "SELECT `id`,CONCAT(`id`,%s) `id_plus_one` FROM `charpkmodel`"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT "id",CONCAT("id"::text,%s::text) "id_plus_one" FROM "charpkmodel"'
        else:
            expected = 'SELECT "id",CONCAT("id"::text,$1::text) "id_plus_one" FROM "charpkmodel"'
    else:
        expected = 'SELECT "id",CONCAT("id",?) "id_plus_one" FROM "charpkmodel"'
    assert sql == expected


def test_annotate_concat_fields(sql_context):
    _db, dialect, _is_psycopg = sql_context
    sql = CharPkModel.all().annotate(id_double=Concat(F("id"), F("id"))).sql()
    if dialect == "mysql":
        expected = "SELECT `id`,CONCAT(`id`,`id`) `id_double` FROM `charpkmodel`"
    elif dialect == "postgres":
        expected = 'SELECT "id",CONCAT("id"::text,"id"::text) "id_double" FROM "charpkmodel"'
    else:
        expected = 'SELECT "id",CONCAT("id","id") "id_double" FROM "charpkmodel"'
    assert sql == expected


def test_annotate_coalesce_field_expression(sql_context):
    _db, dialect, _is_psycopg = sql_context
    sql = IntFields.all().annotate(num=Coalesce("intnum", F("intnum_null"))).values("num").sql()
    if dialect == "mysql":
        expected = "SELECT COALESCE(`intnum`,`intnum_null`) `num` FROM `intfields`"
    elif dialect == "postgres":
        expected = 'SELECT COALESCE("intnum","intnum_null") "num" FROM "intfields"'
    else:
        expected = 'SELECT COALESCE("intnum","intnum_null") "num" FROM "intfields"'
    assert sql == expected


def test_annotate_function_join_expression(sql_context):
    _db, _dialect, _is_psycopg = sql_context
    qset = Event.all().annotate(full_name=Concat("name", F("tournament__name"))).values("full_name")
    sql = qset.sql()
    join_match = (
        r'LEFT OUTER JOIN [`"]tournament[`"] [`"]event__tournament[`"] ON '
        r'[`"]event__tournament[`"]\.[`"]id[`"]=[`"]event[`"]\.[`"]tournament_id[`"]'
    )
    assert re.search(join_match, sql)
    concat_match = (
        r"CONCAT\(`?event`?\.`?name`?(?:::text)?\s*,\s*`?event__tournament`?\.`?name`?"
        r"(?:::text)?\)"
        r'|CONCAT\("event"\."name"(?:::text)?\s*,\s*"event__tournament"\."name"'
        r"(?:::text)?\)"
    )
    assert re.search(concat_match, sql)


def test_values(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.filter(intnum=1).values("intnum").sql()
    if dialect == "mysql":
        expected = "SELECT `intnum` `intnum` FROM `intfields` WHERE `intnum`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT "intnum" "intnum" FROM "intfields" WHERE "intnum"=%s'
        else:
            expected = 'SELECT "intnum" "intnum" FROM "intfields" WHERE "intnum"=$1'
    else:
        expected = 'SELECT "intnum" "intnum" FROM "intfields" WHERE "intnum"=?'
    assert sql == expected


def test_values_list(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.filter(intnum=1).values_list("intnum").sql()
    if dialect == "mysql":
        expected = "SELECT `intnum` `0` FROM `intfields` WHERE `intnum`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT "intnum" "0" FROM "intfields" WHERE "intnum"=%s'
        else:
            expected = 'SELECT "intnum" "0" FROM "intfields" WHERE "intnum"=$1'
    else:
        expected = 'SELECT "intnum" "0" FROM "intfields" WHERE "intnum"=?'
    assert sql == expected


def test_exists(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.filter(intnum=1).exists().sql()
    if dialect == "mysql":
        expected = "SELECT 1 FROM `intfields` WHERE `intnum`=%s LIMIT %s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT 1 FROM "intfields" WHERE "intnum"=%s LIMIT %s'
        else:
            expected = 'SELECT 1 FROM "intfields" WHERE "intnum"=$1 LIMIT $2'
    elif dialect == "mssql":
        expected = 'SELECT 1 FROM "intfields" WHERE "intnum"=? ORDER BY (SELECT 0) OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY'
    else:
        expected = 'SELECT 1 FROM "intfields" WHERE "intnum"=? LIMIT ?'
    assert sql == expected


def test_count(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.all().filter(intnum=1).count().sql()
    if dialect == "mysql":
        expected = "SELECT COUNT(*) FROM `intfields` WHERE `intnum`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'SELECT COUNT(*) FROM "intfields" WHERE "intnum"=%s'
        else:
            expected = 'SELECT COUNT(*) FROM "intfields" WHERE "intnum"=$1'
    else:
        expected = 'SELECT COUNT(*) FROM "intfields" WHERE "intnum"=?'
    assert sql == expected


def test_update(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.filter(intnum=2).update(intnum=1).sql()
    if dialect == "mysql":
        expected = "UPDATE `intfields` SET `intnum`=%s WHERE `intnum`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'UPDATE "intfields" SET "intnum"=%s WHERE "intnum"=%s'
        else:
            expected = 'UPDATE "intfields" SET "intnum"=$1 WHERE "intnum"=$2'
    else:
        expected = 'UPDATE "intfields" SET "intnum"=? WHERE "intnum"=?'
    assert sql == expected


def test_delete(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.filter(intnum=2).delete().sql()
    if dialect == "mysql":
        expected = "DELETE FROM `intfields` WHERE `intnum`=%s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'DELETE FROM "intfields" WHERE "intnum"=%s'
        else:
            expected = 'DELETE FROM "intfields" WHERE "intnum"=$1'
    else:
        expected = 'DELETE FROM "intfields" WHERE "intnum"=?'
    assert sql == expected


@pytest.mark.asyncio
async def test_bulk_update(sql_context):
    _db, dialect, is_psycopg = sql_context
    obj1 = await IntFields.create(intnum=1)
    obj2 = await IntFields.create(intnum=2)
    obj1.intnum = obj1.intnum + 1
    obj2.intnum = obj2.intnum + 1
    sql = IntFields.bulk_update([obj1, obj2], fields=["intnum"]).sql()

    if dialect == "mysql":
        expected = "UPDATE `intfields` SET `intnum`=CASE WHEN `id`=%s THEN %s WHEN `id`=%s THEN %s END WHERE `id` IN (%s,%s)"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=%s THEN CAST(%s AS INT) WHEN "id"=%s THEN CAST(%s AS INT) END WHERE "id" IN (%s,%s)'
        else:
            expected = 'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=$1 THEN CAST($2 AS INT) WHEN "id"=$3 THEN CAST($4 AS INT) END WHERE "id" IN ($5,$6)'
    else:
        expected = 'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=? THEN ? WHEN "id"=? THEN ? END WHERE "id" IN (?,?)'
    assert sql == expected


@pytest.mark.parametrize(
    "batch_size,expected_template",
    [
        pytest.param(
            None,
            [
                'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=11 THEN {} WHEN "id"=22 THEN {} END WHERE "intnum">=100 AND "id" IN (11,22)'
            ],
            id="batch_size=None",
        ),
        pytest.param(
            1,
            [
                'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=11 THEN {} END WHERE "intnum">=100 AND "id" IN (11)',
                'UPDATE "intfields" SET "intnum"=CASE WHEN "id"=22 THEN {} END WHERE "intnum">=100 AND "id" IN (22)',
            ],
            id="batch_size=1",
        ),
    ],
)
def test_bulk_update_params_inline(sql_context, batch_size, expected_template):
    _, dialect, _ = sql_context
    objects = [IntFields(id=11, intnum=101), IntFields(id=22, intnum=202)]
    query = IntFields.filter(intnum__gte=100).bulk_update(
        objects, fields=["intnum"], batch_size=batch_size
    )

    sql = query.sql(params_inline=True)
    format_value = "CAST({} AS INT)".format if dialect == "postgres" else str
    tpl = ";".join(expected_template)
    if dialect == "mysql":
        tpl = tpl.replace('"', "`")
    expected = tpl.format(format_value(101), format_value(202))
    assert sql == expected


@pytest.mark.asyncio
async def test_bulk_update_multiple_fields(sql_context):
    _db, dialect, is_psycopg = sql_context
    obj1 = await IntFields.create(intnum=1, intnum_null=10)
    obj2 = await IntFields.create(intnum=2, intnum_null=20)
    obj1.intnum, obj1.intnum_null = 3, 30
    obj2.intnum, obj2.intnum_null = 4, 40
    [(sql, params)] = IntFields.bulk_update(
        [obj1, obj2], fields=["intnum", "intnum_null"]
    )._make_queries()

    if dialect == "mysql":
        expected = (
            "UPDATE `intfields` "
            "SET `intnum`=CASE WHEN `id`=%s THEN %s WHEN `id`=%s THEN %s END,"
            "`intnum_null`=CASE WHEN `id`=%s THEN %s WHEN `id`=%s THEN %s END "
            "WHERE `id` IN (%s,%s)"
        )
    elif dialect == "postgres":
        if is_psycopg:
            expected = (
                'UPDATE "intfields" '
                'SET "intnum"=CASE WHEN "id"=%s THEN CAST(%s AS INT) '
                'WHEN "id"=%s THEN CAST(%s AS INT) END,'
                '"intnum_null"=CASE WHEN "id"=%s THEN CAST(%s AS INT) '
                'WHEN "id"=%s THEN CAST(%s AS INT) END '
                'WHERE "id" IN (%s,%s)'
            )
        else:
            expected = (
                'UPDATE "intfields" '
                'SET "intnum"=CASE WHEN "id"=$1 THEN CAST($2 AS INT) '
                'WHEN "id"=$3 THEN CAST($4 AS INT) END,'
                '"intnum_null"=CASE WHEN "id"=$5 THEN CAST($6 AS INT) '
                'WHEN "id"=$7 THEN CAST($8 AS INT) END '
                'WHERE "id" IN ($9,$10)'
            )
    else:
        expected = (
            'UPDATE "intfields" '
            'SET "intnum"=CASE WHEN "id"=? THEN ? WHEN "id"=? THEN ? END,'
            '"intnum_null"=CASE WHEN "id"=? THEN ? WHEN "id"=? THEN ? END '
            'WHERE "id" IN (?,?)'
        )
    assert sql == expected
    assert params == [obj1.pk, 3, obj2.pk, 4, obj1.pk, 30, obj2.pk, 40, obj1.pk, obj2.pk]


@pytest.mark.asyncio
async def test_bulk_update_multiple_fields_batch_size(sql_context):
    _db, dialect, is_psycopg = sql_context
    obj1 = await IntFields.create(intnum=1, intnum_null=10)
    obj2 = await IntFields.create(intnum=2, intnum_null=20)
    obj1.intnum, obj1.intnum_null = 3, 30
    obj2.intnum, obj2.intnum_null = 4, 40
    queries = IntFields.bulk_update(
        [obj1, obj2], fields=["intnum", "intnum_null"], batch_size=1
    )._make_queries()

    if dialect == "mysql":
        expected = (
            "UPDATE `intfields` "
            "SET `intnum`=CASE WHEN `id`=%s THEN %s END,"
            "`intnum_null`=CASE WHEN `id`=%s THEN %s END "
            "WHERE `id` IN (%s)"
        )
    elif dialect == "postgres":
        if is_psycopg:
            expected = (
                'UPDATE "intfields" '
                'SET "intnum"=CASE WHEN "id"=%s THEN CAST(%s AS INT) END,'
                '"intnum_null"=CASE WHEN "id"=%s THEN CAST(%s AS INT) END '
                'WHERE "id" IN (%s)'
            )
        else:
            expected = (
                'UPDATE "intfields" '
                'SET "intnum"=CASE WHEN "id"=$1 THEN CAST($2 AS INT) END,'
                '"intnum_null"=CASE WHEN "id"=$3 THEN CAST($4 AS INT) END '
                'WHERE "id" IN ($5)'
            )
    else:
        expected = (
            'UPDATE "intfields" '
            'SET "intnum"=CASE WHEN "id"=? THEN ? END,'
            '"intnum_null"=CASE WHEN "id"=? THEN ? END '
            'WHERE "id" IN (?)'
        )
    assert queries == [
        (expected, [obj1.pk, 3, obj1.pk, 30, obj1.pk]),
        (expected, [obj2.pk, 4, obj2.pk, 40, obj2.pk]),
    ]


@pytest.mark.asyncio
async def test_bulk_create_autogenerated_pk(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.bulk_create(
        [IntFields(intnum=1, intnum_null=2), IntFields(intnum=3, intnum_null=4)]
    ).sql()
    if dialect == "mysql":
        expected = "INSERT INTO `intfields` (`intnum`,`intnum_null`) VALUES (%s,%s)"
    elif dialect == "postgres":
        if is_psycopg:
            expected = (
                'INSERT INTO "intfields" ("intnum","intnum_null") VALUES (%s,%s) RETURNING "id"'
            )
        else:
            expected = (
                'INSERT INTO "intfields" ("intnum","intnum_null") VALUES ($1,$2) RETURNING "id"'
            )
    else:
        expected = 'INSERT INTO "intfields" ("intnum","intnum_null") VALUES (?,?)'
    assert sql == expected


@pytest.mark.asyncio
async def test_bulk_create_specified_pk(sql_context):
    _db, dialect, is_psycopg = sql_context
    sql = IntFields.bulk_create([IntFields(id=1, intnum=1), IntFields(id=2, intnum=2)]).sql()
    if dialect == "mysql":
        expected = "INSERT INTO `intfields` (`id`,`intnum`,`intnum_null`) VALUES (%s,%s,%s)"
    elif dialect == "postgres":
        if is_psycopg:
            expected = 'INSERT INTO "intfields" ("id","intnum","intnum_null") VALUES (%s,%s,%s)'
        else:
            expected = 'INSERT INTO "intfields" ("id","intnum","intnum_null") VALUES ($1,$2,$3)'
    else:
        expected = 'INSERT INTO "intfields" ("id","intnum","intnum_null") VALUES (?,?,?)'
    assert sql == expected


def test_m2m_filter_two_relations_same_target_produces_aliased_joins(sql_context):
    """Filtering on two M2M relations to the same target table should produce distinct aliased JOINs."""
    _db, dialect, _is_psycopg = sql_context
    sql = Drink.filter(flavors__name="vanilla", toppings__name="mint").sql()

    if dialect == "mysql":
        # MySQL uses backtick quoting
        assert "`drink_flavor`" in sql
        assert "`drink_topping`" in sql
        assert "`drink__flavors`" in sql
        assert "`drink__toppings`" in sql
    else:
        # Postgres and SQLite use double-quote quoting
        assert '"drink_flavor"' in sql
        assert '"drink_topping"' in sql
        assert '"drink__flavors"' in sql
        assert '"drink__toppings"' in sql


def test_update_with_like_filter(sql_context):
    """LIKE wildcards (%) in update queries must not conflict with %s parameter placeholders.

    The LIKE pattern is passed as a parameterized value, so it never appears
    inline in the SQL template and cannot conflict with driver-level %s
    substitution (see https://github.com/tortoise/tortoise-orm/issues/1225).
    """
    db, dialect, is_psycopg = sql_context
    sql = Tournament.filter(name__contains="test").update(desc="updated").sql()
    if dialect == "mysql":
        expected = "UPDATE `tournament` SET `desc`=%s WHERE CAST(`name` AS CHAR) LIKE %s"
    elif dialect == "postgres":
        if is_psycopg:
            expected = (
                'UPDATE "tournament" SET "desc"=%s'
                " WHERE CAST(\"name\" AS VARCHAR) LIKE %s ESCAPE '\\'"
            )
        else:
            expected = (
                'UPDATE "tournament" SET "desc"=$1'
                " WHERE CAST(\"name\" AS VARCHAR) LIKE $2 ESCAPE '\\'"
            )
    else:
        expected = (
            'UPDATE "tournament" SET "desc"=? WHERE CAST("name" AS VARCHAR) LIKE ? ESCAPE \'\\\''
        )
    assert sql == expected
