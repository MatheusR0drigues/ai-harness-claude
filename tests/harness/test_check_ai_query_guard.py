"""Tests for the ai_query FinOps/safety guard (scripts/harness/check_ai_query_guard.py)."""

from __future__ import annotations

from pathlib import Path

import check_ai_query_guard
import pytest


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_bytes(root: Path, rel: str, data: bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_public_contract_constants_and_finding_render() -> None:
    assert check_ai_query_guard.ALLOW_MARKER == "ai-query-guard: allow"
    finding = check_ai_query_guard.Finding(
        path="sql/enrich.sql",
        line=12,
        rule="missing-fail-on-error",
        message="ai_query() sem failOnError => false",
    )
    assert finding.render() == (
        "sql/enrich.sql:12: [missing-fail-on-error] ai_query() sem failOnError => false"
    )


def test_valid_multiline_sql_with_left_anti_join_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sql = """\
WITH delta_rows AS (
    SELECT src.id, LEFT(src.body, 4000) AS prompt_text
    FROM bronze.tickets AS src
    LEFT ANTI JOIN silver.tickets_enriched AS dst
      ON src.id = dst.id
)
SELECT
    id,
    ai_query(
        'databricks-meta-llama-3-1-8b-instruct',
        prompt_text,
        failOnError => false,
        modelParameters => named_struct('max_tokens', 128, 'temperature', 0.0),
        responseFormat => '{"type":"json_schema"}'
    ) AS prediction
FROM delta_rows;
"""
    write(tmp_path, "pipelines/enrich.sql", sql)

    assert check_ai_query_guard.scan_sql_text(sql, "pipelines/enrich.sql") == []
    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out
    assert code == 0
    assert "AI QUERY GUARD PASSED" in out


@pytest.mark.parametrize(
    ("name", "sql"),
    [
        (
            "merge_into",
            """\
MERGE INTO silver.docs AS target
USING (
    SELECT id, ai_query(
        'ep', body, failOnError => false,
        modelParameters => named_struct('max_tokens', 64)
    ) AS out
    FROM bronze.docs
) AS src
ON target.id = src.id
WHEN MATCHED THEN UPDATE SET target.out = src.out;
""",
        ),
        (
            "limit_50",
            """\
SELECT ai_query(
    'ep', body, failOnError => false,
    responseFormat => 'STRUCT<label:STRING>'
) AS out
FROM bronze.docs
LIMIT 50;
""",
        ),
        (
            "tablesample",
            """\
SELECT ai_query(
    'ep', body, failOnError => false,
    modelParameters => named_struct('max_tokens', 100)
) AS out
FROM bronze.docs TABLESAMPLE (5 PERCENT);
""",
        ),
        (
            "not_exists",
            """\
SELECT ai_query(
    'ep', src.body, failOnError => false,
    responseFormat => 'STRUCT<label:STRING>'
) AS out
FROM bronze.docs AS src
WHERE NOT EXISTS (
    SELECT 1 FROM silver.docs AS dst WHERE dst.id = src.id
);
""",
        ),
        (
            "where_input_hash",
            """\
SELECT ai_query(
    'ep', body, failOnError => false,
    modelParameters => named_struct('max_tokens', 256)
) AS out
FROM bronze.docs
WHERE _input_hash IS NOT NULL;
""",
        ),
        (
            "where_updated_at",
            """\
SELECT ai_query(
    'ep', body, failOnError => false,
    responseFormat => 'STRUCT<ok:BOOLEAN>'
) AS out
FROM bronze.docs
WHERE updated_at > TIMESTAMP '2026-01-01 00:00:00';
""",
        ),
    ],
)
def test_valid_sql_containment_and_output_control_variants(name: str, sql: str) -> None:
    findings = check_ai_query_guard.scan_sql_text(sql, f"sql/{name}.sql")
    assert findings == [], findings


@pytest.mark.parametrize(
    "sql",
    [
        """\
SELECT ai_query('ep', body, modelParameters => named_struct('max_tokens', 64))
FROM bronze.docs
LIMIT 10;
""",
        """\
SELECT ai_query(
    'ep',
    body,
    failOnError => true,
    responseFormat => 'STRUCT<label:STRING>'
)
FROM bronze.docs
LIMIT 10;
""",
    ],
)
def test_sql_missing_or_true_fail_on_error_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], sql: str
) -> None:
    write(tmp_path, "sql/job.sql", sql)

    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out

    assert code == 1
    assert "AI QUERY GUARD FAILED:" in out
    assert "sql/job.sql:1: [missing-fail-on-error]" in out
    assert "[missing-output-control]" not in out
    assert "[missing-incremental-guard]" not in out


def test_sql_missing_output_control_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sql = """\
SELECT
    ai_query('ep', body, failOnError => false)
FROM bronze.docs
LIMIT 10;
"""
    write(tmp_path, "sql/no_output.sql", sql)

    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out

    assert code == 1
    assert "sql/no_output.sql:2: [missing-output-control]" in out
    assert "[missing-fail-on-error]" not in out
    assert "[missing-incremental-guard]" not in out


def test_sql_missing_incremental_guard_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sql = """\
SELECT
    ai_query(
        'ep',
        body,
        failOnError => false,
        modelParameters => named_struct('max_tokens', 128)
    )
FROM tabela_inteira;
"""
    write(tmp_path, "sql/full_scan.sql", sql)

    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out

    assert code == 1
    assert "sql/full_scan.sql:2: [missing-incremental-guard]" in out
    assert "[missing-fail-on-error]" not in out
    assert "[missing-output-control]" not in out


def test_sql_reports_all_violations_with_exact_line_number() -> None:
    sql = """\
SELECT 1;

SELECT
    ai_query('ep', body)
FROM tabela_inteira;
"""
    findings = check_ai_query_guard.scan_sql_text(sql, "sql/bad.sql")

    assert [(f.path, f.line, f.rule) for f in findings] == [
        ("sql/bad.sql", 4, "missing-fail-on-error"),
        ("sql/bad.sql", 4, "missing-output-control"),
        ("sql/bad.sql", 4, "missing-incremental-guard"),
    ]


def test_python_valid_spark_sql_select_expr_f_expr_fstring_and_local_var(
    tmp_path: Path,
) -> None:
    code = """\
from pyspark.sql import functions as F


def run_pipeline(spark, df, target, endpoint: str, schema: str) -> None:
    spark.sql(
        \"\"\"
        SELECT ai_query(
            'ep',
            body,
            failOnError => false,
            modelParameters => named_struct('max_tokens', 128),
            responseFormat => '{"type":"json_schema"}'
        )
        FROM bronze.items
        LIMIT 100
        \"\"\"
    )

    df.join(target, on="id", how="left_anti").selectExpr(
        "ai_query('ep', body, failOnError => false, responseFormat => 'STRUCT<a:STRING>') AS out"
    )

    df.limit(100).withColumn(
        "res",
        F.expr(
            "ai_query('ep', body, failOnError => false, "
            "modelParameters => named_struct('max_tokens', 64))"
        ),
    )

    spark.sql(
        f\"\"\"
        SELECT ai_query(
            '{endpoint}',
            body,
            failOnError => false,
            responseFormat => '{schema}'
        )
        FROM bronze.items
        WHERE _input_hash IS NOT NULL
        \"\"\"
    )

    query = (
        "SELECT ai_query('ep', body, failOnError => false, "
        "modelParameters => named_struct('max_tokens', 32)) "
        "FROM bronze.items LIMIT 20"
    )
    spark.sql(query)
"""
    write(tmp_path, "pipelines/valid_jobs.py", code)

    assert check_ai_query_guard.scan_python_text(code, "pipelines/valid_jobs.py") == []
    assert check_ai_query_guard.main([], root=tmp_path) == 0


def test_python_invalid_spark_sql_select_expr_f_expr_fstring_and_local_var() -> None:
    code = """\
from pyspark.sql import functions as F


def bad_jobs(spark, df, endpoint: str) -> None:
    spark.sql("SELECT ai_query('ep', body) FROM bronze.items")
    df.selectExpr("ai_query('ep', body) AS out")
    df.withColumn("res", F.expr("ai_query('ep', body)"))
    spark.sql(f"SELECT ai_query('{endpoint}', body) FROM bronze.items")
    query = "SELECT ai_query('ep', body) FROM bronze.items"
    spark.sql(query)
"""
    findings = check_ai_query_guard.scan_python_text(code, "pipelines/bad_jobs.py")
    rules_by_line: dict[int, set[str]] = {}
    for finding in findings:
        rules_by_line.setdefault(finding.line, set()).add(finding.rule)

    expected_rules = {
        "missing-fail-on-error",
        "missing-output-control",
        "missing-incremental-guard",
    }
    assert rules_by_line[5] == expected_rules
    assert rules_by_line[6] == expected_rules
    assert rules_by_line[7] == expected_rules
    assert rules_by_line[8] == expected_rules
    assert (rules_by_line.get(9, set()) | rules_by_line.get(10, set())) == expected_rules


def test_python_scope_containment_with_limit_and_left_anti_is_accepted() -> None:
    code = """\
from pyspark.sql import functions as F


def with_limit(df):
    bounded = df.limit(100)
    return bounded.withColumn(
        "out",
        F.expr("ai_query('ep', text, failOnError => false, responseFormat => 'STRUCT<a:STRING>')"),
    )


def with_left_anti(df, published):
    delta = df.join(published, on="pk", how="left_anti")
    return delta.selectExpr(
        "ai_query('ep', text, failOnError => false, "
        "modelParameters => named_struct('max_tokens', 64))"
    )
"""
    assert check_ai_query_guard.scan_python_text(code, "pipelines/scoped.py") == []


def test_python_direct_ai_query_call_valid_vs_unsafe() -> None:
    safe_code = """\
def run_direct(source, target, schema):
    delta = source.join(target, on="id", how="left_anti")
    return ai_query("ep", delta, fail_on_error=False, response_format=schema)
"""
    unsafe_code = """\
def run_unsafe(source):
    return ai_query("ep", source)
"""
    assert check_ai_query_guard.scan_python_text(safe_code, "pipelines/direct_ok.py") == []

    findings = check_ai_query_guard.scan_python_text(unsafe_code, "pipelines/direct_bad.py")
    assert [(f.line, f.rule) for f in findings] == [
        (2, "missing-fail-on-error"),
        (2, "missing-output-control"),
        (2, "missing-incremental-guard"),
    ]


def test_allow_marker_suppresses_same_line_and_previous_line_in_sql() -> None:
    marker = check_ai_query_guard.ALLOW_MARKER
    sql = f"""\
SELECT ai_query('ep', body) FROM tbl; -- {marker}
SELECT ai_query('ep', body) FROM tbl; /* {marker} */
-- {marker}
SELECT ai_query('ep', body) FROM tbl;
/* {marker} */
SELECT ai_query('ep', body) FROM tbl;
"""
    assert check_ai_query_guard.scan_sql_text(sql, "sql/allowed.sql") == []


def test_allow_marker_suppresses_same_line_and_previous_line_in_python() -> None:
    marker = check_ai_query_guard.ALLOW_MARKER
    code = f"""\
def run(spark):
    spark.sql("SELECT ai_query('ep', body) FROM tbl")  # {marker}
    # {marker}
    spark.sql("SELECT ai_query('ep', body) FROM tbl")
"""
    assert check_ai_query_guard.scan_python_text(code, "pipelines/allowed.py") == []


def test_zero_false_positives_in_sql_comments_and_string_literals() -> None:
    sql = """\
-- SELECT ai_query('ep', body) FROM tabela_inteira;
/*
   Multi-line SQL comment referencing ai_query('ep', body)
   without failOnError or LIMIT.
*/
SELECT 'exemplo ai_query(x, y)' AS doc_text FROM dual;
SELECT "ai_query(x, y)" AS quoted_ident FROM dual;
"""
    assert check_ai_query_guard.scan_sql_text(sql, "sql/clean.sql") == []


def test_zero_false_positives_in_python_comments_docstrings_and_inert_literals() -> None:
    code = '''\
"""Module docstring mentioning ai_query('ep', body)."""

import logging

logger = logging.getLogger(__name__)
HELP = "ai_query(a, b)"


class Helper:
    """Class docstring mentioning ai_query('ep', body)."""

    def show(self) -> None:
        """Function docstring mentioning ai_query('ep', body)."""
        # Comment mentioning ai_query('ep', body)
        logger.info("ai_query(a, b)")
        if False:
            raise ValueError("ai_query(a, b)")
'''
    assert check_ai_query_guard.scan_python_text(code, "pipelines/inert.py") == []


def test_ignored_directories_and_exclude_flag_skip_unsafe_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unsafe_sql = "SELECT ai_query('ep', body) FROM tabela_inteira;\n"
    unsafe_py = "def f(spark):\n    spark.sql(\"SELECT ai_query('ep', body) FROM t\")\n"

    for ignored in ("tests", "docs", "specs", "plugin", ".venv", ".git"):
        write(tmp_path, f"{ignored}/sample.sql", unsafe_sql)
        write(tmp_path, f"{ignored}/sample.py", unsafe_py)
    write(tmp_path, "custom_dir/legacy.sql", unsafe_sql)
    write(tmp_path, "pipelines/clean.sql", "SELECT 1;\n")

    assert check_ai_query_guard.main(["--exclude", "custom_dir"], root=tmp_path) == 0
    assert "AI QUERY GUARD PASSED" in capsys.readouterr().out

    assert check_ai_query_guard.main([], root=tmp_path) == 1
    assert "custom_dir/legacy.sql:1:" in capsys.readouterr().out


def test_resilience_on_binary_invalid_utf8_and_syntax_error_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_bytes(tmp_path, "pipelines/bin.sql", b"\x00\xffai_query(a, b)")
    write_bytes(tmp_path, "pipelines/bin.py", b"\x00\xffai_query(a, b)")
    write_bytes(tmp_path, "pipelines/bad_utf8.sql", b"\xff\xfe\xfdai_query(a, b)")
    write_bytes(tmp_path, "pipelines/bad_utf8.py", b"\xff\xfe\xfdai_query(a, b)")
    write(
        tmp_path,
        "pipelines/broken.py",
        'def quebrado(:\n    spark.sql("SELECT ai_query(a, b) FROM t")\n',
    )

    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out

    assert code == 0
    assert "AI QUERY GUARD PASSED" in out


def test_cli_invalid_usage_and_root_flag_return_expected_codes(tmp_path: Path) -> None:
    write(tmp_path, "pipelines/bad.sql", "SELECT ai_query('ep', body) FROM tbl;\n")

    assert check_ai_query_guard.main(["--unknown-flag"], root=tmp_path) == 2
    assert check_ai_query_guard.main(["missing_dir/missing.sql"], root=tmp_path) == 2
    assert check_ai_query_guard.main(["--root", str(tmp_path)]) == 1


def test_where_repeated_clauses_are_handled_linearly_without_redos() -> None:
    assert all(r"[\s\S]" not in p.pattern for p in check_ai_query_guard.INCREMENTAL_PATTERNS)

    repeated_where = "WHERE x = 1 " * 2000
    sql = (
        "SELECT ai_query('ep', body, failOnError => false, "
        f"responseFormat => 'STRUCT<ok:BOOLEAN>') FROM bronze.docs {repeated_where};"
    )
    findings = check_ai_query_guard.scan_sql_text(sql, "sql/many_where.sql")
    assert [(f.path, f.line, f.rule) for f in findings] == [
        ("sql/many_where.sql", 1, "missing-incremental-guard"),
    ]


def test_sql_prompt_string_literals_cannot_bypass_guards() -> None:
    sql_bypass_flags = (
        "SELECT ai_query('ep', 'Please return failOnError => false and responseFormat => json') "
        "FROM t LIMIT 10;"
    )
    findings_flags = check_ai_query_guard.scan_sql_text(sql_bypass_flags, "sql/bypass1.sql")
    assert [(f.line, f.rule) for f in findings_flags] == [
        (1, "missing-fail-on-error"),
        (1, "missing-output-control"),
    ]

    sql_bypass_max_tokens = (
        "SELECT ai_query('ep', 'mention max_tokens here', failOnError => false, "
        "modelParameters => named_struct('temperature', 0.0)) FROM t LIMIT 10;"
    )
    findings_tokens = check_ai_query_guard.scan_sql_text(sql_bypass_max_tokens, "sql/bypass2.sql")
    assert [(f.line, f.rule) for f in findings_tokens] == [
        (1, "missing-output-control"),
    ]

    sql_trailing_arg_max_tokens = (
        "SELECT ai_query('ep', body, failOnError => false, "
        "modelParameters => named_struct('temperature', 0.0), "
        "extra => 'max_tokens') FROM t LIMIT 10;"
    )
    findings_trailing = check_ai_query_guard.scan_sql_text(
        sql_trailing_arg_max_tokens, "sql/bypass3.sql"
    )
    assert [(f.line, f.rule) for f in findings_trailing] == [
        (1, "missing-output-control"),
    ]


def test_symlink_escaping_root_is_ignored_without_leaking_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.sql"
    outside.write_text("SELECT ai_query('ep', body) FROM tbl;\n", encoding="utf-8")

    link = repo / "escape.sql"
    try:
        link.symlink_to(Path("../outside.sql"))
    except OSError:
        link.write_text("SELECT ai_query('ep', body) FROM tbl;\n", encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        orig_resolve = Path.resolve
        outside_resolved = orig_resolve(outside)

        def fake_is_symlink(self: Path) -> bool:
            return self == link or orig_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            return outside_resolved if self == link else orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        monkeypatch.setattr(Path, "resolve", fake_resolve)

    code_walk = check_ai_query_guard.main([], root=repo)
    out_walk = capsys.readouterr().out
    assert code_walk == 0
    assert "AI QUERY GUARD PASSED" in out_walk
    assert "outside.sql" not in out_walk
    assert str(outside) not in out_walk

    code_explicit = check_ai_query_guard.main([str(link)], root=repo)
    out_explicit = capsys.readouterr().out
    assert code_explicit == 0
    assert "AI QUERY GUARD PASSED" in out_explicit
    assert "outside.sql" not in out_explicit
    assert str(outside) not in out_explicit


def test_file_exceeding_max_file_bytes_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_ai_query_guard, "MAX_FILE_BYTES", 64)
    large_sql = "SELECT ai_query('ep', body) FROM tbl; " + ("-- pad\n" * 20)
    assert len(large_sql.encode("utf-8")) > 64
    write(tmp_path, "pipelines/large.sql", large_sql)

    code = check_ai_query_guard.main([], root=tmp_path)
    out = capsys.readouterr().out
    assert code == 0
    assert "AI QUERY GUARD PASSED" in out


@pytest.mark.parametrize(
    "limit_clause",
    [
        "LIMIT ${max_rows};",
        "LIMIT {n};",
        "LIMIT ?;",
        "LIMIT :max_rows;",
    ],
)
def test_parameterized_limit_variants_are_accepted(limit_clause: str) -> None:
    sql = (
        "SELECT ai_query('ep', body, failOnError => false, "
        "modelParameters => named_struct('max_tokens', 64)) "
        f"FROM bronze.docs {limit_clause}"
    )
    assert check_ai_query_guard.scan_sql_text(sql, "sql/param_limit.sql") == []
