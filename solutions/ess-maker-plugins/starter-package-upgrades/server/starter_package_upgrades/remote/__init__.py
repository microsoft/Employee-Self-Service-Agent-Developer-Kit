# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve mode: Streamable HTTP with no server sign-in; each MCP connection signs
in to Microsoft in the maker's browser, handed back through a private sign-in port.

Imported only by ``server.py --serve``, so the stdio plugin never loads it.
"""
