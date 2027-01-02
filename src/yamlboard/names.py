"""Names that a command needs before it loads what reads them: the files of a reports' folder, the databases.

``yamlboard run`` waits for the board it started, for as long as that runs, with what it imported: standard library only.
"""

DATASOURCES_FILE = "datasources.yml"
ACCESS_FILE = "access.yml"  # who may read what (access.py): not a report either
ACCESS_FILES = (ACCESS_FILE, "access.yaml")  # access.py reads either, as the reports' loader skips either
CHANNELS_FILE = "channels.yml"  # where alerts go (channels.py): not a report either
THEME_FILE = "theme.yml"  # the logo and the colours (theme.py): not a report, unless it is one (schema.is_theme)
THEME_FILES = (THEME_FILE, "theme.yaml")
THEME_VAR = "YAMLBOARD_THEME"
BOARD_FILE = "board.yml"  # the regional settings (region.py): not a report, unless it is one
BOARD_FILES = (BOARD_FILE, "board.yaml")
RULED_VAR = "YAMLBOARD_RULED"  # set by `yamlboard run` when the folder has access rules as it starts: they must not go away
MAX_ROWS_VAR = "YAMLBOARD_MAX_ROWS"  # the rows a file of a report's rows holds at most (export.max_rows)
MOST_ROWS = 1_000_000  # what it can say: an Excel sheet has 1,048,576 lines
HISTORY_VAR = "YAMLBOARD_HISTORY"  # set by `yamlboard run --history` alone: readers see who changed a report
RESULTS_VAR = "YAMLBOARD_RESULTS_MB"  # the memory of the results kept under a version of the data
PREPARE_VAR = "YAMLBOARD_PREPARE"  # set by `yamlboard run` when `board.yml` has `prepare`: its pages are read before anybody opens one
PROPOSE_VAR = "YAMLBOARD_PROPOSE"  # set by `yamlboard run --propose` alone: where changes are proposed (forge.Target)
EMBED_VAR = "YAMLBOARD_EMBED"  # set by `yamlboard run` when `access.yml` has `embed`: only then are there pages for a frame


def megabytes(text: str) -> int | None:
    """What ``RESULTS_VAR`` says; None: nothing, or no number from 1 to 999,999."""
    text = text.strip()
    return int(text) or None if text.isascii() and text.isdigit() and len(text) <= 6 else None


class RegionError(ValueError):
    """A ``board.yml`` that does not load (region.py). Here, as every command answers it and `run` must not load what reads it."""


# Streamlit's options for a board without a theme: what theme.variables gives then (tests/test_theme.py compares them).
OWN_THEME = {
    "STREAMLIT_THEME_BASE": "light",
    "STREAMLIT_THEME_PRIMARY_COLOR": "#174D98",
    "STREAMLIT_THEME_BACKGROUND_COLOR": "#FFFFFF",
    "STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR": "#EEF3F8",
    "STREAMLIT_THEME_TEXT_COLOR": "#0B0B0B",
    "STREAMLIT_THEME_LINK_COLOR": "#0054A3",
    "STREAMLIT_THEME_GREEN_TEXT_COLOR": "#0E6B2B",
    "STREAMLIT_THEME_RED_TEXT_COLOR": "#A8323A",
    "STREAMLIT_THEME_YELLOW_TEXT_COLOR": "#7A5A04",
    "STREAMLIT_THEME_ORANGE_TEXT_COLOR": "#A84A00",
}
# The databases of ``yamlboard sql --dialect``: a class of dialects.py each (tests/test_light_run.py compares them).
DIALECT_NAMES = (
    "bigquery", "clickhousedb", "databricks", "duckdb", "mariadb", "mssql", "mysql", "oracle", "postgresql",
    "redshift", "snowflake", "sqlite", "trino",
)

# Each database whose driver is not in the base package: its name, the extra that has it, the address it is written with and
# the module it needs. Another way to write the address asks SQLAlchemy for another driver (``postgresql://``: psycopg2).
DRIVERS = {
    "postgresql": ("PostgreSQL", "postgres", "postgresql+psycopg", "psycopg"),
    "snowflake": ("Snowflake", "snowflake", "snowflake", "snowflake.sqlalchemy"),
    "databricks": ("Databricks", "databricks", "databricks", "databricks.sqlalchemy"),
    "bigquery": ("BigQuery", "bigquery", "bigquery", "sqlalchemy_bigquery"),
    "mssql": ("SQL Server", "mssql", "mssql+pyodbc", "pyodbc"),
    "oracle": ("Oracle", "oracle", "oracle+oracledb", "oracledb"),
    "mariadb": ("MariaDB", "mariadb", "mariadb+pymysql", "pymysql"),
    "mysql": ("MySQL", "mariadb", "mysql+pymysql", "pymysql"),
    "clickhousedb": ("ClickHouse", "clickhouse", "clickhousedb", "clickhouse_connect"),
    "trino": ("Trino", "trino", "trino", "trino"),
    "redshift": ("Amazon Redshift", "redshift", "redshift+redshift_connector", "redshift_connector"),
}
# What people write in place of one of these, which SQLAlchemy does not know.
DRIVER_ALIASES = {"postgres": "postgresql", "timescaledb": "postgresql", "clickhouse": "clickhousedb", "sqlserver": "mssql"}
