# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Starter package upgrade review for the selected Dev agent.

The package is host-neutral: it previews an upgrade, turns each conflict into
maker and template documents, builds a single-use reviewed apply request and
applies it once. Hosts (the CLI, the local MCP server and any future remote
server) only supply the authenticated client and storage location.
"""
