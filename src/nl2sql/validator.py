"""Checks SQL before it is allowed near the database. Parse -> single read-only SELECT -> only approved views and columns ->
only allow-listed functions -> no joins without a condition -> row limit added. Anything else is refused with a plain reason."""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

from src.config import settings as S

MAX_CHARS, MAX_TABLES, MAX_JOINS = 3000, 5, 3
FUNCTIONS = {
    "avg",
    "sum",
    "min",
    "max",
    "count",
    "median",
    "stddev",
    "stddev_pop",
    "variance",
    "quantile_cont",
    "round",
    "abs",
    "floor",
    "ceil",
    "ceiling",
    "coalesce",
    "nullif",
    "lower",
    "upper",
    "trim",
    "length",
    "concat",
    "greatest",
    "least",
    "cast",
    "try_cast",
    "row_number",
    "rank",
    "dense_rank",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "ntile",
    "if",
    "ifnull",
    "list_aggr",
    "string_agg",
    "any_value",
    "mode",
}
BANNED = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Merge,
    exp.Set,
    exp.Use,
    exp.Copy,
    exp.Pragma,
    exp.Attach,
    exp.Detach,
    exp.Into,
    exp.Placeholder,
    exp.Parameter,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Describe,
    exp.Show,
    exp.LoadData,
    exp.Export,
)


class SqlRejected(Exception):
    """The SQL was refused; the message is safe to show to the person and to give back to the model."""


@dataclass
class Checked:
    sql: str  # the SQL that may run (row limit applied)
    views: list[str]  # approved views it reads


def _fname(n: exp.Expression) -> str:
    if isinstance(n, exp.Anonymous):
        return str(n.name).lower()
    try:
        return n.sql_name().lower()
    except Exception:
        return type(n).__name__.lower()


def check(sql: str, schema: dict[str, list[str]], max_rows: int | None = None) -> Checked:
    """schema = {view: [columns]}. Raises SqlRejected."""
    max_rows = max_rows or S.NL2SQL_MAX_ROWS
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        raise SqlRejected("empty query")
    if len(sql) > MAX_CHARS:
        raise SqlRejected(f"query is too long (limit {MAX_CHARS} characters)")
    if "--" in sql or "/*" in sql:
        raise SqlRejected("comments are not allowed in queries")
    try:
        parsed = sqlglot.parse(sql, read="duckdb")
    except ParseError as e:
        raise SqlRejected(f"not valid SQL: {str(e).splitlines()[0][:160]}") from e
    if len(parsed) != 1 or parsed[0] is None:
        raise SqlRejected("exactly one statement is allowed")
    tree = parsed[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Subquery)):
        raise SqlRejected("only a SELECT query is allowed")
    for n in tree.walk():
        if isinstance(n, BANNED):
            raise SqlRejected(f"{type(n).__name__.upper()} is not allowed - read-only SELECT queries only")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = []
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise SqlRejected("table functions and file readers are not allowed")
        if t.args.get("db") or t.args.get("catalog"):
            raise SqlRejected("schema-qualified tables are not allowed; use the approved view names")
        name = t.name.lower()
        if name in ctes:
            continue
        if name not in schema:
            raise SqlRejected(f"'{t.name}' is not an approved view. Approved: {', '.join(sorted(schema))}")
        tables.append(name)
    if not tables:
        raise SqlRejected("the query must read from an approved view")
    if len(tables) > MAX_TABLES:
        raise SqlRejected(f"too many table references (limit {MAX_TABLES})")
    joins = list(tree.find_all(exp.Join))
    if len(joins) > MAX_JOINS:
        raise SqlRejected(f"too many joins (limit {MAX_JOINS})")
    for j in joins:
        if str(j.args.get("kind") or "").upper() == "CROSS" or not (j.args.get("on") or j.args.get("using") or j.args.get("method") in ("NATURAL",)):
            raise SqlRejected("every join needs an ON condition (no cross joins)")
    for f in tree.find_all(exp.Func):
        name = _fname(f)
        if isinstance(f, (exp.Binary, exp.Unary, exp.Connector, exp.Paren, exp.Case, exp.Window, exp.Between, exp.In)):
            continue
        if name not in FUNCTIONS:
            raise SqlRejected(f"function '{name}' is not allowed")
    try:  # binds every column to an approved view (and expands SELECT *)
        qualified = qualify(
            tree.copy(), schema={v: {c: "text" for c in cols} for v, cols in schema.items()}, dialect="duckdb", validate_qualify_columns=True, identify=False
        )
    except OptimizeError as e:
        raise SqlRejected(f"unknown column or ambiguous reference: {str(e)[:160]}") from e
    except Exception as e:
        raise SqlRejected(f"could not check the query: {str(e)[:120]}") from e
    final = qualified
    if isinstance(final, exp.Select):
        lim = final.args.get("limit")
        cur = None
        try:
            cur = int(lim.expression.name) if lim is not None else None
        except (ValueError, AttributeError):
            cur = None
        final = final.limit(min(cur, max_rows) if cur else max_rows)
    else:
        final = exp.select("*").from_(final.subquery("q")).limit(max_rows)
    return Checked(final.sql(dialect="duckdb"), sorted(set(tables)))
