"""contract.py: Chapter 44's contract test between what a tool advertises
and what it accepts.

A tool makes two statements about its arguments. One is the JSON Schema
the model is shown. The other is whatever the handler will actually take,
which in this repository is its Python signature. Section 9.5.2 is about
the two drifting apart. `generate_valid` and `generate_invalid` produce
argument objects from the first; `binds` asks the second, without
calling the handler, so no effect is ever caused by a contract test;
`violations` is the validator the tool plane puts between them.

The generators cover the part of JSON Schema the book's tools use: an
object with typed properties, `required`, `additionalProperties`, `enum`,
and arrays of a typed item. They are seeded, so a failure is
reproducible from the seed in the message.
"""
from __future__ import annotations

import inspect
import random
from typing import Any, Iterator

_PYTHON = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
           "array": list, "object": dict}


def _value(spec: dict, rng: random.Random) -> Any:
    if "enum" in spec:
        return rng.choice(spec["enum"])
    kind = spec.get("type", "string")
    if kind == "string":
        return rng.choice(["a", "ord_1001", "src/app.py", "x" * rng.randint(1, 40)])
    if kind == "integer":
        return rng.choice([0, 1, 7, 200, 4200])
    if kind == "number":
        return rng.choice([0.0, 0.5, 12.5])
    if kind == "boolean":
        return rng.random() < 0.5
    if kind == "array":
        return [_value(spec.get("items", {}), rng) for _ in range(rng.randint(0, 3))]
    return {}


def _wrong(spec: dict, rng: random.Random) -> Any:
    """A value the property's own declaration rules out."""
    if "enum" in spec:
        return "not-one-of-them"
    kind = spec.get("type", "string")
    return {"string": 7, "integer": "seven", "number": "half", "boolean": "yes",
            "array": "one", "object": 3}.get(kind, None)


def generate_valid(schema: dict, n: int = 50, seed: int = 0) -> Iterator[dict]:
    """Argument objects the schema permits: every required property, and
    each optional one about half the time."""
    rng = random.Random(seed)
    props, required = schema.get("properties", {}), set(schema.get("required", []))
    for _ in range(n):
        yield {name: _value(spec, rng) for name, spec in props.items()
               if name in required or rng.random() < 0.5}


def generate_invalid(schema: dict, n: int = 50, seed: int = 0) -> Iterator[tuple[str, dict]]:
    """Argument objects the schema forbids, each with the reason: a missing
    required property, a property it does not declare (when it says there
    are no others), or a value of the wrong type."""
    rng = random.Random(seed)
    props, required = schema.get("properties", {}), sorted(schema.get("required", []))
    closed = schema.get("additionalProperties") is False
    base = lambda: {name: _value(spec, rng) for name, spec in props.items()}
    made = 0
    while made < n:
        args, kinds = base(), []
        if required:
            kinds.append("missing")
        if closed:
            kinds.append("unknown")
        typed = sorted(name for name, spec in props.items() if "type" in spec or "enum" in spec)
        if typed:
            kinds.append("type")
        if not kinds:
            return                      # a schema that forbids nothing
        kind = rng.choice(kinds)
        if kind == "missing":
            gone = rng.choice(required)
            del args[gone]
            yield f"missing required {gone!r}", args
        elif kind == "unknown":
            args["no_such_argument"] = 1
            yield "an argument the schema does not declare", args
        else:
            name = rng.choice(typed)
            args[name] = _wrong(props[name], rng)
            yield f"{name!r} of the wrong type", args
        made += 1


def violations(schema: dict, args: dict) -> list[str]:
    """Every way `args` breaks the schema, at the depth the generators work
    at: a required name missing, a name the schema does not declare (when
    it says there are no others), a value of the wrong type or outside its
    enum. Empty means the arguments are what the model was told to send.
    This is the tool plane's validator: the schema the model is shown and
    the check a call must pass are one statement, so they cannot drift."""
    props, out = schema.get("properties", {}), []
    out += [f"missing {name!r}" for name in schema.get("required", []) if name not in args]
    for name, value in args.items():
        if name not in props:
            if schema.get("additionalProperties") is False:
                out.append(f"unknown argument {name!r}")
            continue
        spec = props[name]
        want = _PYTHON.get(spec.get("type"))
        if "enum" in spec and value not in spec["enum"]:
            out.append(f"{name!r} must be one of {spec['enum']}")
        elif want and (not isinstance(value, want)
                       or (isinstance(value, bool) and spec.get("type") != "boolean")):
            out.append(f"{name!r} should be {spec['type']}, got {type(value).__name__}")
    return out


RUNTIME_SUPPLIED = {"idempotency_key"}      # added by the tool plane, never by the model


def binds(tool, args: dict) -> bool:
    """Would the handler's signature take these arguments? The handler is
    not called, so no contract test ever causes an effect."""
    try:
        inspect.signature(tool.handler).bind(**args)
    except TypeError:
        return False
    return True


def disagreements(tool, n: int = 50, seed: int = 0) -> list[str]:
    """Every way this tool's schema and its handler disagree, as sentences.
    Three directions: the schema permits what the handler cannot take; the
    schema forbids something the validator lets through; the handler takes
    a parameter the model was never told about."""
    found: set[str] = set()
    for args in generate_valid(tool.schema, n, seed):
        if violations(tool.schema, args):
            found.add(f"{tool.name}: generated {sorted(args)} as valid and the validator "
                      f"rejects it")
        elif not binds(tool, args):
            found.add(f"{tool.name}: the schema permits {sorted(args)} and the handler "
                      f"cannot take it")
    for why, args in generate_invalid(tool.schema, n, seed):
        if not violations(tool.schema, args):
            found.add(f"{tool.name}: the schema forbids {why} and the validator accepts it")
    params = inspect.signature(tool.handler).parameters
    declared = tool.schema.get("properties", {})
    for name, param in params.items():
        if name not in declared and name not in RUNTIME_SUPPLIED and param.kind not in (
                inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL):
            found.add(f"{tool.name}: the handler takes {name!r} and the schema never "
                      f"mentions it")
    for name in declared:
        if name not in params and not any(p.kind is inspect.Parameter.VAR_KEYWORD
                                          for p in params.values()):
            found.add(f"{tool.name}: the schema offers {name!r} and the handler has no such "
                      f"parameter")
    return sorted(found)
