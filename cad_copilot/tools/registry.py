"""Tool registry, argument validation and result formatting.

Tools are plain functions ``func(ctx, args) -> result`` registered with a JSON
schema. The registry validates (and leniently coerces) the model's arguments
before a tool runs - models from different providers make different small
mistakes (numbers as strings, a JSON-encoded array instead of an array, a
single value where a list is expected), and fixing those here keeps the
tools themselves simple.

Schemas are kept to the subset every provider understands: object / array /
string / number / integer / boolean, ``enum``, ``required``, ``items``,
``minimum`` / ``maximum`` - no unions and no free-form objects.
"""

from __future__ import annotations

import json
import textwrap
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from ..llm.types import ImageBlock, TextBlock, ToolCall, ToolResult, ToolSpec
from .units import quantity_text

MAX_RESULT_CHARS = 24000


class ToolError(Exception):
    """An expected failure, reported to the model as a tool error (no traceback)."""


class SchemaError(ToolError):
    pass


class Measured(float):
    """A number argument that was written with a unit ('0.25 in', '1/4 in', '6 mm', '30 deg'), converted to mm
    or degrees. Tools with a ``units`` option use the type to avoid converting it twice."""

    unit: str = ""

    def __new__(cls, value: float, unit: str = "") -> "Measured":
        obj = float.__new__(cls, value)
        obj.unit = unit
        return obj


@dataclass
class ToolOutput:
    """Rich tool result: text (or JSON-able data) plus optional images."""

    data: Any = None
    images: List[ImageBlock] = field(default_factory=list)


ToolFunc = Callable[["ToolContext", Dict[str, Any]], Union[str, Dict[str, Any], List[Any], ToolOutput, None]]


@dataclass
class Tool:
    name: str
    description: str
    parameters: Dict[str, Any]
    func: ToolFunc
    mutates: bool = False  # changes the document: run in an undo transaction
    risky: bool = False  # needs user approval unless auto-approved
    requires_gui: bool = False  # needs a 3D view the user looks at (FreeCAD GUI or the web app's viewer)
    category: str = "general"

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, compact_description(self.description), self.parameters)


def compact_description(text: str) -> str:
    """A description as sent to the model: without the indentation of the docstring it was written
    in (every request carries every tool's description, so the spaces add up)."""
    return "\n".join(line.strip() for line in (text or "").strip().splitlines())


class ToolContext:
    """Execution context handed to every tool.

    The base class runs tools directly; the FreeCAD context subclass adds
    document transactions, recompute and error checking.
    """

    gui_available = False

    def __init__(self) -> None:
        self.state: Dict[str, Any] = {}

    @property
    def view_available(self) -> bool:
        """Whether the user looks at a 3D view: the FreeCAD GUI, or the web app's viewer in a browser."""
        return bool(self.gui_available or self.state.get("browser_view"))

    def invoke(self, tool: Tool, args: Dict[str, Any]) -> Any:
        return tool.func(self, args)

    def run_command(self, tool: Tool, args: Dict[str, Any]) -> Any:
        """Run a tool the user started directly (a toolbar command), not the model."""
        return self.invoke(tool, args)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}

    # -- registration ----------------------------------------------------
    def add(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError("duplicate tool %r" % tool.name)
        _check_schema(tool.parameters, tool.name)
        tool.description = clean_description(tool.description)
        self._tools[tool.name] = tool
        return tool

    def tool(
        self,
        name: str,
        description: str,
        properties: Optional[Dict[str, Any]] = None,
        required: Iterable[str] = (),
        **flags: Any,
    ) -> Callable[[ToolFunc], ToolFunc]:
        """Decorator form of :meth:`add`."""

        def deco(func: ToolFunc) -> ToolFunc:
            self.add(Tool(name, description.strip(), object_schema(properties or {}, required), func, **flags))
            return func

        return deco

    def remove(self, name: str) -> None:
        self._tools.pop(name, None)

    # -- lookup -------------------------------------------------------------
    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __iter__(self):
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    def names(self) -> List[str]:
        return list(self._tools)

    def specs(self, gui_available: bool = True, include: Optional[Iterable[str]] = None) -> List[ToolSpec]:
        """Tool specs to offer; ``gui_available`` is whether a 3D view exists (see ToolContext.view_available)."""
        allowed = set(include) if include is not None else None
        out = []
        for t in self._tools.values():
            if t.requires_gui and not gui_available:
                continue
            if allowed is not None and t.name not in allowed:
                continue
            out.append(t.spec())
        return out

    # -- execution ------------------------------------------------------
    def prepare(self, call: ToolCall) -> Dict[str, Any]:
        """Validate a call's arguments. Raises ToolError with a model-friendly message."""
        tool = self._tools.get(call.name)
        if tool is None:
            raise ToolError("unknown tool %r. Available tools: %s" % (call.name, ", ".join(self._tools)))
        if call.parse_error:
            raw = (call.raw_arguments or "")[:2000]
            raise ToolError("%s. The input received was: %s\nSend the call again with valid JSON." % (call.parse_error, raw))
        return validate(tool.parameters, call.arguments or {}, "")

    def execute(self, call: ToolCall, ctx: ToolContext, args: Optional[Dict[str, Any]] = None) -> ToolResult:
        """Run a tool call and convert the outcome into a :class:`ToolResult`."""
        started = time.time()
        try:
            if args is None:
                args = self.prepare(call)
            tool = self._tools[call.name]
            if tool.requires_gui and not getattr(ctx, "view_available", ctx.gui_available):
                raise ToolError("%s needs a 3D view, which is not available in this session" % tool.name)
            out = ctx.invoke(tool, args)
            result = format_result(call, out)
        except ToolError as exc:
            result = ToolResult(call.id, call.name, [TextBlock("Error: %s" % exc)], is_error=True)
        except Exception as exc:  # unexpected: include a short traceback for the model
            tb = traceback.format_exc(limit=6)
            result = ToolResult(call.id, call.name, [TextBlock("Error: %s: %s\n%s" % (type(exc).__name__, exc, tb))], is_error=True)
        result_duration = time.time() - started
        setattr(result, "duration", result_duration)
        return result


# --------------------------------------------------------------------------
# result formatting
# --------------------------------------------------------------------------


def to_text(data: Any) -> str:
    if data is None:
        return "OK"
    if isinstance(data, str):
        return data
    return json.dumps(data, ensure_ascii=False, separators=(",", ": "), default=_json_default)


def _json_default(value: Any) -> str:
    """Text for values JSON cannot encode; FreeCAD Quantities exactly, not in the user's unit schema."""
    if type(value).__name__ == "Quantity" and hasattr(value, "Value"):
        return quantity_text(value)
    return str(value)


def truncate(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [truncated %d characters]" % (len(text) - limit)


def format_result(call: ToolCall, out: Any) -> ToolResult:
    images: List[ImageBlock] = []
    if isinstance(out, ToolOutput):
        images = list(out.images)
        out = out.data
    blocks: List[Union[TextBlock, ImageBlock]] = [TextBlock(truncate(to_text(out)))]
    blocks.extend(images)
    return ToolResult(call.id, call.name, blocks)


# --------------------------------------------------------------------------
# schema helpers
# --------------------------------------------------------------------------


def clean_description(text: str) -> str:
    """A description without the indentation of the triple-quoted string it was written in (every tool
    definition is sent with every request, so stray whitespace costs tokens on each call)."""
    lines = [line.rstrip() for line in (text or "").strip().splitlines()]
    if len(lines) > 1:
        return lines[0] + "\n" + textwrap.dedent("\n".join(lines[1:]))
    return lines[0] if lines else ""


def without_descriptions(schema: Any) -> Any:
    """A copy of ``schema`` without its descriptions, validating the same: for a schema that a tool shares
    with another one whose definition already explains it."""
    if isinstance(schema, dict):
        return {k: without_descriptions(v) if k != "properties" else {n: without_descriptions(p) for n, p in v.items()}
                for k, v in schema.items() if k != "description"}
    if isinstance(schema, list):
        return [without_descriptions(v) for v in schema]
    return schema


def object_schema(properties: Dict[str, Any], required: Iterable[str] = ()) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": properties}
    req = list(required)
    if req:
        schema["required"] = req
    return schema


def num(desc: str, **kw: Any) -> Dict[str, Any]:
    return dict({"type": "number", "description": desc}, **kw)


def integer(desc: str, **kw: Any) -> Dict[str, Any]:
    return dict({"type": "integer", "description": desc}, **kw)


def string(desc: str, **kw: Any) -> Dict[str, Any]:
    return dict({"type": "string", "description": desc}, **kw)


def boolean(desc: str, **kw: Any) -> Dict[str, Any]:
    return dict({"type": "boolean", "description": desc}, **kw)


def enum(desc: str, values: List[str], **kw: Any) -> Dict[str, Any]:
    return dict({"type": "string", "enum": values, "description": desc}, **kw)


def array(items: Dict[str, Any], desc: str, **kw: Any) -> Dict[str, Any]:
    return dict({"type": "array", "items": items, "description": desc}, **kw)


def vec3(desc: str) -> Dict[str, Any]:
    return array({"type": "number"}, desc + " [x, y, z]", minItems=3, maxItems=3)


def vec2(desc: str) -> Dict[str, Any]:
    return array({"type": "number"}, desc + " [x, y]", minItems=2, maxItems=2)


def _check_schema(schema: Dict[str, Any], where: str) -> None:
    """Guard against schema features some providers reject."""
    if not isinstance(schema, dict):
        raise ValueError("%s: schema must be a dict" % where)
    t = schema.get("type")
    if isinstance(t, list):
        raise ValueError("%s: union types are not portable across providers" % where)
    if t == "object":
        props = schema.get("properties")
        if props is None:
            raise ValueError("%s: object schemas need explicit properties" % where)
        for k, v in props.items():
            _check_schema(v, "%s.%s" % (where, k))
    if t == "array":
        _check_schema(schema.get("items") or {}, where + "[]")


_TRUE = {"true", "yes", "1", "on"}
_FALSE = {"false", "no", "0", "off"}


def validate(schema: Dict[str, Any], value: Any, path: str) -> Any:
    """Validate ``value`` against ``schema``, returning a coerced copy."""
    where = path or "input"
    t = schema.get("type")

    if t == "object":
        if isinstance(value, str):
            value = _maybe_json(value, dict, where)
        if not isinstance(value, dict):
            raise SchemaError("%s must be an object" % where)
        props = schema.get("properties") or {}
        out: Dict[str, Any] = {}
        unknown = [k for k in value if k not in props]
        if unknown and props:
            raise SchemaError(
                "unknown parameter(s) %s in %s. Allowed: %s" % (", ".join(map(repr, unknown)), where, ", ".join(props))
            )
        for name, sub in props.items():
            if name in value and value[name] is not None:
                out[name] = validate(sub, value[name], "%s.%s" % (path, name) if path else name)
            elif "default" in sub:
                out[name] = sub["default"]
        missing = [r for r in schema.get("required", []) if r not in out]
        if missing:
            raise SchemaError("missing required parameter(s) %s in %s" % (", ".join(map(repr, missing)), where))
        return out

    if t == "array":
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                value = _maybe_json(stripped, list, where)
        if isinstance(value, tuple):
            value = list(value)
        if not isinstance(value, list):
            value = [value]  # a single item where a list was expected
        items = schema.get("items") or {}
        out_list = [validate(items, v, "%s[%d]" % (where, i)) for i, v in enumerate(value)]
        if "minItems" in schema and len(out_list) < schema["minItems"]:
            raise SchemaError("%s needs at least %d item(s)" % (where, schema["minItems"]))
        if "maxItems" in schema and len(out_list) > schema["maxItems"]:
            raise SchemaError("%s allows at most %d item(s)" % (where, schema["maxItems"]))
        return out_list

    if t in ("number", "integer"):
        if isinstance(value, bool):
            raise SchemaError("%s must be a number, got a boolean" % where)
        if isinstance(value, str):
            try:
                value = float(value.strip())
            except ValueError:
                value = _quantity(value, where)
        if not isinstance(value, (int, float)):
            raise SchemaError("%s must be a number" % where)
        if t == "integer":
            if isinstance(value, float):
                if not value.is_integer():
                    raise SchemaError("%s must be an integer, got %r" % (where, value))
                value = int(value)
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError("%s must be >= %s" % (where, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError("%s must be <= %s" % (where, schema["maximum"]))
        return value

    if t == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in _TRUE | _FALSE:
            return value.strip().lower() in _TRUE
        raise SchemaError("%s must be true or false" % where)

    if t == "string":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = repr(value) if isinstance(value, float) else str(value)
        if not isinstance(value, str):
            raise SchemaError("%s must be a string" % where)
        choices = schema.get("enum")
        if choices and value not in choices:
            folded = {c.lower(): c for c in choices}
            if value.lower() in folded:
                value = folded[value.lower()]
            else:
                raise SchemaError("%s must be one of %s, got %r" % (where, ", ".join(choices), value))
        return value

    return value


def _quantity(text: str, where: str) -> float:
    """A number written with a unit: lengths become mm ('0.25 in', '1/4 in', '1 1/2"', '2.5 cm'), angles degrees."""
    from .units import parse_quantity, split_unit

    try:
        value, kind = parse_quantity(text)
    except ValueError as exc:
        number, unit = split_unit(text)
        if number and (unit or "/" in text):
            raise SchemaError("%s: %s" % (where, exc))
        raise SchemaError("%s must be a number, got %r" % (where, text))
    return Measured(value, split_unit(text)[1]) if kind else value


def _maybe_json(text: str, expected: type, where: str) -> Any:
    try:
        parsed = json.loads(text)
    except ValueError:
        raise SchemaError("%s must be a %s" % (where, "list" if expected is list else "JSON object"))
    if not isinstance(parsed, expected):
        raise SchemaError("%s must be a %s" % (where, "list" if expected is list else "JSON object"))
    return parsed
