# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for FGD (game definition) files, the entity definitions Hammer reads.

An FGD lists entity classes and their keys:

    @PointClass base(Targetname, Angles) size(-16 -16 0, 16 16 72) studio("models/x.mdl")
        = monster_x : "Description"
    [
        health(integer) : "Health" : 50 : "Help text"
        rendermode(choices) : "Render Mode" : 0 = [ 0 : "Normal"  1 : "Color" ]
        spawnflags(flags) = [ 1 : "Start On" : 1 ]
    ]

Pure Python: nothing here needs Blender.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


class FgdError(Exception):
    """The file could not be read as an FGD."""


@dataclass
class Choice:
    value: str
    name: str
    default: bool = False  # flags only: set by default


@dataclass
class Key:
    name: str
    type: str = "string"
    display: str = ""
    default: str = ""
    help: str = ""
    choices: list[Choice] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.display or self.name


@dataclass
class EntityClass:
    name: str
    kind: str  # "PointClass", "SolidClass" or "BaseClass" (and others an FGD may use)
    description: str = ""
    bases: list[str] = field(default_factory=list)
    keys: dict[str, Key] = field(default_factory=dict)  # own keys and those of its bases
    size: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    color: tuple[int, int, int] | None = None
    studio: str | None = None  # model to show; "" means the entity's "model" key
    sprite: str | None = None  # sprite to show; "" means the entity's "model" key
    iconsprite: str | None = None
    sequence: int | None = None  # the model's sequence an editor shows (the sequence() helper)
    angled: bool = False  # it has a direction an editor draws as an arrow

    @property
    def is_point(self) -> bool:
        return self.kind == "PointClass"

    @property
    def has_direction(self) -> bool:
        """Whether editors draw the entity's direction as an arrow: the flags(Angle) helper."""
        return self.angled

    @property
    def is_solid(self) -> bool:
        return self.kind == "SolidClass"

    def default_keys(self) -> dict[str, str]:
        """The keys a new entity of this class starts with, as Hammer fills them in."""
        keys = {}
        for key in self.keys.values():
            if key.type == "flags":
                bits = sum(int(c.value) for c in key.choices if c.default and c.value.lstrip("-").isdigit())
                if bits:
                    keys[key.name] = str(bits)
            elif key.default != "":
                keys[key.name] = key.default
        return keys


@dataclass
class Fgd:
    classes: dict[str, EntityClass] = field(default_factory=dict)  # by lower-case name
    files: list[str] = field(default_factory=list)

    def get(self, classname: str) -> EntityClass | None:
        return self.classes.get(classname.lower())

    def point_classes(self) -> list[EntityClass]:
        return sorted((c for c in self.classes.values() if c.is_point), key=lambda c: c.name)

    def placeable_classes(self) -> list[EntityClass]:
        return sorted((c for c in self.classes.values() if c.kind != "BaseClass"), key=lambda c: c.name)


# --------------------------------------------------------------------------- tokens

_TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<comment>//[^\n]*)
  | (?P<string>"(?:[^"\n])*")
  | (?P<at>@\w+)
  | (?P<punct>[\[\]()=:,+])
  | (?P<word>[^\s\[\]()=:,+"]+)
    """,
    re.VERBOSE,
)


@dataclass
class _Token:
    kind: str
    text: str
    line: int


def tokenize(text: str) -> list[_Token]:
    tokens = []
    line = 1
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            # An unclosed quote: take the rest of the line as the string.
            end = text.find("\n", position)
            end = len(text) if end < 0 else end
            tokens.append(_Token("string", text[position + 1 : end], line))
            position = end
            continue
        kind = match.lastgroup
        value = match.group()
        if kind == "string":
            tokens.append(_Token("string", value[1:-1], line))
        elif kind not in ("space", "comment"):
            tokens.append(_Token(kind, value, line))
        line += value.count("\n")
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token], path: str):
        self.tokens = tokens
        self.i = 0
        self.path = path

    def peek(self, offset: int = 0) -> _Token | None:
        j = self.i + offset
        return self.tokens[j] if j < len(self.tokens) else None

    def next(self) -> _Token:
        token = self.peek()
        if token is None:
            raise FgdError(f"{self.path}: unexpected end of file")
        self.i += 1
        return token

    def accept(self, text: str) -> bool:
        token = self.peek()
        if token is not None and token.kind == "punct" and token.text == text:
            self.i += 1
            return True
        return False

    def expect(self, text: str) -> None:
        token = self.next()
        if token.kind != "punct" or token.text != text:
            raise FgdError(f"{self.path}:{token.line}: expected {text!r}, found {token.text!r}")

    def string(self) -> str:
        """A quoted string, possibly joined from several with "+"."""
        parts = [self.next().text]
        while self.accept("+"):
            parts.append(self.next().text)
        return "".join(parts)

    def value(self) -> str:
        """A default value: a quoted string or a bare word (number); empty if absent."""
        token = self.peek()
        if token is None or token.kind == "punct":
            return ""
        if token.kind == "string":
            return self.string()
        self.i += 1
        return token.text


def _numbers(text: str) -> list[float]:
    values = []
    for part in text.replace(",", " ").split():
        try:
            values.append(float(part))
        except ValueError:
            pass
    return values


# --------------------------------------------------------------------------- parsing


def parse_fgd(text: str, path: str = "<fgd>", fgd: Fgd | None = None, include=None) -> Fgd:
    """Add the classes of an FGD's text to ``fgd`` (a new one by default)."""
    fgd = fgd or Fgd()
    parser = _Parser(tokenize(text), path)
    raw: list[tuple[EntityClass, list[Key]]] = []
    while parser.peek() is not None:
        token = parser.next()
        if token.kind != "at":
            continue  # stray text between definitions
        directive = token.text[1:]
        if directive.lower() == "include":
            name = parser.next().text
            if include is not None:
                include(name, fgd)
            continue
        if directive.lower() in ("mapsize", "materialexclusion", "autovisgroup"):
            _skip_directive(parser)
            continue
        raw.append(_parse_class(parser, directive))
    for entity_class, keys in raw:
        entity_class.keys = {key.name.lower(): key for key in keys}
        fgd.classes[entity_class.name.lower()] = entity_class
    _resolve_bases(fgd)
    if path not in fgd.files:
        fgd.files.append(path)
    return fgd


def _skip_directive(parser: _Parser) -> None:
    depth = 0
    while parser.peek() is not None:
        token = parser.peek()
        if token.kind == "at" and depth == 0:
            return
        parser.next()
        if token.kind == "punct" and token.text in "([":
            depth += 1
        elif token.kind == "punct" and token.text in ")]":
            depth -= 1
            if depth <= 0:
                return


def _parse_class(parser: _Parser, kind: str) -> tuple[EntityClass, list[Key]]:
    entity_class = EntityClass(name="", kind=kind)
    # Helpers such as base(...), size(...), studio("..."), up to "=".
    while not parser.accept("="):
        token = parser.next()
        if token.kind != "word":
            raise FgdError(f"{parser.path}:{token.line}: unexpected {token.text!r} in a class header")
        helper = token.text.lower()
        arguments: list[str] = []
        if parser.accept("("):
            text = []
            while not parser.accept(")"):
                item = parser.next()
                text.append(f'"{item.text}"' if item.kind == "string" else item.text)
            arguments = text
        _apply_helper(entity_class, helper, arguments)
    entity_class.name = parser.next().text
    if parser.accept(":"):
        entity_class.description = parser.string()
        # Some editors' FGDs follow the description with more strings, such as a help link.
        while parser.accept(":"):
            parser.string()
    keys: list[Key] = []
    if parser.accept("["):
        while not parser.accept("]"):
            keys.append(_parse_key(parser))
    return entity_class, keys


def _apply_helper(entity_class: EntityClass, helper: str, arguments: list[str]) -> None:
    joined = " ".join(arguments)
    strings = [a[1:-1] for a in arguments if a.startswith('"')]
    if helper == "base":
        entity_class.bases += [a for a in arguments if a not in (",",)]
    elif helper == "size":
        numbers = _numbers(joined)
        if len(numbers) == 6:
            entity_class.size = (tuple(numbers[:3]), tuple(numbers[3:]))
        elif len(numbers) == 3:
            half = [n / 2 for n in numbers]
            entity_class.size = (tuple(-h for h in half), tuple(half))
    elif helper == "color":
        numbers = _numbers(joined)
        if len(numbers) >= 3:
            entity_class.color = tuple(int(n) for n in numbers[:3])
    elif helper == "studio":
        entity_class.studio = strings[0] if strings else ""
    elif helper == "sprite":
        entity_class.sprite = strings[0] if strings else ""
    elif helper == "iconsprite":
        entity_class.iconsprite = strings[0] if strings else ""
    elif helper == "sequence":
        numbers = _numbers(joined)
        if numbers:
            entity_class.sequence = int(numbers[0])
    elif helper == "flags":
        if any(a.strip('"').lower() == "angle" for a in arguments):
            entity_class.angled = True


def _parse_key(parser: _Parser) -> Key:
    name_token = parser.next()
    key = Key(name=name_token.text)
    if parser.accept("("):
        kind = []
        while not parser.accept(")"):
            kind.append(parser.next().text)
        key.type = " ".join(kind).lower() or "string"
    # Optional "readonly" / "report" words before the colon.
    while parser.peek() is not None and parser.peek().kind == "word":
        parser.next()
    fields = []
    while parser.accept(":"):
        fields.append(parser.value())
    if fields:
        key.display = fields[0]
    if len(fields) > 1:
        key.default = fields[1]
    if len(fields) > 2:
        key.help = fields[2]
    if parser.accept("="):
        parser.expect("[")
        while not parser.accept("]"):
            value = parser.next().text
            parser.expect(":")
            name = parser.string()
            default = False
            if parser.accept(":"):
                default = parser.value().strip() not in ("", "0")
            # Some editors' FGDs add a help text to a choice.
            while parser.accept(":"):
                parser.value()
            key.choices.append(Choice(value, name, default))
    return key


def _resolve_bases(fgd: Fgd) -> None:
    """Give every class the keys of its base classes (its own keys win), and their helpers."""
    resolved: set[str] = set()

    def resolve(entity_class: EntityClass, seen: tuple[str, ...] = ()) -> None:
        name = entity_class.name.lower()
        if name in resolved or name in seen:
            return
        keys: dict[str, Key] = {}
        for base_name in entity_class.bases:
            base = fgd.classes.get(base_name.lower())
            if base is None:
                continue
            resolve(base, (*seen, name))
            keys.update(base.keys)
            for helper in ("size", "color", "studio", "sprite", "iconsprite", "sequence"):
                if getattr(entity_class, helper) is None and getattr(base, helper) is not None:
                    setattr(entity_class, helper, getattr(base, helper))
            entity_class.angled = entity_class.angled or base.angled
        keys.update(entity_class.keys)
        entity_class.keys = keys
        resolved.add(name)

    for entity_class in list(fgd.classes.values()):
        resolve(entity_class)


def read_fgd(paths: list[str]) -> Fgd:
    """Read FGD files in order; later files add classes and replace those of the same name."""
    fgd = Fgd()

    def include(name: str, into: Fgd, folder: str) -> None:
        path = os.path.join(folder, name)
        if os.path.isfile(path) and path not in into.files:
            _read_into(path, into)

    def _read_into(path: str, into: Fgd) -> None:
        with open(path, encoding="latin-1") as file:
            text = file.read()
        folder = os.path.dirname(path)
        parse_fgd(text, path, into, lambda name, target: include(name, target, folder))

    for path in paths:
        _read_into(path, fgd)
    return fgd


def find_fgds(folders: list[str]) -> list[str]:
    """FGD files lying directly in the given folders (a mod folder usually has its own)."""
    found = []
    for folder in folders:
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            if name.lower().endswith(".fgd"):
                path = os.path.join(folder, name)
                if os.path.isfile(path) and path not in found:
                    found.append(path)
    return found
