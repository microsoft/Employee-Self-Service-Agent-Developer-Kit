# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Copilot Studio editor text for the typed fragments in minimalBots JSON."""

from __future__ import annotations

import json
import os
import shutil
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from starter_package_upgrades.contract import ComponentType, UpgradeContractError

_PROJECT = Path(__file__).resolve().parents[1] / "object-model"
_LOAD_LOCK = threading.Lock()
_SETUP = (
    "Install the .NET 10 SDK on the upgrade server, run "
    "dotnet restore server/object-model/ObjectModel.csproj --locked-mode from the plugin folder, "
    "then restart the server. You can still choose either version."
)


def _assemblies() -> list[Path]:
    lock = json.loads((_PROJECT / "packages.lock.json").read_text(encoding="utf-8"))
    adk = os.environ.get("ESS_ADK_OBJECT_MODEL_PACKAGES")
    cache = Path(os.environ.get("NUGET_PACKAGES") or Path.home() / ".nuget" / "packages")
    paths = []
    for name, package in lock["dependencies"]["net10.0"].items():
        version = package["resolved"]
        root = Path(adk) / f"{name}.{version}" if adk else cache / name.lower() / version
        paths.append(root.expanduser().resolve() / "lib" / "netstandard2.0" / f"{name}.dll")
    return paths


class _Editor:
    """Lazy so sign-in, clean reviews and plain text never need a CLR or network access."""

    def __init__(self) -> None:
        from pythonnet import load

        paths = _assemblies()
        if not all(path.is_file() for path in paths):
            raise FileNotFoundError("Missing Object Model assemblies")
        dotnet = shutil.which("dotnet")
        root = os.environ.get("DOTNET_ROOT") or (Path(dotnet).resolve().parent if dotnet else Path.home() / ".dotnet")
        load("coreclr", runtime_config=str(_PROJECT / "object_model.runtimeconfig.json"), dotnet_root=str(root))
        import clr
        from System import Array, Boolean, Exception as ModelError, Func

        try:
            for path in paths:
                clr.AddReference(str(path))
            import Microsoft.Agents.ObjectModel as model
            from Microsoft.Agents.ObjectModel.Yaml import CodeReaderBehavior, YamlSerializer
            from System.Text.Json import JsonSerializer

            self.options = model.ElementSerializer.CreateOptions(False)
            self.descend = Func[model.Syntax.SyntaxNode, Boolean](lambda node: True)
            self.segments = Array[model.TemplateSegment]
        except ModelError as exc:
            raise UpgradeContractError("merge_runtime_missing", _SETUP) from exc
        self.model = model
        self.error = ModelError
        self.yaml = YamlSerializer
        self.json = JsonSerializer
        self.strict = CodeReaderBehavior.BuildSyntaxTreeAndThrowOnInvalid
        self.roots = {
            ComponentType.TOPIC: model.AdaptiveDialog,
            ComponentType.AGENT_INSTRUCTIONS: model.TemplateLine,
            ComponentType.AGENT_CAPABILITIES: model.GptCapabilities,
            ComponentType.CONNECTION_REFERENCE: model.ConnectionReference,
            ComponentType.ENVIRONMENT_VARIABLE_VALUE: model.EnvironmentVariableDefinition,
        }

    def read(self, kind: ComponentType, content: dict[str, Any]) -> Any:
        expected = self.roots[kind]
        # Typed JSON deserialization can coerce an explicitly wrong discriminator.
        required = kind in (ComponentType.TOPIC, ComponentType.AGENT_INSTRUCTIONS)
        if content.get("$kind", None if required else expected.__name__) != expected.__name__:
            raise UpgradeContractError("invalid_custom", f"Expected {expected.__name__} content.")
        try:
            return self.json.Deserialize[expected](json.dumps(content, allow_nan=False), self.options)
        except (self.error, ValueError, TypeError) as exc:
            raise UpgradeContractError("invalid_custom", f"Invalid {expected.__name__} content.") from exc

    def render(self, kind: ComponentType, content: dict[str, Any] | str) -> str:
        try:
            if isinstance(content, str):
                if kind is not ComponentType.AGENT_INSTRUCTIONS:
                    raise UpgradeContractError("projection_failed", "Expected a structured component.")
                # In a mixed comparison, plain braces are literals, not expressions.
                element = self.model.TemplateLine(self.segments([self.model.TextSegment(content)]))
            else:
                element = self.read(kind, content)
            text = element.ToString() if kind is ComponentType.AGENT_INSTRUCTIONS else self.yaml.Serialize(element)
        except self.error as exc:
            raise UpgradeContractError("projection_failed", "The Object Model couldn't display this item.") from exc
        return text.replace("\r\n", "\n")

    def _parse_yaml(self, expected: Any, text: str) -> Any:
        elements = self.yaml.DeserializeSingleOrMultipleBotElements(text, self.strict)
        if elements.Length != 1 or not isinstance(elements[0], expected):
            raise UpgradeContractError("invalid_custom", f"Keep exactly one kind: {expected.__name__} root.")
        # OM accepts repeated keys (last wins). Check its syntax tree before losing the earlier value.
        seen = set()
        for node in elements[0].Syntax.EnumerateChildren(True, self.descend):
            if not hasattr(node, "PropertyName"):
                continue
            name = node.PropertyName.Value
            key = (node.Parent.Position, name)
            if key in seen:
                raise UpgradeContractError("invalid_custom", "Property names must be unique in each mapping.")
            if name == "$kind":
                raise UpgradeContractError("invalid_custom", "Use kind, not $kind, in Copilot Studio YAML.")
            seen.add(key)
        # Don't serialize editor syntax trivia into the service's JSON.
        return self.yaml.Deserialize[self.model.BotElement](text)

    def parse(self, kind: ComponentType, text: str) -> dict[str, Any]:
        expected = self.roots[kind]
        try:
            if kind is ComponentType.AGENT_INSTRUCTIONS:
                element = self.model.TemplateLine.Parse(text)
            else:
                element = self._parse_yaml(expected, text)
            if not isinstance(element, expected):
                raise UpgradeContractError("invalid_custom", f"Expected {expected.__name__} content.")
            return json.loads(self.json.Serialize[self.model.BotElement](element, self.options))
        except self.error as exc:
            raise UpgradeContractError(
                "invalid_custom", f"Invalid {expected.__name__} content. Check the syntax and field types.",
            ) from exc

    def validate(self, kind: ComponentType, content: dict[str, Any], schema_name: str | None) -> None:
        element = self.read(kind, content)
        # References are projections without the service's required ID, not whole components.
        if kind in (ComponentType.CONNECTION_REFERENCE, ComponentType.ENVIRONMENT_VARIABLE_VALUE):
            return
        try:
            if kind is ComponentType.TOPIC:
                component = self.json.Deserialize[self.model.DialogComponent](
                    json.dumps({"schemaName": schema_name}), self.options,
                )
                element = component.WithDialog(element)
            checked = self.model.ValidationExtensions.Validate[self.model.BotElement](element)
            for node in checked.DescendantsAndSelf():
                if node.Diagnostics.Length:
                    raise UpgradeContractError(
                        "invalid_custom", f"The Object Model reported {node.Diagnostics[0].Kind} in {node.Kind}.",
                    )
        except self.error as exc:
            raise UpgradeContractError("invalid_custom", "The Object Model couldn't validate the merged content.") from exc


@lru_cache(maxsize=1)
def _load() -> _Editor:
    try:
        return _Editor()
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        raise UpgradeContractError("merge_runtime_missing", _SETUP) from exc


def _editor() -> _Editor:
    # Python.NET releases the GIL during initialization, including on concurrent first previews.
    with _LOAD_LOCK:
        return _load()


def structured_instructions(document: dict[str, Any]) -> bool:
    return document["kind"] == ComponentType.AGENT_INSTRUCTIONS.value and any(
        isinstance(document[key], dict) for key in ("makerContent", "templateContent")
    )


def editor_text(document: dict[str, Any], content: Any) -> str:
    kind = ComponentType(document["kind"])
    if kind is ComponentType.AGENT_INSTRUCTIONS and isinstance(content, str) and not structured_instructions(document):
        return content
    return _editor().render(kind, content)


def parse_editor_text(document: dict[str, Any], text: str) -> dict[str, Any] | str:
    kind = ComponentType(document["kind"])
    original = document["makerContent"]
    if kind is ComponentType.AGENT_INSTRUCTIONS and not structured_instructions(document):
        return text
    content = _editor().parse(kind, text)
    if kind in (ComponentType.CONNECTION_REFERENCE, ComponentType.ENVIRONMENT_VARIABLE_VALUE,
                ComponentType.AGENT_CAPABILITIES):
        # The service projects fields, not a top-level element discriminator. OM omits null properties.
        if "$kind" not in original:
            content.pop("$kind", None)
        if kind is not ComponentType.AGENT_CAPABILITIES:
            for name, value in original.items():
                if value is None:
                    content.setdefault(name, None)
    return content


def validate_content(kind: ComponentType, content: Any, schema_name: str | None) -> None:
    if isinstance(content, dict):
        _editor().validate(kind, content, schema_name)
