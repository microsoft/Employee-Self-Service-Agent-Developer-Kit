# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from __future__ import annotations

from typing import Any
from starter_package_upgrades.object_model import object_models_to_yaml, yaml_to_object_models


def _metadata_from_yaml(content: str, key: str) -> dict[str, Any]:
    converted = yaml_to_object_models([{"key": key, "yaml": content}])[0]
    if converted.get("success") is not True:
        error = converted.get("error") or {}
        raise ValueError(
            "Could not convert agent YAML: "
            + str(error.get("message") or "unknown conversion error")
        )
    metadata = converted.get("objectModel")
    instructions = metadata.get("instructions") if isinstance(metadata, dict) else None
    if (
        not isinstance(metadata, dict)
        or not isinstance(instructions, dict)
        or instructions.get("$kind") != "TemplateLine"
        or not isinstance(instructions.get("segments"), list)
    ):
        raise ValueError(
            "agent.mcs.yml must contain TemplateLine instructions with segments."
        )
    return metadata


def _project_metadata(metadata: dict[str, Any], key: str) -> str:
    projected = object_models_to_yaml([{"key": key, "objectModel": metadata}])[0]
    if projected.get("success") is not True:
        error = projected.get("error") or {}
        raise ValueError(
            "Could not project agent YAML: "
            + str(error.get("message") or "unknown conversion error")
        )
    yaml_content = projected.get("yaml")
    if not isinstance(yaml_content, str) or not yaml_content.strip():
        raise ValueError("The agent converter returned empty YAML.")
    return yaml_content


def _convert_topic_yaml(content: str, key: str) -> dict[str, Any]:
    converted = yaml_to_object_models([{"key": key, "yaml": content}])[0]
    if converted.get("success") is not True:
        error = converted.get("error") or {}
        raise ValueError(
            "Could not convert topic YAML: "
            + str(error.get("message") or "unknown conversion error")
        )
    if converted.get("elementType") != "AdaptiveDialog":
        raise ValueError("The topic draft must contain one AdaptiveDialog.")
    dialog = converted.get("objectModel")
    if not isinstance(dialog, dict):
        raise ValueError("The topic converter returned no dialog object.")
    return dialog


def _project_topic(component: dict[str, Any]) -> str:
    projected = object_models_to_yaml(
        [{"key": str(component.get("id") or "topic"), "objectModel": component["dialog"]}]
    )[0]
    if projected.get("success") is not True:
        error = projected.get("error") or {}
        raise ValueError(
            "Could not project topic YAML: "
            + str(error.get("message") or "unknown conversion error")
        )
    yaml_content = projected.get("yaml")
    if not isinstance(yaml_content, str) or not yaml_content.strip():
        raise ValueError("The topic converter returned empty YAML.")
    return yaml_content
