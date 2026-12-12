# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""
ESS Maker Kit - Shared Dataverse Authentication

Provides MSAL-based interactive browser auth with token caching and
Dataverse REST API helpers. Used by fetch_and_setup.py and push.py.
"""

import json
import os
import re
import sys
import stat
import time
from urllib.parse import quote, urlsplit

try:
    import msal
except ImportError:
    print("ERROR: 'msal' package not found. Run: pip install msal")
    sys.exit(1)

try:
    import requests
except ImportError:
    print("ERROR: 'requests' package not found. Run: pip install requests")
    sys.exit(1)

try:
    from urllib3.util.retry import Retry
    from requests.adapters import HTTPAdapter
except ImportError:
    print("ERROR: 'urllib3' / 'requests' not found. Run: pip install requests")
    sys.exit(1)

from http_errors import APIError, raise_api_error  # noqa: E402
from auth_telemetry import observe_auth, record_auth_result  # noqa: E402


# ESS-owned public client for Dataverse delegated access.
DATAVERSE_CLIENT_ID = "417219b4-3a7d-42a2-bdb1-972bd8281a02"

# Preserve the legacy import value; auth paths select their resource explicitly.
# Source: https://learn.microsoft.com/power-platform/admin/programmability-authentication-v2
CLIENT_ID = "51f81489-12ee-4a9e-aaae-a2591f45987d"

# ESS-owned public client for the Flow inspector's named delegated permission.
FLOW_CLIENT_ID = "417219b4-3a7d-42a2-bdb1-972bd8281a02"

# Delegated scope requested by the Flow run-history inspector
# (https://api.flow.microsoft.com). The double slash is required — the resource
# URI https://service.flow.microsoft.com/ ends in "/" before the scope name.
# The named delegated permission must be available to the public client above.
FLOW_API_SCOPE = "https://service.flow.microsoft.com//Flows.Read.All"

# Kit-internal state directory (token cache, component maps, config).
# Renamed from "my/" -> ".local/" in PR #2 to separate kit-internal state
# from user-edited files (which live under "workspace/").
LOCAL_STATE_DIR = ".local"

# Schema version stamped into .local/config.json by setup.py and gated by
# load_config() below. Bump this when the on-disk schema changes in a way
# old consumers can't tolerate, AND update setup.py to migrate or rewrite
# config.json on the next run.
EXPECTED_CONFIG_VERSION = 1

HEADERS_BASE = {
    "Accept": "application/json",
    "OData-MaxVersion": "4.0",
    "OData-Version": "4.0",
    "Prefer": "odata.include-annotations=*",
}


class AuthExpiredError(APIError):
    """Raised when a Dataverse call returns 401. Callers can catch this and
    re-authenticate without losing in-flight push state.

    Subclasses APIError so generic ``except APIError`` handlers (e.g. in
    discover.py, fetch_and_setup.py) also catch 401s and render the friendly
    "session expired" message. Code that wants to specifically intercept 401
    for re-auth (push.py) keeps using ``except AuthExpiredError``.
    """

    def __init__(self, message=None, response=None):
        # Preserve the legacy positional ``message`` argument for callers and
        # tests that construct AuthExpiredError("...") directly. When a real
        # Response is available, pass it through so URL / method / request_id
        # show up in format_for_terminal() output.
        super().__init__(
            response=response,
            status_code=401,
            operation="access",
            message=message,
        )


# Module-level requests Session with bounded retry-with-backoff for 429/5xx.
# Power Platform throttles aggressively; one transient 503 mid-push otherwise
# leaves the customer in partial state. The session lives for the process so
# connection pools and retry adapters are reused across all Dataverse calls.
#
# IMPORTANT: allowed_methods is restricted to read-only verbs. urllib3 will
# replay any method in this set on 429/5xx, which is unsafe for POST (could
# create duplicate records when the first request landed but the response
# packet was lost) and unsafe for PATCH/DELETE in the response-lost scenario
# (caller can't tell whether the original write succeeded). Mutating verbs
# need throttle handling at the call site with explicit logic - they are NOT
# automatically retried by this Session.
_RETRY = Retry(
    total=3,
    backoff_factor=1,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
    respect_retry_after_header=True,
)
_SESSION = requests.Session()
_SESSION.mount("https://", HTTPAdapter(max_retries=_RETRY))


def _emit_api_call(endpoint, operation, start, *, status=None, error=None):
    """Best-effort ``adk.api.call`` telemetry for a Dataverse call.

    Fail-open: any problem importing or emitting telemetry is swallowed so a
    telemetry issue can never break a Dataverse operation.
    """
    try:
        import adk_telemetry

        latency_ms = int((time.perf_counter() - start) * 1000)
        outcome = "success"
        error_code = ""
        error_category = ""
        if error is not None:
            outcome = "timeout" if "timeout" in type(error).__name__.lower() else "client_error"
            error_code = type(error).__name__
            error_category = "infra"
        elif status is not None and status >= 400:
            outcome = "server_error" if status >= 500 else "client_error"
            error_code = f"HTTP_{status}"
            error_category = "infra"
        adk_telemetry.emit_api_call(
            api_endpoint=f"{operation} {endpoint}",
            outcome=outcome,
            latency_ms=latency_ms,
            error_code=error_code,
            error_category=error_category,
            error_message=str(error) if error else "",
        )
    except Exception:  # noqa: BLE001 — telemetry must never break a Dataverse call
        pass


def _validate_https_url(env_url):
    """Reject http:// URLs - sending tokens over cleartext is unacceptable."""
    if not env_url.lower().startswith("https://"):
        raise ValueError(
            f"env_url must use https:// (got: {env_url!r}). Refusing to send "
            "credentials over an unencrypted channel."
        )


def discover_tenant(env_url):
    """Discover the tenant ID from the environment's auth challenge."""
    _validate_https_url(env_url)
    resp = _SESSION.get(
        f"{env_url}/api/data/v9.2/",
        headers={"Accept": "application/json"},
        allow_redirects=False,
        timeout=10,
        verify=True,
    )
    auth_header = resp.headers.get("WWW-Authenticate", "")
    match = re.search(
        r"login\.microsoftonline\.com/([^/,\s\"?]+)", auth_header, re.IGNORECASE
    )
    if match:
        return match.group(1)
    return "organizations"


def _dataverse_accepts_token(env_url, token):
    """Return False only when Dataverse explicitly rejects the token."""
    try:
        resp = _SESSION.get(
            f"{env_url}/api/data/v9.2/WhoAmI",
            headers={
                **HEADERS_BASE,
                "Authorization": f"Bearer {token}",
            },
            timeout=30,
            verify=True,
        )
    except requests.RequestException:
        # Authentication should not turn a transient connectivity failure into
        # a forced sign-in. The caller's real operation will surface it.
        return True
    return resp.status_code != 401


@observe_auth("dataverse")
def authenticate(
    env_url,
    preferred_username=None,
    *,
    return_account_identity=False,
):
    """Get a Dataverse access token via MSAL interactive browser auth.

    Uses a token cache so repeat runs within the same session don't re-prompt.
    Discovers the correct tenant from the environment automatically.
    """
    _validate_https_url(env_url)
    tenant = discover_tenant(env_url)
    authority = f"https://login.microsoftonline.com/{tenant}"
    scope = f"{env_url}/user_impersonation"
    cache = msal.SerializableTokenCache()
    cache_path = os.path.join(LOCAL_STATE_DIR, ".token_cache.bin")

    if os.path.exists(cache_path):
        with open(cache_path, "r") as f:
            cache.deserialize(f.read())

    app = msal.PublicClientApplication(
        DATAVERSE_CLIENT_ID, authority=authority, token_cache=cache
    )

    # Try silent first (cached token from previous run).
    accounts = app.get_accounts()
    preferred = str(preferred_username or "").casefold()
    selected_account = next(
        (
            account
            for account in accounts
            if str(account.get("username") or "").casefold() == preferred
        ),
        accounts[0] if accounts and not preferred else None,
    )
    result = None
    authenticated_account = None
    if selected_account:
        record_auth_result(None, "silent", tenant_id=tenant)
        result = app.acquire_token_silent([scope], account=selected_account)
        record_auth_result(result, "silent", tenant_id=tenant)
        if result and "access_token" in result:
            authenticated_account = selected_account

    if (
        result
        and "access_token" in result
        and not _dataverse_accepts_token(env_url, result["access_token"])
    ):
        print("Dataverse rejected the cached session. Refreshing sign-in...")
        clear_token_cache(
            env_url,
            cache=cache,
            app=app,
            account=selected_account,
        )
        app = msal.PublicClientApplication(
            DATAVERSE_CLIENT_ID, authority=authority, token_cache=cache
        )
        result = None
        authenticated_account = None

    if not result or "access_token" not in result:
        print(f"Opening browser for sign-in (tenant: {tenant})...")
        print("Please select the account that has access to this environment.")
        interactive_options = (
            {"login_hint": preferred_username}
            if preferred_username
            else {"prompt": "select_account"}
        )
        record_auth_result(None, "interactive", tenant_id=tenant)
        result = app.acquire_token_interactive([scope], **interactive_options)
        record_auth_result(result, "interactive", tenant_id=tenant)
        authenticated_account = None

    if "access_token" not in result:
        # Don't echo error_description - it can include tenant IDs and
        # internal flow details (CWE-209).
        error = result.get("error", "unknown_error")
        print(f"ERROR: Authentication failed ({error}).")
        print("Verify you have access to this environment and try again.")
        sys.exit(1)

    # Persist cache with strict 0o600 permissions on POSIX. The cache holds
    # MSAL refresh tokens; default umask (0o644) would expose them to other
    # users on shared dev VMs.
    _persist_token_cache(cache, cache_path)
    claims = result.get("id_token_claims", {}) or {}
    authenticated_username = (
        claims.get("preferred_username")
        or claims.get("upn")
        or (authenticated_account or {}).get("username")
    )

    # Record the tenant + start a telemetry session. No developer identity is
    # collected; active-install counts dedupe on a random instance_id.
    # Best-effort: never let telemetry affect authentication.
    try:
        import adk_telemetry

        tenant_id = claims.get("tid", "") or tenant
        # Resolve the tenant's display name via a SILENT-ONLY Graph token
        # BEFORE emitting adk.session.start, so the very first ADK event on a
        # fresh install carries tenant_name (instead of blank until FlightCheck
        # is later run). The Dataverse sign-in above usually leaves a
        # first-party (FOCI) refresh token that silently satisfies at least
        # one of Organization.Read.All / User.Read; the graph_client helper
        # tries both. Silent failure is fine — set_identity is only called on
        # success, so start_session below still emits with a blank name in the
        # (increasingly rare) case where no Graph scope is silently redeemable.
        try:
            from flightcheck.graph_client import resolve_tenant_display_name_silent

            _tname = resolve_tenant_display_name_silent(tenant_id)
            if _tname:
                adk_telemetry.set_identity(tenant_id=tenant_id, tenant_name=_tname)
        except Exception:  # noqa: BLE001 — name resolution is best-effort
            pass
        adk_telemetry.start_session(
            tenant_id=tenant_id,
        )
    except Exception:  # noqa: BLE001 — telemetry must never break auth
        pass

    if return_account_identity:
        return result["access_token"], authenticated_username
    return result["access_token"]


def _persist_token_cache(cache, cache_path):
    """Write an MSAL token cache to disk with strict 0o600 permissions.

    The cache holds MSAL refresh tokens; default umask (0o644) would expose them
    to other users on shared dev VMs. No-op when the cache is unchanged. Shared
    by ``authenticate`` (Dataverse scope) and ``get_flow_token`` (Flow scope),
    which write the same cache file. MSAL keys access tokens by client ID,
    account, tenant, and scope, so Dataverse and Flow tokens coexist.
    """
    if not cache.has_state_changed:
        return
    os.makedirs(LOCAL_STATE_DIR, exist_ok=True)
    try:
        os.chmod(LOCAL_STATE_DIR, 0o700)
    except OSError:
        # Windows ignores chmod for directories - that's expected.
        pass
    # Use os.open with explicit mode so the file is created with 0o600
    # rather than written under default umask first and chmodded after.
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(cache_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(cache.serialize())
    finally:
        # Re-chmod is a defense-in-depth no-op on POSIX where O_CREAT mode
        # already set 0o600, and a no-op on Windows where chmod is limited.
        try:
            os.chmod(cache_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def clear_token_cache(env_url=None, *, cache=None, app=None, account=None):
    """Remove the rejected Dataverse client's account using MSAL cache semantics."""
    cache_path = os.path.join(LOCAL_STATE_DIR, ".token_cache.bin")
    if cache is None:
        cache = msal.SerializableTokenCache()
        try:
            with open(cache_path, "r", encoding="utf-8") as cache_file:
                cache.deserialize(cache_file.read())
        except FileNotFoundError:
            return

    if account is None:
        if not env_url:
            return
        tenant = discover_tenant(env_url)
        if app is None:
            app = msal.PublicClientApplication(
                DATAVERSE_CLIENT_ID,
                authority=f"https://login.microsoftonline.com/{tenant}",
                token_cache=cache,
            )
        accounts = app.get_accounts()
        if not accounts:
            return
        account = accounts[0]

    if app is None:
        if not env_url:
            return
        tenant = discover_tenant(env_url)
        app = msal.PublicClientApplication(
            DATAVERSE_CLIENT_ID,
            authority=f"https://login.microsoftonline.com/{tenant}",
            token_cache=cache,
        )
    app.remove_account(account)
    _persist_token_cache(cache, cache_path)


@observe_auth("flow")
def get_flow_token(env_url):
    """Get a Flow Management API access token via MSAL interactive browser auth.

    The kit's ``authenticate`` acquires a *Dataverse*-scoped token; the Flow
    Management API (https://api.flow.microsoft.com) needs a different audience,
    so this acquires a Flow-scoped token (``FLOW_API_SCOPE``) using
    ``FLOW_CLIENT_ID``. Dataverse and Flow use the same ESS-owned public client,
    tenant, and on-disk token cache, but request different resource scopes.
    MSAL selects access tokens by client ID, account, tenant, and scope.
    Silent acquisition is attempted first; Dataverse sign-in alone does not
    guarantee silent Flow acquisition.

    ``env_url`` is used only to discover the tenant to sign into; the Flow scope
    itself is tenant-global.
    """
    _validate_https_url(env_url)
    tenant = discover_tenant(env_url)
    authority = f"https://login.microsoftonline.com/{tenant}"
    cache = msal.SerializableTokenCache()
    cache_path = os.path.join(LOCAL_STATE_DIR, ".token_cache.bin")

    if os.path.exists(cache_path):
        with open(cache_path, "r") as f:
            cache.deserialize(f.read())

    app = msal.PublicClientApplication(
        FLOW_CLIENT_ID, authority=authority, token_cache=cache
    )

    accounts = app.get_accounts()
    result = None
    if accounts:
        record_auth_result(None, "silent", tenant_id=tenant)
        result = app.acquire_token_silent([FLOW_API_SCOPE], account=accounts[0])
        record_auth_result(result, "silent", tenant_id=tenant)

    if not result or "access_token" not in result:
        print(f"Opening browser for sign-in (tenant: {tenant})...")
        print("Please select the account that has access to the flows.")
        record_auth_result(None, "interactive", tenant_id=tenant)
        result = app.acquire_token_interactive(
            [FLOW_API_SCOPE], prompt="select_account"
        )
        record_auth_result(result, "interactive", tenant_id=tenant)

    if "access_token" not in result:
        # Don't echo error_description - it can include tenant IDs (CWE-209).
        error = result.get("error", "unknown_error")
        print(f"ERROR: Flow authentication failed ({error}).")
        print("Verify you have access to this environment's flows and try again.")
        sys.exit(1)

    _persist_token_cache(cache, cache_path)
    return result["access_token"]


def query_all(env_url, token, entity_set, select, filter_expr=None, *, strict_collection=False):
    """Query a Dataverse table with automatic @odata.nextLink pagination.

    Returns all records across all pages. With strict_collection, malformed
    records, continuations and repeated pages raise ValueError rather than
    admitting an incomplete inventory.
    """
    _validate_https_url(env_url)
    headers = {**HEADERS_BASE, "Authorization": f"Bearer {token}"}
    url = f"{env_url}/api/data/v9.2/{entity_set}?$select={quote(select, safe=',')}"
    if filter_expr:
        url += f"&$filter={quote(filter_expr, safe='')}"

    all_records = []
    collection_url = urlsplit(url)
    seen_urls = set()
    page = 0
    _start = time.perf_counter()
    while url:
        page += 1
        resp = _SESSION.get(url, headers=headers, timeout=120, verify=True)
        if resp.status_code == 401:
            _emit_api_call(entity_set, "read", _start, status=401)
            raise AuthExpiredError(response=resp)
        if resp.status_code >= 400:
            # Emit the failed read before raising so 403/500 etc. show up in the
            # api-error metrics alongside create/update/delete/get failures.
            _emit_api_call(entity_set, "read", _start, status=resp.status_code)
        raise_api_error(resp, resource_name=entity_set, operation="read")
        try:
            data = resp.json()
            if strict_collection:
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("value"), list)
                    or any(not isinstance(record, dict) for record in data["value"])
                ):
                    raise ValueError(f"{entity_set} returned an invalid collection.")
                seen_urls.add(url)
                next_link = data.get("@odata.nextLink")
                if next_link is not None:
                    if not isinstance(next_link, str) or not next_link.strip():
                        raise ValueError(f"{entity_set} returned an invalid continuation.")
                    continuation = urlsplit(next_link)
                    if (
                        continuation.scheme != "https"
                        or continuation.netloc.casefold() != collection_url.netloc.casefold()
                        or continuation.path != collection_url.path
                        or continuation.fragment
                    ):
                        raise ValueError(f"{entity_set} returned an invalid continuation.")
                    if next_link in seen_urls:
                        raise ValueError(f"{entity_set} returned a repeated continuation.")
        except ValueError as exc:
            _emit_api_call(entity_set, "read", _start, error=exc)
            raise
        records = data.get("value", [])
        all_records.extend(records)
        url = data.get("@odata.nextLink")
        if page == 1:
            print(f"  Page {page}: {len(records)} records", end="")
        elif records:
            print(f" -> Page {page}: {len(records)}", end="")

    print(f" -> Total: {len(all_records)}")
    _emit_api_call(entity_set, "read", _start, status=200)
    return all_records


def retrieve_shared_principals_and_access(env_url, token, bot_id):
    """Return the principals a Dataverse ``bot`` record is shared with.

    Calls the documented Dataverse Web API function
    ``RetrieveSharedPrincipalsAndAccess(Target=bots(<bot_id>))``. Copilot
    Studio "Share" writes to the underlying ``bot`` record's sharing, so
    this is the supported source for "who is this agent shared with"
    (the sharing pane's own data). Returns the parsed JSON, whose
    ``PrincipalAccesses`` is a list of
    ``{"AccessMask", "Principal": {"@odata.type", "ownerid"}}`` — the
    ``@odata.type`` discriminates ``systemuser`` vs ``team`` and
    ``ownerid`` is the principal's id.

    Used by FlightCheck LIC-FLOW-002 (shared-user license verification)
    and by the cassette recorder. The Target is passed as a parameter
    alias holding an @odata.id entity reference — the documented Web API
    invocation pattern for a function taking a crmbaseentity parameter.

    Docs: https://learn.microsoft.com/power-apps/developer/data-platform/webapi/reference/retrievesharedprincipalsandaccess
    """
    _validate_https_url(env_url)
    target = quote(json.dumps({"@odata.id": f"bots({bot_id})"}), safe="")
    url = (
        f"{env_url}/api/data/v9.2/RetrieveSharedPrincipalsAndAccess"
        f"(Target=@t)?@t={target}"
    )
    headers = {**HEADERS_BASE, "Authorization": f"Bearer {token}"}
    resp = _SESSION.get(url, headers=headers, timeout=120, verify=True)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    resp.raise_for_status()
    return resp.json()


def dataverse_get(env_url, token, path, params=None):
    """GET a Dataverse Web API endpoint that is not a paged table query.

    Use this for function calls (e.g. ``WhoAmI()``) and single-record reads
    (e.g. ``usersettingscollection({systemuserid})``) where ``query_all`` does
    not fit — ``query_all`` always appends ``$select`` and follows
    ``@odata.nextLink``.

    Parameters
    ----------
    env_url : str
        Base environment URL (e.g. ``https://contoso.crm.dynamics.com``).
    token : str
        Dataverse bearer token.
    path : str
        Path relative to ``/api/data/v9.2/`` (no leading slash). Example:
        ``"WhoAmI()"`` or ``"usersettingscollection(11111111-...)``.
    params : dict | None
        Optional querystring parameters (e.g. ``{"$select": "_preferredsolution_value"}``).

    Returns
    -------
    dict
        Parsed JSON response body.

    Raises
    ------
    AuthExpiredError
        If the response is 401.
    requests.HTTPError
        For other non-2xx responses (raised via ``raise_for_status``).
    """
    _validate_https_url(env_url)
    # Catch developer mistakes where the absolute base path is passed in.
    # `.lstrip('/')` below would silently strip a leading slash; without
    # these asserts, `'/api/data/v9.2/WhoAmI()'` becomes a double-prefixed
    # URL and `'api/data/v9.2/WhoAmI()'` becomes a malformed one. The doc
    # says "path relative to /api/data/v9.2/" — enforce it.
    assert not path.startswith("/"), (
        f"dataverse_get path must be relative to /api/data/v9.2/ "
        f"(no leading slash), got: {path!r}"
    )
    assert not path.lower().startswith("api/data/"), (
        f"dataverse_get path must be relative to /api/data/v9.2/ "
        f"(do not include it), got: {path!r}"
    )
    headers = {**HEADERS_BASE, "Authorization": f"Bearer {token}"}
    url = f"{env_url}/api/data/v9.2/{path.lstrip('/')}"
    _start = time.perf_counter()
    resp = _SESSION.get(url, headers=headers, params=params, timeout=60, verify=True)
    _emit_api_call(path.split("(")[0], "read", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    resp.raise_for_status()
    return resp.json()


def execute_action(env_url, token, action_name, data):
    """Execute an unbound Dataverse Web API action via POST."""
    _validate_https_url(env_url)
    if not action_name or "/" in action_name:
        raise ValueError("action_name must be a non-empty unbound action name")
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    url = f"{env_url}/api/data/v9.2/{action_name}"
    _start = time.perf_counter()
    resp = _SESSION.post(
        url,
        headers=headers,
        json=data,
        timeout=60,
        verify=True,
    )
    _emit_api_call(action_name, "execute", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=action_name, operation="execute")
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}


def update_record(env_url, token, entity_set, record_id, data):
    """Update a single Dataverse record via PATCH.

    Note: optimistic-concurrency etag support was removed in round-3 review
    (the parameter was plumbed but no call site used it - half-built
    protection is worse than no protection). Re-add when push.py is wired to
    capture and pass the @odata.etag annotation from the original GET.
    """
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    url = f"{env_url}/api/data/v9.2/{entity_set}({record_id})"
    _start = time.perf_counter()
    resp = _SESSION.patch(url, headers=headers, json=data, timeout=60, verify=True)
    _emit_api_call(entity_set, "update", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=entity_set, operation="update")
    return True


_ENTITY_ID_RE = re.compile(r"\(([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                           r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\)\s*$")


def _entity_id_from_header(entity_id_header):
    """Parse the record GUID from a Dataverse ``OData-EntityId`` header.

    The header is the created record's canonical URL, e.g.
    ``https://org.crm.dynamics.com/api/data/v9.2/workflows(<guid>)``. Returns
    the GUID string, or ``None`` if the header is missing/unparseable.
    """
    if not entity_id_header:
        return None
    match = _ENTITY_ID_RE.search(entity_id_header)
    return match.group(1) if match else None


def _primary_id_key(entity_set):
    """Derive a Dataverse primary-key column name from an entity-set name.

    Dataverse entity sets are the plural logical name and the primary key is
    ``{logicalname}id`` (``workflows`` → ``workflowid``, ``botcomponents`` →
    ``botcomponentid``, ``connectionreferences`` → ``connectionreferenceid``).
    """
    singular = entity_set[:-1] if entity_set.endswith("s") else entity_set
    return f"{singular}id"


def create_record(env_url, token, entity_set, data):
    """Create a new Dataverse record via POST. Returns the new record ID.

    The new record's GUID is read from the ``OData-EntityId`` response header
    (``{env}/api/data/v9.2/{entity_set}({guid})``), which Dataverse returns on
    every create regardless of entity set or ``Prefer`` header. This is the
    entity-agnostic source: a ``workflows`` create has primary key
    ``workflowid``, ``botcomponents`` has ``botcomponentid``,
    ``connectionreferences`` has ``connectionreferenceid`` — reading a single
    hard-coded body column silently returned ``None`` for every entity set
    except botcomponents. If the header is absent, fall back to the
    representation body, trying the entity-specific primary-key column (derived
    from ``entity_set``) and then the generic ``id``.
    """
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    url = f"{env_url}/api/data/v9.2/{entity_set}"
    _start = time.perf_counter()
    resp = _SESSION.post(url, headers=headers, json=data, timeout=60, verify=True)
    _emit_api_call(entity_set, "create", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=entity_set, operation="create")

    header_id = _entity_id_from_header(resp.headers.get("OData-EntityId"))
    if header_id:
        return header_id

    try:
        result = resp.json()
    except ValueError:
        return None
    return result.get(
        _primary_id_key(entity_set),
        result.get("botcomponentid", result.get("id")),
    )


def associate_ref(env_url, token, entity_set, record_id, nav_property,
                  target_entity_set, target_id):
    """Create a Dataverse N:N association via a ``/$ref`` POST.

    Links ``{entity_set}({record_id})`` to ``{target_entity_set}({target_id})``
    through the collection-valued navigation property ``nav_property`` by
    POSTing an ``@odata.id`` pointer. Dataverse returns ``204 No Content`` on
    success. The ADK use is ``botcomponent_workflow`` — associating a
    system-topic botcomponent with the workflow it invokes so Copilot Studio's
    publish validator can resolve the flow reference. Returns ``True``.

    A raw create against the intersect entity set fails; the association must
    go through ``/$ref``.
    """
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    url = f"{env_url}/api/data/v9.2/{entity_set}({record_id})/{nav_property}/$ref"
    body = {
        "@odata.id": f"{env_url}/api/data/v9.2/{target_entity_set}({target_id})",
    }
    _start = time.perf_counter()
    resp = _SESSION.post(url, headers=headers, json=body, timeout=60, verify=True)
    _emit_api_call(f"{entity_set}/{nav_property}", "associate", _start,
                   status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=f"{entity_set}/{nav_property}",
                    operation="associate")
    return True


def publish_bot(env_url, token, bot_id):
    """Publish a Copilot Studio bot via the ``PvaPublish`` bound action.

    Pushed botcomponent (topic) changes only go live in the test pane and
    runtime after the bot is published — Dataverse writes alone don't take
    effect. (Flow ``clientdata`` edits are live immediately and don't need
    this.) ``PvaPublish`` is bound to the ``bot`` entity, so the bot is
    addressed via the URL binding rather than a body parameter. Returns
    ``True``.
    """
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    url = (
        f"{env_url}/api/data/v9.2/bots({bot_id})"
        "/Microsoft.Dynamics.CRM.PvaPublish"
    )
    _start = time.perf_counter()
    resp = _SESSION.post(url, headers=headers, json={}, timeout=300, verify=True)
    _emit_api_call("PvaPublish", "publish", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name="bot", operation="publish")
    return True


def record_exists(env_url, token, entity_set, record_id, id_key):
    """Return whether a Dataverse record exists, via a lightweight GET.

    A GET on a missing record returns a clean ``404`` (``0x80040217`` "Entity …
    Does Not Exist"), so existence can be probed unambiguously — unlike a PATCH
    against a missing id, which returns an opaque ``400``. Used to detect a
    stale component-map id before attempting an update. Any non-404 error
    (other than ``401`` → :class:`AuthExpiredError`) propagates.
    """
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
    }
    url = f"{env_url}/api/data/v9.2/{entity_set}({record_id})?$select={id_key}"
    _start = time.perf_counter()
    resp = _SESSION.get(url, headers=headers, timeout=60, verify=True)
    _emit_api_call(entity_set, "exists", _start, status=resp.status_code)
    if resp.status_code == 404:
        return False
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=entity_set, operation="read")
    return True


def delete_record(env_url, token, entity_set, record_id):
    """Delete a single Dataverse record."""
    _validate_https_url(env_url)
    headers = {
        **HEADERS_BASE,
        "Authorization": f"Bearer {token}",
    }
    url = f"{env_url}/api/data/v9.2/{entity_set}({record_id})"
    _start = time.perf_counter()
    resp = _SESSION.delete(url, headers=headers, timeout=60, verify=True)
    _emit_api_call(entity_set, "delete", _start, status=resp.status_code)
    if resp.status_code == 401:
        raise AuthExpiredError(response=resp)
    raise_api_error(resp, resource_name=entity_set, operation="delete")
    return True


def load_config():
    """Load .local/config.json. Returns the parsed dict or exits on error.

    Gates on `configVersion`: if the on-disk version doesn't match
    `EXPECTED_CONFIG_VERSION`, exits with a clear instruction to re-run
    setup. This catches the case where a kit upgrade changed the schema
    and a downstream script would otherwise KeyError on a missing field.
    """
    config_path = os.path.join(LOCAL_STATE_DIR, "config.json")
    if not os.path.exists(config_path):
        print(f"ERROR: {config_path} not found. Run /setup first.")
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    ver = cfg.get("configVersion", 0)
    if ver != EXPECTED_CONFIG_VERSION:
        print(
            f"ERROR: {config_path} is schema v{ver}, expected "
            f"v{EXPECTED_CONFIG_VERSION}. Run `/setup --refresh` to migrate."
        )
        sys.exit(1)
    return cfg


def is_connect_ready():
    """Return readiness for the active locally configured DA agent."""
    state_path = os.path.join(LOCAL_STATE_DIR, "setup", "config.json")
    config_path = os.path.join(LOCAL_STATE_DIR, "config.json")
    if not os.path.exists(state_path) or not os.path.exists(config_path):
        return False
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(
            "ERROR: Could not read DA workspace state at "
            f"{state_path} and {config_path}: "
            f"{exc}. Run /setup again."
        )
        sys.exit(1)
    if state.get("schema_version") != 4:
        return False
    agents = state.get("agents")
    active_slug = config.get("activeAgent")
    if not isinstance(agents, dict) or not isinstance(active_slug, str):
        return False
    return any(
        isinstance(agent_state, dict)
        and isinstance(agent_state.get("agent"), dict)
        and agent_state["agent"].get("workspace_slug") == active_slug
        and agent_state.get("connect_ready") is True
        for agent_state in agents.values()
    )
