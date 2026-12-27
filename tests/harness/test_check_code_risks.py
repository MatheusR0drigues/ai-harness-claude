"""Tests for the generated-code risk sensor (scripts/harness/check_code_risks.py)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import check_code_risks
import pytest
from config_fixtures import write_core

RISKY = [
    ("a.py", 'cur.execute("SELECT * FROM t WHERE id = " + user_id)', "sql-concatenation"),
    ("a.py", 'cur.execute(f"SELECT * FROM t WHERE id = {user_id}")', "sql-concatenation"),
    ("a.py", 'subprocess.run(f"ls {path}", shell=True)', "shell-injection"),
    ("a.py", 'os.system(f"rm {path}")', "shell-injection"),
    ("a.py", "value = eval(payload)", "dynamic-evaluation"),
    ("a.py", "exec(source)", "dynamic-evaluation"),
    ("a.py", "data = pickle.loads(blob)", "unsafe-deserialization"),
    ("a.py", "data = yaml.load(blob)", "unsafe-deserialization"),
    ("a.py", "token = random.choice(alphabet)", "weak-randomness"),
    ("a.py", "digest = hashlib.md5(password).hexdigest()", "broken-hash"),
    ("a.py", "digest = hashlib.sha1(secret).hexdigest()", "broken-hash"),
    ("a.py", "response = requests.get(url)", "missing-timeout"),
    ("a.py", "requests.get(url, verify=False, timeout=5)", "tls-verification-disabled"),
    ("a.js", "element.innerHTML = userInput;", "dom-injection"),
    ("a.tsx", "<div dangerouslySetInnerHTML={{ __html: body }} />", "dom-injection"),
    ("a.js", "db.query(`SELECT * FROM t WHERE id = ${id}`)", "sql-concatenation"),
    ("a.ts", "execSync(`tar -xf ${archive}`)", "shell-injection"),
    ("a.js", "const fn = new Function(body);", "dynamic-evaluation"),
    ("a.js", 'crypto.createHash("md5").update(password)', "broken-hash"),
    ("a.js", "const token = Math.random().toString(36);", "weak-randomness"),
    ("a.js", "https.request({ rejectUnauthorized: false });", "tls-verification-disabled"),
]

CLEAN = [
    ("a.py", 'cur.execute("SELECT * FROM t WHERE id = ?", (user_id,))'),
    ("a.py", 'subprocess.run(["ls", path], check=True)'),
    ("a.py", "data = yaml.safe_load(blob)"),
    ("a.py", "data = yaml.load(blob, Loader=yaml.SafeLoader)"),
    ("a.py", "token = secrets.token_hex(32)"),
    ("a.py", "digest = hashlib.sha256(payload).hexdigest()"),
    ("a.py", "response = requests.get(url, timeout=10)"),
    ("a.py", 'print("delete it and re-run the select from the menu")'),
    ("a.js", "element.textContent = userInput;"),
    ("a.js", "db.query('SELECT * FROM t WHERE id = $1', [id]);"),
]


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def configure(root: Path, include: str) -> Path:
    write_core(root)
    return write(root, "harness.toml", f"[code_risks]\ninclude = [{include}]\n")


@pytest.mark.parametrize(("name", "code", "rule"), RISKY)
def test_scan_text_reports_the_expected_rule(name: str, code: str, rule: str) -> None:
    findings = check_code_risks.scan_text(code, name, check_code_risks.rules_for(name))

    assert rule in {finding.rule for finding in findings}, findings


@pytest.mark.parametrize(("name", "code"), CLEAN)
def test_scan_text_leaves_safe_code_alone(name: str, code: str) -> None:
    findings = check_code_risks.scan_text(code, name, check_code_risks.rules_for(name))

    assert findings == []


def test_one_finding_per_rule_per_line() -> None:
    code = "eval(a) or eval(b)\nsafe = 1\nexec(c)\n"

    findings = check_code_risks.scan_text(code, "a.py", check_code_risks.rules_for("a.py"))

    assert [(f.line, f.rule) for f in findings] == [
        (1, "dynamic-evaluation"),
        (3, "dynamic-evaluation"),
    ]
    assert findings[0].render() == "a.py:1: [dynamic-evaluation]"


def test_allow_marker_accepts_a_proven_false_positive() -> None:
    code = f"value = eval(payload)  # {check_code_risks.ALLOW_MARKER}"

    assert check_code_risks.scan_text(code, "a.py", check_code_risks.rules_for("a.py")) == []


def test_python_rules_do_not_apply_to_javascript() -> None:
    names = {rule.name for rule in check_code_risks.rules_for("a.js")}

    assert "missing-timeout" not in names
    assert "dom-injection" in names


def test_files_without_rules_are_not_scanned() -> None:
    assert check_code_risks.rules_for("notes.md") == ()


def test_sensor_is_inert_when_no_code_path_is_configured(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "a.py", "value = eval(payload)\n")
    cfg = configure(tmp_path, "")

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 0
    assert "WARNING: no code paths configured" in capsys.readouterr().out


def test_configured_include_restricts_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "src/a.py", "value = eval(payload)\n")
    write(tmp_path, "b.py", "value = eval(payload)\n")
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert "CODE RISK SCAN FAILED: 1 finding(s)" in out
    assert "  src/a.py:1: [dynamic-evaluation]" in out
    assert "  b.py:1" not in out
    assert "--- fix hint ---" in out


def test_exempt_paths_are_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path, "src/vendor/a.py", "value = eval(payload)\n")
    write_core(tmp_path)
    cfg = write(
        tmp_path,
        "harness.toml",
        '[code_risks]\ninclude = ["src/**"]\nexempt_paths = ["src/vendor/"]\n',
    )

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 0
    assert "CODE RISK SCAN PASSED" in capsys.readouterr().out


def test_explicit_arguments_scan_files_and_directories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "lib/deep/a.py", "data = pickle.loads(blob)\n")
    write(tmp_path, "one.py", "requests.get(url)\n")
    cfg = configure(tmp_path, "")

    code = check_code_risks.main(["lib", "one.py"], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert "lib/deep/a.py:1: [unsafe-deserialization]" in out
    assert "one.py:1: [missing-timeout]" in out


def test_missing_config_keeps_the_sensor_inert(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "a.py", "value = eval(payload)\n")

    code = check_code_risks.main([], root=tmp_path, config_path=tmp_path / "missing.toml")

    assert code == 0
    assert "WARNING" in capsys.readouterr().out


def test_invalid_config_is_reported_instead_of_crashing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = write(tmp_path, "harness.toml", "[[gates]\n")

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 1
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_load_settings_reads_the_code_risks_table(tmp_path: Path) -> None:
    cfg = configure(tmp_path, '"scripts/**", "tools/**"')

    settings = check_code_risks.load_settings(cfg)

    assert settings.include == ("scripts/**", "tools/**")
    assert settings.exempt_paths == ()


SQL_CELL = 'q = f"SELECT * FROM t WHERE id = {user_id}"\nok = 1\nx = 2\nrequests.get(url)\n'


def notebook(*cells: Mapping[str, object]) -> str:
    return json.dumps({"cells": list(cells)})


def scan_notebook(root: Path, text: str) -> list[check_code_risks.Finding]:
    path = write(root, "src/nb.ipynb", text)
    return check_code_risks.scan_files([path], root, include=("src/**",))


def test_notebook_code_cell_reports_rules_with_cell_and_line(tmp_path: Path) -> None:
    as_list = {"cell_type": "code", "source": SQL_CELL.splitlines(keepends=True)}
    as_text = {"cell_type": "code", "source": SQL_CELL}

    found = scan_notebook(tmp_path, notebook(as_list, as_text))

    assert [(f.cell, f.line, f.rule) for f in found] == [
        (1, 1, "sql-concatenation"),
        (1, 4, "missing-timeout"),
        (2, 1, "sql-concatenation"),
        (2, 4, "missing-timeout"),
    ]
    assert found[0].render() == "src/nb.ipynb:cell 1 line 1: [sql-concatenation]"


def test_notebook_markdown_cells_are_not_scanned(tmp_path: Path) -> None:
    found = scan_notebook(tmp_path, notebook({"cell_type": "markdown", "source": SQL_CELL}))

    assert found == []


def test_notebook_magic_lines_are_blanked_without_shifting_numbers(tmp_path: Path) -> None:
    source = "%sql select * from t\n!pip install x\nvalue = eval(payload)\n"

    found = scan_notebook(tmp_path, notebook({"cell_type": "code", "source": source}))

    assert [(f.cell, f.line, f.rule) for f in found] == [(1, 3, "dynamic-evaluation")]


def test_notebook_allow_marker_accepts_a_line(tmp_path: Path) -> None:
    source = f"value = eval(payload)  # {check_code_risks.ALLOW_MARKER}\n"

    found = scan_notebook(tmp_path, notebook({"cell_type": "code", "source": source}))

    assert found == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", "unreadable notebook: src/nb.ipynb"),
        ('{"nbformat": 4}', "notebook without a cells list: src/nb.ipynb"),
    ],
)
def test_invalid_notebook_fails_the_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, message: str
) -> None:
    write(tmp_path, "src/nb.ipynb", text)
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 1
    assert f"CODE RISK SCAN FAILED: {message}" in capsys.readouterr().out


def test_notebook_findings_are_rendered_by_main(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "src/nb.ipynb", notebook({"cell_type": "code", "source": SQL_CELL}))
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 1
    assert "  src/nb.ipynb:cell 1 line 4: [missing-timeout]" in capsys.readouterr().out


def test_harness_own_sources_are_clean() -> None:
    sources = sorted((check_code_risks.REPO_ROOT / "scripts" / "harness").glob("*.py"))

    findings = check_code_risks.scan_files(sources, check_code_risks.REPO_ROOT, include=("**",))

    assert findings == [], findings


def test_repository_is_clean_under_the_real_configuration() -> None:
    assert check_code_risks.main([]) == 0


def test_scan_files_filters_include_and_rules_before_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path, "docs/readme.md", "plain\n")
    write(tmp_path, "src/notes.md", "plain\n")
    write(tmp_path, "src/config.toml", "[a]\nb = 1\n")
    write(tmp_path, "other/bad.py", "value = eval(payload)\n")
    write(tmp_path, "src/app.py", "value = eval(payload)\n")
    write(tmp_path, "src/ui.ts", "element.innerHTML = userInput;\n")
    write(tmp_path, "src/nb.ipynb", notebook({"cell_type": "code", "source": "eval(payload)\n"}))

    all_files = [
        tmp_path / "docs/readme.md",
        tmp_path / "src/notes.md",
        tmp_path / "src/config.toml",
        tmp_path / "other/bad.py",
        tmp_path / "src/app.py",
        tmp_path / "src/ui.ts",
        tmp_path / "src/nb.ipynb",
    ]
    is_file_calls: list[Path] = []
    original_is_file = Path.is_file

    def spy_is_file(self: Path) -> bool:
        is_file_calls.append(self)
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", spy_is_file)

    findings = check_code_risks.scan_files(all_files, tmp_path, include=("src/**",))

    assert sorted(is_file_calls) == sorted(
        [
            tmp_path / "src/app.py",
            tmp_path / "src/ui.ts",
            tmp_path / "src/nb.ipynb",
        ]
    )
    assert sorted((f.path, f.rule) for f in findings) == [
        ("src/app.py", "dynamic-evaluation"),
        ("src/nb.ipynb", "dynamic-evaluation"),
        ("src/ui.ts", "dom-injection"),
    ]
    static_prefixes = (
        check_code_risks._static_include_prefixes  # pyright: ignore[reportPrivateUsage]
    )
    assert static_prefixes(["scripts/**", "harness/packs/**", "tools/**"]) == (
        "scripts",
        "harness/packs",
        "tools",
    )
    assert static_prefixes(["**/app.py"]) is None
    assert static_prefixes(["src/**", "*.py"]) is None
    assert static_prefixes(["src/foo"]) is None
    assert static_prefixes(["../scripts/**"]) is None
    assert static_prefixes([]) is None


def test_main_static_prefixes_respect_gitignore_in_git_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    import check_secrets

    repo = tmp_path / "repo"
    repo.mkdir()
    write_core(repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text("scripts/ignored.py\n", encoding="utf-8")
    (repo / "harness.toml").write_text(
        '[project]\nname = "demo"\n\n[code_risks]\ninclude = ["scripts/**"]\n',
        encoding="utf-8",
    )
    (repo / "scripts").mkdir()
    (repo / "scripts" / "clean.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "scripts" / "ignored.py").write_text("eval(user_input)\n", encoding="utf-8")
    monkeypatch.delenv(check_secrets.INVENTORY_ENV, raising=False)

    assert check_code_risks.main([], root=repo, config_path=repo / "harness.toml") == 0


@pytest.mark.parametrize(
    "snippet",
    [
        "digest = hashlib.sha256(cpf.encode()).hexdigest()",
        "digest = hashlib.sha512(cnpj.encode()).hexdigest()",
        "digest = hashlib.sha384(cep.encode()).hexdigest()",
        "digest = hashlib.sha1(ssn.encode()).hexdigest()",
        "digest = hashlib.md5(phone.encode()).hexdigest()",
        'digest = hashlib.new("sha256", telefone.encode()).hexdigest()',
        "digest = hashlib.sha256(celular.encode()).hexdigest()",
        "digest = hashlib.sha256(user_cpf.encode()).hexdigest()",
        "digest = hashlib.sha256(cpf_cliente.encode()).hexdigest()",
        "digest = hashlib.sha256(clientPhone.encode()).hexdigest()",
        "cpf_hash = hashlib.sha256(x.encode()).hexdigest()",
    ],
)
def test_unkeyed_pii_hash_detected_in_python_variants(snippet: str) -> None:
    findings = check_code_risks.scan_text(
        snippet, "src/app.py", check_code_risks.rules_for("src/app.py")
    )

    assert "unkeyed-pii-hash" in {f.rule for f in findings}, findings


def test_unkeyed_pii_hash_detected_in_python_and_notebook(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    py_lines = [
        "a = hashlib.sha256(cpf.encode())",
        "b = hashlib.sha512(cnpj.encode())",
        "c = hashlib.sha384(cep.encode())",
        "d = hashlib.sha1(ssn.encode())",
        "e = hashlib.md5(phone.encode())",
        'f = hashlib.new("sha256", telefone.encode())',
        "g = hashlib.sha256(celular.encode())",
        "h = hashlib.sha256(user_cpf.encode())",
        "i = hashlib.sha256(cpf_cliente.encode())",
        "j = hashlib.sha256(clientPhone.encode())",
        "cpf_hash = hashlib.sha256(x)",
    ]
    write(tmp_path, "src/pii.py", "\n".join(py_lines) + "\n")
    write(
        tmp_path,
        "src/pii.ipynb",
        notebook({"cell_type": "code", "source": "h = hashlib.sha256(cpf.encode())\n"}),
    )
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    for lineno in range(1, len(py_lines) + 1):
        assert f"  src/pii.py:{lineno}: [unkeyed-pii-hash]" in out
    assert "  src/pii.ipynb:cell 1 line 1: [unkeyed-pii-hash]" in out


def test_unkeyed_pii_hash_detected_in_js_ts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path,
        "src/pii.js",
        "\n".join(
            [
                'const a = createHash("sha256").update(cpf).digest("hex");',
                "const b = createHash('sha512').update(cnpj).digest('hex');",
                'const c = createHash("sha384").update(cep).digest("hex");',
            ]
        )
        + "\n",
    )
    write(
        tmp_path,
        "src/pii.ts",
        "\n".join(
            [
                'const d = createHash("sha1").update(ssn).digest("hex");',
                'const e = createHash("md5").update(phone).digest("hex");',
                'const f = createHash("sha256").update(telefone).digest("hex");',
                'const g = createHash("sha256").update(celular).digest("hex");',
            ]
        )
        + "\n",
    )
    write(
        tmp_path,
        "src/pii.tsx",
        "\n".join(
            [
                'const h = createHash("sha256").update(userCpf).digest("hex");',
                'const i = createHash("sha256").update(clientPhone).digest("hex");',
            ]
        )
        + "\n",
    )
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert "  src/pii.js:1: [unkeyed-pii-hash]" in out
    assert "  src/pii.js:2: [unkeyed-pii-hash]" in out
    assert "  src/pii.js:3: [unkeyed-pii-hash]" in out
    assert "  src/pii.ts:1: [unkeyed-pii-hash]" in out
    assert "  src/pii.ts:2: [unkeyed-pii-hash]" in out
    assert "  src/pii.ts:3: [unkeyed-pii-hash]" in out
    assert "  src/pii.ts:4: [unkeyed-pii-hash]" in out
    assert "  src/pii.tsx:1: [unkeyed-pii-hash]" in out
    assert "  src/pii.tsx:2: [unkeyed-pii-hash]" in out


def test_keyed_hash_and_non_pii_words_are_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path,
        "src/clean.py",
        "\n".join(
            [
                "mac1 = hmac.new(key, cpf.encode(), hashlib.sha256).hexdigest()",
                'mac2 = hmac.digest(key, cpf.encode(), "sha256")',
                "mac3 = hkdf(hashlib.sha256, salt, cpf)",
                "h1 = hashlib.sha256(except_value.encode()).hexdigest()",
                "h2 = hashlib.sha256(accept_header.encode()).hexdigest()",
                "h3 = hashlib.sha256(concept_id.encode()).hexdigest()",
                "h4 = hashlib.sha256(intercept_flag.encode()).hexdigest()",
                "h5 = hashlib.sha256(classname.encode()).hexdigest()",
                "h6 = hashlib.sha256(symphony.encode()).hexdigest()",
            ]
        )
        + "\n",
    )
    write(
        tmp_path,
        "src/clean.ts",
        'const mac = crypto.createHmac("sha256", key).update(userPhone).digest("hex");\n',
    )
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 0
    assert "CODE RISK SCAN PASSED" in out


def test_unkeyed_pii_hash_respects_allow_marker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = check_code_risks.ALLOW_MARKER
    write(tmp_path, "src/a.py", f"h = hashlib.sha256(cpf.encode())  # {marker}\n")
    write(tmp_path, "src/a.ts", f'const h = createHash("sha256").update(cpf);  // {marker}\n')
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 0
    assert "CODE RISK SCAN PASSED" in capsys.readouterr().out


def test_unkeyed_pii_hash_hint_and_stdlib_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "src/a.py", "digest = hashlib.sha256(cpf.encode()).hexdigest()\n")
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert "HMAC-SHA256" in out
    assert "HKDF" in out
    assert "vault" in out or "environment variable" in out


@pytest.mark.parametrize(
    ("rel", "code_line"),
    [
        ("src/fpe.py", "cipher = FF3Cipher(key, tweak)"),
        ("src/fpe.py", "from ff3 import FF3Cipher"),
        ("src/fpe.py", "import ff3"),
        ("src/fpe.py", 'mode = "FF3-1"'),
        ("src/fpe.py", 'mode = "FF3_1"'),
        ("src/fpe.py", 'algo = "AES-FF3"'),
        ("src/fpe.ts", 'const ff3 = require("ff3");'),
        ("src/fpe.ts", 'const mode = "FF3-1";'),
        ("src/fpe.ts", 'const algo = "AES-FF3";'),
    ],
)
def test_deprecated_fpe_mode_detected_in_py_nb_js_ts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rel: str, code_line: str
) -> None:
    write(tmp_path, rel, code_line + "\n")
    write(
        tmp_path,
        "src/fpe.ipynb",
        notebook({"cell_type": "code", "source": "from ff3 import FF3Cipher\n"}),
    )
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert f"  {rel}:1: [deprecated-fpe-mode]" in out
    assert "  src/fpe.ipynb:cell 1 line 1: [deprecated-fpe-mode]" in out


def test_ff1_and_hex_colors_do_not_trigger_deprecated_fpe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path,
        "src/safe.py",
        "\n".join(
            [
                'mode = "FF1"',
                "cipher = FF1Cipher(key, tweak)",
                'algo = "AES-FF1"',
                'color = "#ff3"',
                "mask = 0xff3",
            ]
        )
        + "\n",
    )
    write(
        tmp_path,
        "src/safe.ts",
        'const color = "#ff3";\nconst mode = "FF1";\nconst mask = 0xff3;\n',
    )
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 0
    assert "CODE RISK SCAN PASSED" in capsys.readouterr().out


def test_deprecated_fpe_mode_respects_allow_marker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = check_code_risks.ALLOW_MARKER
    write(tmp_path, "src/a.py", f"cipher = FF3Cipher(key, tweak)  # {marker}\n")
    write(tmp_path, "src/a.ts", f'const mode = "FF3-1";  // {marker}\n')
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)

    assert code == 0
    assert "CODE RISK SCAN PASSED" in capsys.readouterr().out


def test_deprecated_fpe_hint_mentions_nist_and_ff1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "src/a.py", "cipher = FF3Cipher(key, tweak)\n")
    cfg = configure(tmp_path, '"src/**"')

    code = check_code_risks.main([], root=tmp_path, config_path=cfg)
    out = capsys.readouterr().out

    assert code == 1
    assert "NIST SP 800-38G Rev. 1" in out
    assert "FF3" in out
    assert "FF3-1" in out
    assert "FF1" in out
