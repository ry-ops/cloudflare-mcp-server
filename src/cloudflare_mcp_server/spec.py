"""The Cloudflare OpenAPI spec: loading, search, path matching and readable schemas.

The spec ships with the package (data/openapi.json.gz, refreshed weekly from
cloudflare/api-schemas by scripts/build_spec.py). CLOUDFLARE_SPEC_PATH points at another copy.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

BUNDLED = Path(__file__).parent / "data" / "openapi.json.gz"
METHODS = ("get", "post", "put", "patch", "delete")
PLANS = ("free", "pro", "business", "enterprise")

_WORD = re.compile(r"[a-z0-9]+")
_PARAM = re.compile(r"{([^}]+)}")
_STOP = frozenset(
    "a an and the of for to in on by with from my me i is are what how do does can list get all".split()
)


def tokens(text: str) -> list[str]:
    """Lowercase words, split on anything else, with a light plural strip (workers -> worker)."""
    out = []
    for w in _WORD.findall((text or "").lower()):
        if w in _STOP:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


@dataclass
class Operation:
    method: str
    path: str
    raw: dict[str, Any]
    path_params: list[dict[str, Any]] = field(default_factory=list)
    regex: re.Pattern[str] | None = None

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def operation_id(self) -> str | None:
        return self.raw.get("operationId")

    @property
    def summary(self) -> str:
        return self.raw.get("summary") or ""

    @property
    def deprecated(self) -> bool:
        return bool(self.raw.get("deprecated"))

    @property
    def permissions(self) -> list[str]:
        return list(self.raw.get("x-api-token-group") or [])

    @property
    def plans(self) -> str | None:
        avail = self.raw.get("x-cfPlanAvailability")
        if not isinstance(avail, dict):
            return None
        on = [p for p in PLANS if avail.get(p)]
        if len(on) == len(PLANS):
            return "all plans"
        return ", ".join(on) if on else "not on any self-serve plan"

    @property
    def product(self) -> str:
        parts = [p for p in self.path.split("/") if p and not p.startswith("{")]
        if parts and parts[0] in ("accounts", "zones") and len(parts) > 1:
            return parts[1]
        return parts[0] if parts else ""

    @property
    def scope(self) -> str:
        first = self.path.split("/")[1] if "/" in self.path else ""
        if first == "accounts":
            return "account"
        if first == "zones":
            return "zone"
        if first == "user":
            return "user"
        if first.startswith("{"):
            return "account_or_zone"
        return first or "other"

    def brief(self, max_permissions: int = 4) -> dict[str, Any]:
        out: dict[str, Any] = {"method": self.method, "path": self.path, "summary": self.summary}
        if self.operation_id:
            out["operation_id"] = self.operation_id
        perms = self.permissions
        if perms:
            out["permissions"] = perms[:max_permissions] + (
                [f"... {len(perms) - max_permissions} more"] if len(perms) > max_permissions else []
            )
        if self.plans and self.plans != "all plans":
            out["plans"] = self.plans
        if self.deprecated:
            out["deprecated"] = True
        return out


def _compile(path: str) -> re.Pattern[str]:
    pattern = ""
    pos = 0
    for m in _PARAM.finditer(path):
        pattern += re.escape(path[pos : m.start()]) + "[^/]+"
        pos = m.end()
    pattern += re.escape(path[pos:])
    return re.compile(f"^{pattern}/?$")


class Spec:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc
        self.operations: list[Operation] = []
        for path, item in (doc.get("paths") or {}).items():
            shared = item.get("parameters") or []
            for method in METHODS:
                raw = item.get(method)
                if isinstance(raw, dict):
                    self.operations.append(
                        Operation(method.upper(), path, raw, path_params=shared, regex=_compile(path))
                    )
        self.by_id = {op.operation_id: op for op in self.operations if op.operation_id}
        self.by_key = {op.key: op for op in self.operations}
        self._build_index()

    # --- search ---

    def _build_index(self) -> None:
        self._docs: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for op in self.operations:
            words: Counter[str] = Counter()
            segments = " ".join(p for p in op.path.split("/") if not p.startswith("{"))
            for text, weight in (
                (segments, 3),
                (op.summary, 3),
                (op.operation_id or "", 2),
                (" ".join(op.raw.get("tags") or []), 2),
                ((op.raw.get("description") or "")[:400], 1),
                (self._path_enums(op), 1),
            ):
                for t in tokens(text):
                    words[t] += weight
            self._docs.append(words)
            df.update(words.keys())
        n = len(self.operations) or 1
        self._phrases = [op.path.lower() for op in self.operations]
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._avg_len = sum(sum(d.values()) for d in self._docs) / n

    def search(
        self,
        query: str,
        *,
        method: str | None = None,
        product: str | None = None,
        scope: str | None = None,
        include_deprecated: bool = False,
        limit: int = 10,
    ) -> list[Operation]:
        q = tokens(query)
        if not q:
            return []
        k1, b = 1.2, 0.75
        raw_words = _WORD.findall(query.lower())
        phrase = ["_".join(raw_words), "-".join(raw_words)] if len(raw_words) > 1 else []
        scored = []
        for op, words in zip(self.operations, self._docs, strict=True):
            if method and op.method != method.upper():
                continue
            if product and op.product != product.lower():
                continue
            if scope and op.scope != scope.lower():
                continue
            if op.deprecated and not include_deprecated:
                continue
            length = sum(words.values())
            score = 0.0
            for t in q:
                tf = words.get(t, 0)
                if tf:
                    score += self._idf[t] * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self._avg_len))
            if score > 0:
                # Nudges: every query word present; the words as a path segment (purge_cache);
                # and shorter, more general paths.
                if all(words.get(t) for t in q):
                    score *= 1.5
                if phrase and any(p in op.path.lower() for p in phrase):
                    score *= 1.5
                score *= 1 + 0.3 / max(1, op.path.count("/"))
                scored.append((score, op))
        scored.sort(key=lambda s: -s[0])
        return [op for _, op in scored[:limit]]

    def _path_enums(self, op: Operation) -> str:
        """Allowed values of path parameters, e.g. zone setting IDs like min_tls_version."""
        words = []
        for p in [*op.path_params, *(op.raw.get("parameters") or [])]:
            p = self.resolve(p)
            if isinstance(p, dict) and p.get("in") == "path":
                schema = self.resolve(p.get("schema") or {})
                words.extend(str(v) for v in (schema.get("enum") or [])[:200])
        return " ".join(words)

    def products(self) -> Counter[str]:
        return Counter(op.product for op in self.operations)

    # --- lookup ---

    def find(self, method: str, path: str) -> Operation | None:
        """The operation for a concrete path (IDs filled in) or a template path."""
        method = method.upper()
        exact = self.by_key.get(f"{method} {path}")
        if exact:
            return exact
        matches = [op for op in self.operations if op.method == method and op.regex and op.regex.match(path)]
        if not matches:
            return None
        # Prefer the template with the most literal text, e.g. /zones/{id}/dns_records/export
        # over /zones/{id}/dns_records/{record_id}.
        return max(matches, key=lambda op: len(_PARAM.sub("", op.path)))

    # --- describing ---

    def resolve(self, node: Any) -> Any:
        seen = 0
        while isinstance(node, dict) and "$ref" in node and seen < 20:
            target: Any = self.doc
            for part in node["$ref"].lstrip("#/").split("/"):
                target = target.get(part, {}) if isinstance(target, dict) else {}
            node = target
            seen += 1
        return node

    def parameters(self, op: Operation) -> list[dict[str, Any]]:
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for p in [*op.path_params, *(op.raw.get("parameters") or [])]:
            p = self.resolve(p)
            if isinstance(p, dict) and p.get("name"):
                merged[(p.get("in", ""), p["name"])] = p
        out = []
        for p in merged.values():
            schema = self.resolve(p.get("schema") or {})
            entry: dict[str, Any] = {"name": p["name"], "in": p.get("in")}
            if p.get("required"):
                entry["required"] = True
            entry.update(_type_of(schema))
            desc = p.get("description") or schema.get("description")
            if desc:
                entry["description"] = _short(desc, 200)
            out.append(entry)
        return out

    def render(self, schema: Any, *, depth: int = 6, budget: int = 12000) -> Any:
        """A readable copy of a schema: refs resolved, allOf merged, examples and x- keys dropped."""
        state = {"left": budget}
        return self._render(schema, depth, state, ())

    def _render(self, node: Any, depth: int, state: dict[str, int], stack: tuple[str, ...]) -> Any:
        if state["left"] <= 0:
            return "…"
        if isinstance(node, dict) and "$ref" in node:
            ref = node["$ref"]
            if ref in stack:
                return f"(recursive: {ref.rsplit('/', 1)[-1]})"
            stack = (*stack, ref)
            node = self.resolve(node)
        if not isinstance(node, dict):
            return node
        if "allOf" in node:
            merged: dict[str, Any] = {k: v for k, v in node.items() if k != "allOf"}
            props: dict[str, Any] = {}
            required: list[str] = []
            for part in node["allOf"]:
                part = self.resolve(part)
                if not isinstance(part, dict):
                    continue
                props.update(part.get("properties") or {})
                required.extend(part.get("required") or [])
                for k in ("type", "description", "enum", "items"):
                    if k in part and k not in merged:
                        merged[k] = part[k]
            if props:
                merged["properties"] = {**props, **(merged.get("properties") or {})}
                merged.setdefault("type", "object")
            if required:
                merged["required"] = sorted(set(required) | set(merged.get("required") or []))
            node = merged
        out: dict[str, Any] = {}
        for key in (
            "type",
            "format",
            "enum",
            "default",
            "minimum",
            "maximum",
            "maxLength",
            "required",
            "nullable",
        ):
            if key in node:
                value = node[key]
                if key == "enum" and isinstance(value, list) and len(value) > 25:
                    value = [*value[:25], f"... {len(value) - 25} more"]
                out[key] = value
        if node.get("description"):
            out["description"] = _short(node["description"], 160)
        if node.get("deprecated"):
            out["deprecated"] = True
        if node.get("readOnly"):
            out["readOnly"] = True
        state["left"] -= len(json.dumps(out, default=str))
        if depth <= 0:
            if "properties" in node:
                out["properties"] = sorted(node["properties"])
            return out
        for key in ("oneOf", "anyOf"):
            if key in node:
                options = node[key][:8]
                out[key] = [self._render(o, depth - 1, state, stack) for o in options]
                if len(node[key]) > 8:
                    out[key].append(f"... {len(node[key]) - 8} more")
        if "properties" in node:
            out["properties"] = {}
            for name, sub in node["properties"].items():
                if state["left"] <= 0:
                    out["properties"][name] = "…"
                    continue
                rendered = self._render(sub, depth - 1, state, stack)
                if isinstance(rendered, dict) and rendered.get("readOnly"):
                    continue  # the API sets these; they don't belong in a request
                out["properties"][name] = rendered
        if "items" in node:
            out["items"] = self._render(node["items"], depth - 1, state, stack)
        extra = node.get("additionalProperties")
        if isinstance(extra, dict):
            out["additionalProperties"] = self._render(extra, depth - 1, state, stack)
        return out

    def describe(self, op: Operation, *, budget: int = 12000) -> dict[str, Any]:
        raw = op.raw
        out = op.brief(max_permissions=50)
        if raw.get("description") and raw.get("description") != op.summary:
            out["description"] = _short(raw["description"], 1500)
        out["product"] = op.product
        out["parameters"] = self.parameters(op)
        body = self.resolve(raw.get("requestBody") or {})
        if isinstance(body, dict) and body.get("content"):
            content = body["content"]
            out["request_body"] = {
                "required": bool(body.get("required")),
                "content_types": list(content),
            }
            first = content.get("application/json") or next(iter(content.values()))
            if isinstance(first, dict) and first.get("schema"):
                out["request_body"]["schema"] = self.render(first["schema"], budget=budget)
        result = self._result_schema(raw)
        if result is not None:
            out["response_result"] = self.render(result, depth=3, budget=max(budget // 3, 2000))
        out["call_with"] = _example_call(op, self.parameters(op), body)
        return out

    def _result_schema(self, raw: dict[str, Any]) -> Any:
        responses = raw.get("responses") or {}
        ok = next((responses[c] for c in ("200", "201", "202") if c in responses), None)
        ok = self.resolve(ok or {})
        content = (ok or {}).get("content") or {}
        schema = (content.get("application/json") or {}).get("schema")
        if not schema:
            return None
        rendered = self.render(schema, depth=2, budget=20000)
        props = rendered.get("properties") if isinstance(rendered, dict) else None
        if isinstance(props, dict) and "result" in props:
            # The envelope is always the same; show what is inside result.
            return self._find_result(schema)
        return schema

    def _find_result(self, schema: Any) -> Any:
        node = self.resolve(schema)
        if not isinstance(node, dict):
            return None
        if "result" in (node.get("properties") or {}):
            return node["properties"]["result"]
        for part in node.get("allOf") or []:
            found = self._find_result(part)
            if found is not None:
                return found
        return None


def _type_of(schema: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if schema.get("type"):
        out["type"] = schema["type"]
    if schema.get("enum"):
        out["enum"] = schema["enum"][:25]
    if "default" in schema:
        out["default"] = schema["default"]
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        item = schema["items"]
        if item.get("enum"):
            out["items_enum"] = item["enum"][:25]
    return out


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _example_call(op: Operation, params: list[dict[str, Any]], body: Any) -> dict[str, Any]:
    call: dict[str, Any] = {"tool": "cf_api_request", "method": op.method, "path": op.path}
    query = {p["name"]: f"<{p['name']}>" for p in params if p.get("in") == "query" and p.get("required")}
    if query:
        call["query"] = query
    if isinstance(body, dict) and body.get("content"):
        call["body"] = "<see request_body.schema>"
    others = [m for m in _PARAM.findall(op.path) if m not in ("account_id", "zone_id")]
    if others:
        call["note"] = f"Replace {', '.join('{' + o + '}' for o in others)} in the path with real values."
    return call


@lru_cache(maxsize=4)
def _load(path: str) -> Spec:
    data = Path(path).read_bytes()
    if path.endswith(".gz"):
        data = gzip.decompress(data)
    return Spec(json.loads(data))


def load() -> Spec:
    """The spec, parsed once per process (about a second; the first API tool call pays it)."""
    return _load(os.environ.get("CLOUDFLARE_SPEC_PATH") or str(BUNDLED))
