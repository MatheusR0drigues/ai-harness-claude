"""Static offline sanity gate for Databricks Asset Bundles (DABs, stdlib-only).

Inspects `databricks.yml` and `resources/**/*.y(a)ml` using a linear indentation-based
YAML scanner preserving exact 1-based line numbers without third-party dependencies.

Detects and blocks 8 violation classes:
  1. Literal secrets/tokens (`dapi...`, private keys, `Authorization: Bearer/Basic`,
     unparameterized password/token/secret keys) -- never suppressible by allow markers
  2. `pyspark` declared inside Serverless `environments` `dependencies`
  3. Serverless `environments` entry missing non-empty `environment_version`
  4. Python task (`spark_python_task`, `python_wheel_task`) without `environment_key`
     or explicit cluster (`job_cluster_key`, `new_cluster`, `existing_cluster_id`)
  5. Legacy `dbfs:/` paths (including `dbfs:/mnt/...`)
  6. `initial_manage_principal: users`
  7. Idle/unbounded compute in `new_cluster` / `job_clusters` (FinOps: requires
     `autotermination_minutes` in `1..N` or governed `policy_id`; explicit `0` or
     `> N` always fails)
  8. Continuous 24x7 execution (`continuous: true`) without audit allowance

Supports `# dabs-sanity: allow` on non-secret lines and ignores `#` comment lines.
Fails closed on unreadable files, invalid UTF-8, escaping symlinks, and invalid CLI bounds.
"""

from __future__ import annotations

import argparse
import importlib
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path


def _resolve_harness_dir() -> Path:
    here = Path(__file__).resolve()
    dotdir_runtime = here.parents[3] / "runtime"
    if (dotdir_runtime / "check_secrets.py").is_file():
        return dotdir_runtime
    return here.parents[4] / "scripts" / "harness"


HARNESS_DIR = _resolve_harness_dir()
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

ROOT_MARKERS = (".harness/config.toml", "harness.toml", ".git")
RUNTIME_MISSING = "harness runtime not found (scripts/harness/check_secrets.py)"
ALLOW_MARKER = "dabs-sanity: allow"
YAML_SUFFIXES = frozenset({".yml", ".yaml"})
IGNORE_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "build",
        "dist",
        "raw",
        "docs",
        "tests",
    }
)
ROOT_BUNDLE_NAMES = ("databricks.yml", "databricks.yaml")
BINARY_SNIFF_BYTES = 8192

BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-][1-9]?|[1-9][+-]?)?$")
KEY_VALUE_RE = re.compile(
    r"""^(?:(?P<qkey>"[^"]+"|'[^']+')\s*:\s*(?P<qval>.*)|(?P<key>[A-Za-z0-9_.*-]+)\s*:(?:\s+(?P<val>.*)|\s*))$"""
)
INT_RE = re.compile(r"^[+-]?\d+$")

# Secret detection patterns (Class 1 -- never suppressible, never echoed)
DAPI_TOKEN_RE = re.compile(r"\bdapi[0-9a-fA-F]{16,}\b")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----")
AUTH_HEADER_RE = re.compile(
    r"\bAuthorization\s*:\s*(?:Bearer|Basic)\s+(?P<tok>[^\s\"']+)",
    re.IGNORECASE,
)
SENSITIVE_KEY_RE = re.compile(
    r"^(?:[\w.-]*?(?:passw(?:or)?d|pwd|client_?secret|api_?key|apikey|"
    r"access_?key|secret(?:_?key)?|access_?token|refresh_?token|bearer_?token|"
    r"auth_?token|token|pat))$",
    re.IGNORECASE,
)
SAFE_TEMPLATE_RE = re.compile(
    r"^(?:\$\{[^}]+\}|\{" + r"\{[^}]+\}\}|<[^>]+>|\$[A-Z_][A-Z0-9_]*|env:[A-Za-z0-9_.:/-]+)$"
)
SAFE_LITERAL_PLACEHOLDERS = frozenset(
    {"", "null", "~", "none", "true", "false", "changeme", "placeholder", "redacted"}
)
DBFS_RE = re.compile(r"\bdbfs:/", re.IGNORECASE)
PKG_SPLIT_RE = re.compile(r"[\s=<>!~\[;@]")
PYTHON_TASK_KEYS = frozenset({"spark_python_task", "python_wheel_task"})
COMPUTE_REF_KEYS = frozenset({"environment_key", "job_cluster_key", "existing_cluster_id"})


@dataclass(slots=True)
class _EnvBlock:
    start_line: int
    allow: bool = False
    has_version_key: bool = False
    version_empty: bool = False
    version_line: int = 0


@dataclass(slots=True)
class _TaskBlock:
    start_line: int
    allow: bool = False
    is_python_task: bool = False
    has_compute: bool = False


@dataclass(slots=True)
class _ClusterBlock:
    start_line: int
    allow: bool = False
    has_policy_id: bool = False
    autotermination_seen: bool = False
    autotermination_raw: str = ""
    autotermination_line: int = 0
    autotermination_allow: bool = False


def _empty_int_list() -> list[int]:
    return []


@dataclass(slots=True)
class _JobBlock:
    start_line: int
    has_serverless_policy: bool = False
    pending_clusters_without_policy: list[int] = field(default_factory=_empty_int_list)


@dataclass(slots=True)
class _StackFrame:
    indent: int
    key: str
    is_seq_item: bool
    env_block: _EnvBlock | None = None
    task_block: _TaskBlock | None = None
    cluster_block: _ClusterBlock | None = None
    job_block: _JobBlock | None = None


def _runtime_found() -> bool:
    try:
        importlib.import_module("check_secrets")
    except ImportError:
        return False
    return True


def find_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if any((candidate / marker).exists() for marker in ROOT_MARKERS):
            return candidate
    return current


def _split_yaml_comment(raw_line: str) -> tuple[str, bool]:
    in_single = False
    in_double = False
    escaped = False
    length = len(raw_line)
    idx = 0
    while idx < length:
        ch = raw_line[idx]
        if in_single:
            if ch == "'":
                if idx + 1 < length and raw_line[idx + 1] == "'":
                    idx += 2
                    continue
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "#" and (idx == 0 or raw_line[idx - 1].isspace()):
                comment_part = raw_line[idx:]
                return raw_line[:idx].rstrip(), (ALLOW_MARKER in comment_part)
        idx += 1
    return raw_line.rstrip(), False


def _unquote_scalar(raw: str) -> str:
    stripped = raw.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ("'", '"'):
        inner = stripped[1:-1]
        if stripped[0] == "'":
            return inner.replace("''", "'")
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return stripped


def _parse_key_value(text: str) -> tuple[str, str] | None:
    match = KEY_VALUE_RE.match(text)
    if match is None:
        return None
    if match.group("qkey") is not None:
        key = _unquote_scalar(match.group("qkey"))
        val = (match.group("qval") or "").strip()
        return key, val
    key = match.group("key")
    val = (match.group("val") or "").strip()
    return key, val


def _is_safe_secret_value(raw_val: str) -> bool:
    unquoted = _unquote_scalar(raw_val).strip()
    lowered = unquoted.lower()
    if lowered in SAFE_LITERAL_PLACEHOLDERS:
        return True
    if SAFE_TEMPLATE_RE.match(unquoted):
        return True
    return lowered.startswith("secrets/") or set(unquoted) == {"*"}


def _is_sensitive_assignment_key(key: str, parent_key: str | None) -> bool:
    if SENSITIVE_KEY_RE.match(key):
        return True
    return key == "default" and parent_key is not None and bool(SENSITIVE_KEY_RE.match(parent_key))


def _literal_secret_message(key: str) -> str:
    return (
        f"Literal credential value for '{key}' detected; parameterize via "
        "${var.*} or a secret scope (cannot be suppressed with dabs-sanity: allow)."
    )


def _split_flow_items(inner: str) -> list[str]:
    items: list[str] = []
    start = 0
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    idx = 0
    length = len(inner)
    while idx < length:
        ch = inner[idx]
        if in_single:
            if ch == "'":
                if idx + 1 < length and inner[idx + 1] == "'":
                    idx += 2
                    continue
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
            elif ch == "," and depth == 0:
                part = inner[start:idx].strip()
                if part:
                    items.append(part)
                start = idx + 1
        idx += 1
    tail = inner[start:].strip()
    if tail:
        items.append(tail)
    return items


def _split_flow_pair(entry: str) -> tuple[str, str] | None:
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    idx = 0
    length = len(entry)
    while idx < length:
        ch = entry[idx]
        if in_single:
            if ch == "'":
                if idx + 1 < length and entry[idx + 1] == "'":
                    idx += 2
                    continue
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
            elif ch == ":" and depth == 0:
                raw_k = entry[:idx].strip()
                raw_v = entry[idx + 1 :].strip()
                if not raw_k:
                    return None
                return _unquote_scalar(raw_k), raw_v
        idx += 1
    return None


def _inspect_flow_collection(
    raw_val: str,
    parent_key: str,
    *,
    inherited_sensitive: bool,
) -> str | None:
    stripped = raw_val.strip()
    if not stripped:
        return None
    if SAFE_TEMPLATE_RE.match(_unquote_scalar(stripped).strip()) is not None:
        return None

    if stripped.startswith("[") and stripped.endswith("]"):
        for item in _split_flow_items(stripped[1:-1]):
            if (item.startswith("[") and item.endswith("]")) or (
                item.startswith("{") and item.endswith("}")
            ):
                nested = _inspect_flow_collection(
                    item, parent_key, inherited_sensitive=inherited_sensitive
                )
                if nested is not None:
                    return nested
            elif inherited_sensitive and not _is_safe_secret_value(item):
                return _literal_secret_message(parent_key)
        return None

    if stripped.startswith("{") and stripped.endswith("}"):
        inner = stripped[1:-1].strip()
        if not inner:
            return None
        for entry in _split_flow_items(inner):
            pair = _split_flow_pair(entry)
            if pair is None:
                if inherited_sensitive and not _is_safe_secret_value(entry):
                    return _literal_secret_message(parent_key)
                continue
            sub_key, sub_val = pair
            sub_sensitive = _is_sensitive_assignment_key(sub_key, parent_key) or (
                inherited_sensitive and sub_key.lower() not in ("description", "type", "lookup")
            )
            if (sub_val.startswith("[") and sub_val.endswith("]")) or (
                sub_val.startswith("{") and sub_val.endswith("}")
            ):
                nested = _inspect_flow_collection(
                    sub_val, sub_key, inherited_sensitive=sub_sensitive
                )
                if nested is not None:
                    return nested
            elif sub_sensitive and sub_val and not _is_safe_secret_value(sub_val):
                return _literal_secret_message(sub_key)
        return None

    return None


def _detect_line_secret(
    code_part: str,
    key: str | None,
    raw_val: str | None,
    parent_key: str | None,
) -> str | None:
    if DAPI_TOKEN_RE.search(code_part):
        return (
            "Literal Databricks token detected; use ${var.*} or a secret scope "
            "(cannot be suppressed with dabs-sanity: allow)."
        )
    if PRIVATE_KEY_RE.search(code_part):
        return (
            "Literal private key header detected; load keys from a secret scope "
            "(cannot be suppressed with dabs-sanity: allow)."
        )
    auth_match = AUTH_HEADER_RE.search(code_part)
    if auth_match is not None and not _is_safe_secret_value(auth_match.group("tok")):
        return (
            "Literal Authorization credential detected; use ${var.*} or a secret scope "
            "(cannot be suppressed with dabs-sanity: allow)."
        )
    if key is not None and raw_val is not None:
        is_sensitive = _is_sensitive_assignment_key(key, parent_key)
        if (raw_val.startswith("[") and raw_val.endswith("]")) or (
            raw_val.startswith("{") and raw_val.endswith("}")
        ):
            return _inspect_flow_collection(raw_val, key, inherited_sensitive=is_sensitive)
        if (
            is_sensitive
            and raw_val
            and not raw_val.startswith(("[", "{", "|", ">"))
            and not _is_safe_secret_value(raw_val)
        ):
            return _literal_secret_message(key)
    return None


def _is_pyspark_dep(raw_item: str) -> bool:
    unquoted = _unquote_scalar(raw_item).strip()
    if not unquoted:
        return False
    pkg_name = PKG_SPLIT_RE.split(unquoted, maxsplit=1)[0].strip().lower()
    return pkg_name == "pyspark"


def _parse_inline_list(raw_val: str) -> list[str]:
    stripped = raw_val.strip()
    if not (stripped.startswith("[") and stripped.endswith("]")):
        return []
    inner = stripped[1:-1].strip()
    if not inner:
        return []
    return [part.strip() for part in inner.split(",") if part.strip()]


def _active_env(stack: list[_StackFrame]) -> _EnvBlock | None:
    for frame in reversed(stack):
        if frame.env_block is not None:
            return frame.env_block
    return None


def _active_task(stack: list[_StackFrame]) -> _TaskBlock | None:
    for frame in reversed(stack):
        if frame.task_block is not None:
            return frame.task_block
    return None


def _active_cluster(stack: list[_StackFrame]) -> _ClusterBlock | None:
    for frame in reversed(stack):
        if frame.cluster_block is not None:
            return frame.cluster_block
    return None


def _active_job(stack: list[_StackFrame]) -> _JobBlock | None:
    for frame in reversed(stack):
        if frame.job_block is not None:
            return frame.job_block
    return None


def _finalize_frame(
    frame: _StackFrame,
    stack: list[_StackFrame],
    findings: list[tuple[int, str]],
    max_autotermination_minutes: int,
) -> None:
    if frame.cluster_block is not None:
        cluster = frame.cluster_block
        if not cluster.allow:
            if cluster.autotermination_seen:
                if not cluster.autotermination_allow:
                    unquoted = _unquote_scalar(cluster.autotermination_raw).strip()
                    valid_int = False
                    if INT_RE.match(unquoted):
                        val = int(unquoted)
                        valid_int = 1 <= val <= max_autotermination_minutes
                    if not valid_int:
                        findings.append(
                            (
                                cluster.autotermination_line,
                                "Cluster 'autotermination_minutes' must be an integer between "
                                f"1 and {max_autotermination_minutes}.",
                            )
                        )
            elif not cluster.has_policy_id:
                parent_job = _active_job(stack)
                if parent_job is not None:
                    parent_job.pending_clusters_without_policy.append(cluster.start_line)
                else:
                    findings.append(
                        (
                            cluster.start_line,
                            "Cluster definition must set 'autotermination_minutes' "
                            f"(1..{max_autotermination_minutes}) or a governed 'policy_id'.",
                        )
                    )

    if frame.task_block is not None:
        task = frame.task_block
        if task.is_python_task and not task.has_compute and not task.allow:
            findings.append(
                (
                    task.start_line,
                    "Python task ('spark_python_task' / 'python_wheel_task') must declare "
                    "'environment_key' or a cluster ('job_cluster_key', 'new_cluster', "
                    "'existing_cluster_id').",
                )
            )

    if frame.env_block is not None:
        env = frame.env_block
        if not env.allow:
            if not env.has_version_key:
                findings.append(
                    (
                        env.start_line,
                        "Serverless environment must fix a non-empty 'environment_version'.",
                    )
                )
            elif env.version_empty:
                findings.append(
                    (
                        env.version_line,
                        "Serverless environment 'environment_version' must not be empty.",
                    )
                )

    if frame.job_block is not None:
        job = frame.job_block
        if not job.has_serverless_policy:
            for cluster_line in job.pending_clusters_without_policy:
                findings.append(
                    (
                        cluster_line,
                        "Cluster definition must set 'autotermination_minutes' "
                        f"(1..{max_autotermination_minutes}) or a governed 'policy_id'.",
                    )
                )


def _pop_stack(
    stack: list[_StackFrame],
    target_indent: int,
    *,
    is_seq_item: bool,
    findings: list[tuple[int, str]],
    max_autotermination_minutes: int,
) -> None:
    while stack:
        top = stack[-1]
        if is_seq_item:
            if top.indent < target_indent or (top.indent == target_indent and not top.is_seq_item):
                break
        elif top.indent < target_indent:
            break
        popped = stack.pop()
        _finalize_frame(popped, stack, findings, max_autotermination_minutes)


def check_yaml_text(
    text: str,
    filename: str,
    *,
    max_autotermination_minutes: int = 60,
) -> list[tuple[int, str]]:
    """Inspect DABs YAML content and return sorted `(line_no, message)` violations."""
    del filename
    if max_autotermination_minutes <= 0:
        raise ValueError("max_autotermination_minutes must be a positive integer")

    findings: list[tuple[int, str]] = []
    stack: list[_StackFrame] = []
    block_scalar_indent: int | None = None
    block_scalar_sensitive_key: str | None = None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if block_scalar_indent is not None:
            raw_stripped = raw_line.strip()
            if not raw_stripped:
                continue
            raw_indent = len(raw_line) - len(raw_line.lstrip(" "))
            if raw_indent > block_scalar_indent:
                secret_msg = _detect_line_secret(raw_line, None, None, None)
                if secret_msg is not None:
                    findings.append((line_no, secret_msg))
                elif block_scalar_sensitive_key is not None and not _is_safe_secret_value(
                    raw_stripped
                ):
                    findings.append((line_no, _literal_secret_message(block_scalar_sensitive_key)))
                code_part, has_allow = _split_yaml_comment(raw_line)
                if DBFS_RE.search(code_part) and not has_allow:
                    findings.append(
                        (
                            line_no,
                            "Legacy 'dbfs:/' path is forbidden; use Unity Catalog "
                            "'/Volumes/...' or '/Workspace/...' paths.",
                        )
                    )
                continue
            block_scalar_indent = None
            block_scalar_sensitive_key = None

        code_part, has_allow = _split_yaml_comment(raw_line)
        stripped = code_part.strip()
        if not stripped:
            continue

        indent = len(code_part) - len(code_part.lstrip(" "))

        if stripped == "---" or stripped == "...":
            _pop_stack(
                stack,
                0,
                is_seq_item=False,
                findings=findings,
                max_autotermination_minutes=max_autotermination_minutes,
            )
            continue

        if stripped == "-" or stripped.startswith("- "):
            _pop_stack(
                stack,
                indent,
                is_seq_item=True,
                findings=findings,
                max_autotermination_minutes=max_autotermination_minutes,
            )
            parent_key = stack[-1].key if stack else ""
            item_rest = stripped[1:].lstrip(" ")
            item_indent = indent + (len(stripped) - len(item_rest))

            env_blk = (
                _EnvBlock(start_line=line_no, allow=has_allow)
                if parent_key == "environments"
                else None
            )
            task_blk = (
                _TaskBlock(start_line=line_no, allow=has_allow) if parent_key == "tasks" else None
            )
            seq_key = f"{parent_key}[]" if parent_key else "[]"
            stack.append(
                _StackFrame(
                    indent=indent,
                    key=seq_key,
                    is_seq_item=True,
                    env_block=env_blk,
                    task_block=task_blk,
                )
            )

            kv = _parse_key_value(item_rest) if item_rest else None
            if kv is None:
                secret_msg = _detect_line_secret(code_part, None, None, None)
                if secret_msg is None and item_rest:
                    parent_is_sensitive = bool(SENSITIVE_KEY_RE.match(parent_key))
                    if (item_rest.startswith("[") and item_rest.endswith("]")) or (
                        item_rest.startswith("{") and item_rest.endswith("}")
                    ):
                        secret_msg = _inspect_flow_collection(
                            item_rest,
                            parent_key or "[]",
                            inherited_sensitive=parent_is_sensitive,
                        )
                    elif (
                        parent_is_sensitive
                        and not item_rest.startswith(("|", ">"))
                        and not _is_safe_secret_value(item_rest)
                    ):
                        secret_msg = _literal_secret_message(parent_key)
                if secret_msg is not None:
                    findings.append((line_no, secret_msg))
                if (
                    parent_key == "dependencies"
                    and _active_env(stack) is not None
                    and _is_pyspark_dep(item_rest)
                    and not has_allow
                ):
                    findings.append(
                        (
                            line_no,
                            "Do not declare 'pyspark' in Serverless environment dependencies; "
                            "Databricks Serverless provides the managed Spark runtime.",
                        )
                    )
                if DBFS_RE.search(code_part) and not has_allow:
                    findings.append(
                        (
                            line_no,
                            "Legacy 'dbfs:/' path is forbidden; use Unity Catalog "
                            "'/Volumes/...' or '/Workspace/...' paths.",
                        )
                    )
                continue

            key, raw_val = kv
            eff_indent = item_indent
            inline_parent_key = seq_key
        else:
            _pop_stack(
                stack,
                indent,
                is_seq_item=False,
                findings=findings,
                max_autotermination_minutes=max_autotermination_minutes,
            )
            inline_parent_key = stack[-1].key if stack else ""
            kv = _parse_key_value(stripped)
            if kv is None:
                secret_msg = _detect_line_secret(code_part, None, None, None)
                if secret_msg is not None:
                    findings.append((line_no, secret_msg))
                if DBFS_RE.search(code_part) and not has_allow:
                    findings.append(
                        (
                            line_no,
                            "Legacy 'dbfs:/' path is forbidden; use Unity Catalog "
                            "'/Volumes/...' or '/Workspace/...' paths.",
                        )
                    )
                continue
            key, raw_val = kv
            eff_indent = indent

        # Class 1: literal secrets/tokens (always evaluated, never suppressed by allow)
        secret_msg = _detect_line_secret(code_part, key, raw_val, inline_parent_key)
        if secret_msg is not None:
            findings.append((line_no, secret_msg))

        # Class 5: dbfs:/ paths
        if DBFS_RE.search(code_part) and not has_allow:
            findings.append(
                (
                    line_no,
                    "Legacy 'dbfs:/' path is forbidden; use Unity Catalog "
                    "'/Volumes/...' or '/Workspace/...' paths.",
                )
            )

        # Class 6: initial_manage_principal: users
        if (
            key == "initial_manage_principal"
            and _unquote_scalar(raw_val).lower() == "users"
            and not has_allow
        ):
            findings.append(
                (
                    line_no,
                    "Avoid 'initial_manage_principal: users'; grant least-privilege access "
                    "to a specific group or Service Principal.",
                )
            )

        # Class 8: continuous: true (FinOps)
        if key == "continuous" and _unquote_scalar(raw_val).lower() == "true" and not has_allow:
            findings.append(
                (
                    line_no,
                    "Avoid 'continuous: true' (24x7 compute cost); prefer "
                    "'.trigger(availableNow=True)' / 'Trigger.AvailableNow()' or scheduled "
                    "micro-batch when SLA allows.",
                )
            )

        # Active context updates
        cur_env = _active_env(stack)
        if cur_env is not None:
            if key == "environment_version":
                cur_env.has_version_key = True
                cur_env.version_line = line_no
                unq_ver = _unquote_scalar(raw_val).strip()
                cur_env.version_empty = (not unq_ver) or (unq_ver.lower() in ("null", "~", "none"))
                if has_allow:
                    cur_env.allow = True
            elif key == "dependencies" and raw_val.startswith("[") and not has_allow:
                for item in _parse_inline_list(raw_val):
                    if _is_pyspark_dep(item):
                        findings.append(
                            (
                                line_no,
                                "Do not declare 'pyspark' in Serverless environment "
                                "dependencies; Databricks Serverless provides the managed "
                                "Spark runtime.",
                            )
                        )

        cur_task = _active_task(stack)
        if cur_task is not None and inline_parent_key == "tasks[]":
            if key in PYTHON_TASK_KEYS:
                cur_task.is_python_task = True
                if has_allow:
                    cur_task.allow = True
            elif key in COMPUTE_REF_KEYS:
                unq_ref = _unquote_scalar(raw_val).strip()
                if unq_ref and unq_ref.lower() not in ("null", "~", "none"):
                    cur_task.has_compute = True
            elif key == "new_cluster":
                cur_task.has_compute = True

        cur_cluster = _active_cluster(stack)
        if cur_cluster is not None:
            if key == "autotermination_minutes":
                cur_cluster.autotermination_seen = True
                cur_cluster.autotermination_raw = raw_val
                cur_cluster.autotermination_line = line_no
                cur_cluster.autotermination_allow = has_allow
            elif key == "policy_id":
                unq_pol = _unquote_scalar(raw_val).strip()
                if unq_pol and unq_pol.lower() not in ("null", "~", "none"):
                    cur_cluster.has_policy_id = True
        elif key == "policy_id" and inline_parent_key == "serverless_compute":
            cur_job = _active_job(stack)
            unq_pol = _unquote_scalar(raw_val).strip()
            if cur_job is not None and unq_pol and unq_pol.lower() not in ("null", "~", "none"):
                cur_job.has_serverless_policy = True

        # Handle block scalar or nested mapping frame
        if raw_val and BLOCK_SCALAR_RE.fullmatch(raw_val):
            block_scalar_indent = eff_indent
            block_scalar_sensitive_key = (
                key if _is_sensitive_assignment_key(key, inline_parent_key) else None
            )
            continue

        if key == "new_cluster" and raw_val == "{}":
            if not has_allow:
                findings.append(
                    (
                        line_no,
                        "Cluster definition must set 'autotermination_minutes' "
                        f"(1..{max_autotermination_minutes}) or a governed 'policy_id'.",
                    )
                )
            continue

        if not raw_val:
            cluster_blk = (
                _ClusterBlock(start_line=line_no, allow=has_allow) if key == "new_cluster" else None
            )
            job_blk = _JobBlock(start_line=line_no) if inline_parent_key == "jobs" else None
            stack.append(
                _StackFrame(
                    indent=eff_indent,
                    key=key,
                    is_seq_item=False,
                    cluster_block=cluster_blk,
                    job_block=job_blk,
                )
            )

    _pop_stack(
        stack,
        0,
        is_seq_item=False,
        findings=findings,
        max_autotermination_minutes=max_autotermination_minutes,
    )
    findings.sort(key=lambda item: (item[0], item[1]))
    return findings


def _display_rel(candidate: Path, root_resolved: Path) -> str:
    try:
        return candidate.relative_to(root_resolved).as_posix()
    except ValueError:
        return candidate.as_posix()


def _path_uses_symlink(candidate: Path, root_resolved: Path) -> bool:
    if candidate.is_symlink() or os.path.islink(candidate):
        return True
    if candidate.is_relative_to(root_resolved):
        cur = root_resolved
        for part in candidate.relative_to(root_resolved).parts:
            cur = cur / part
            if cur.is_symlink() or os.path.islink(cur):
                return True
    return False


def _validate_file_candidate(
    candidate: Path, root_resolved: Path
) -> tuple[Path | None, str | None]:
    rel_disp = _display_rel(candidate, root_resolved)
    uses_symlink = _path_uses_symlink(candidate, root_resolved)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        return None, f"{rel_disp}:1: unable to resolve target ({exc})"
    if not resolved.is_relative_to(root_resolved):
        if uses_symlink:
            return None, f"{rel_disp}:1: symlink escapes repository root"
        return None, f"{rel_disp}:1: target path is outside repository root"
    if not resolved.is_file():
        return None, f"{rel_disp}:1: target is not a regular file"
    return resolved, None


def _collect_targets(
    root_resolved: Path, paths: Iterable[Path] | None
) -> tuple[list[tuple[Path, str]], list[str]]:
    targets: list[tuple[Path, str]] = []
    errors: list[str] = []
    seen_resolved: set[Path] = set()

    def add_file(candidate: Path) -> None:
        resolved, err = _validate_file_candidate(candidate, root_resolved)
        if err is not None:
            errors.append(err)
            return
        assert resolved is not None
        if resolved in seen_resolved:
            return
        seen_resolved.add(resolved)
        targets.append((resolved, _display_rel(candidate, root_resolved)))

    def walk_yaml_dir(start_dir: Path) -> None:
        rel_disp = _display_rel(start_dir, root_resolved)
        uses_symlink = _path_uses_symlink(start_dir, root_resolved)
        try:
            resolved_dir = start_dir.resolve(strict=True)
        except OSError as exc:
            errors.append(f"{rel_disp}:1: unable to resolve directory ({exc})")
            return
        if not resolved_dir.is_relative_to(root_resolved):
            if uses_symlink:
                errors.append(f"{rel_disp}:1: symlink escapes repository root")
            else:
                errors.append(f"{rel_disp}:1: directory path is outside repository root")
            return
        if not resolved_dir.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(start_dir, followlinks=False):
            base = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname in IGNORE_DIRS:
                    continue
                dpath = base / dname
                if dpath.is_symlink():
                    try:
                        dresolved = dpath.resolve(strict=True)
                    except OSError as exc:
                        errors.append(f"{_display_rel(dpath, root_resolved)}:1: {exc}")
                        continue
                    if not dresolved.is_relative_to(root_resolved):
                        errors.append(
                            f"{_display_rel(dpath, root_resolved)}:1: "
                            "symlink escapes repository root"
                        )
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs
            for fname in sorted(filenames):
                fpath = base / fname
                if fpath.suffix.lower() in YAML_SUFFIXES:
                    add_file(fpath)

    if paths:
        for raw_item in paths:
            candidate = raw_item if raw_item.is_absolute() else (root_resolved / raw_item)
            if candidate.is_symlink():
                try:
                    resolved = candidate.resolve(strict=True)
                except OSError as exc:
                    errors.append(f"{_display_rel(candidate, root_resolved)}:1: {exc}")
                    continue
                if not resolved.is_relative_to(root_resolved):
                    errors.append(
                        f"{_display_rel(candidate, root_resolved)}:1: "
                        "symlink escapes repository root"
                    )
                    continue
                if resolved.is_dir():
                    walk_yaml_dir(candidate)
                else:
                    add_file(candidate)
            elif candidate.is_dir():
                walk_yaml_dir(candidate)
            else:
                add_file(candidate)
        return targets, errors

    for bundle_name in ROOT_BUNDLE_NAMES:
        bundle_path = root_resolved / bundle_name
        if bundle_path.is_symlink() or bundle_path.exists():
            add_file(bundle_path)

    resources_dir = root_resolved / "resources"
    if resources_dir.is_symlink() or resources_dir.exists():
        walk_yaml_dir(resources_dir)

    return targets, errors


def check_paths(
    root: Path,
    paths: Iterable[Path] | None = None,
    *,
    max_autotermination_minutes: int = 60,
) -> list[str]:
    """Validate DABs YAML files under `root` and return `file:line: message` errors."""
    if max_autotermination_minutes <= 0:
        raise ValueError("max_autotermination_minutes must be a positive integer")

    try:
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        return [f"{root.as_posix()}:1: unable to resolve root directory ({exc})"]
    if not root_resolved.is_dir():
        return [f"{root.as_posix()}:1: root path is not a directory"]

    targets, messages = _collect_targets(root_resolved, paths)
    for resolved_path, rel_path in targets:
        try:
            data = resolved_path.read_bytes()
        except OSError as exc:
            messages.append(f"{rel_path}:1: unable to read file ({exc})")
            continue
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            messages.append(f"{rel_path}:1: binary content is not valid YAML")
            continue
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.append(f"{rel_path}:1: invalid UTF-8 encoding")
            continue
        for line_no, reason in check_yaml_text(
            text,
            rel_path,
            max_autotermination_minutes=max_autotermination_minutes,
        ):
            messages.append(f"{rel_path}:{line_no}: {reason}")
    return messages


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static offline sanity check for Databricks Asset Bundles (DABs)."
    )
    parser.add_argument("paths", nargs="*", type=Path, help="Target YAML files or directories.")
    parser.add_argument("--root", type=Path, default=None, help="Project root directory.")
    parser.add_argument(
        "--max-autotermination-minutes",
        type=int,
        default=60,
        help="Maximum allowed cluster autotermination_minutes (default: 60).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.max_autotermination_minutes <= 0:
        print(
            "--max-autotermination-minutes must be a positive integer (>= 1).",
            file=sys.stderr,
        )
        return 1
    if not _runtime_found():
        print(RUNTIME_MISSING, file=sys.stderr)
        return 1

    root = find_root(args.root)
    violations = check_paths(
        root,
        args.paths or None,
        max_autotermination_minutes=args.max_autotermination_minutes,
    )
    if violations:
        for item in violations:
            print(item, file=sys.stderr)
        return 1
    print("DABS SANITY CHECK PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
