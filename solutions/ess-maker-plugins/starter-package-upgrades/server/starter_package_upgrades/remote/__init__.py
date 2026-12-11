# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve mode: Streamable HTTP with no server sign-in; each MCP connection signs
in to Microsoft with its own device code.

Imported only by ``server.py --serve``, so the stdio plugin never loads it.
"""
