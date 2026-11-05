# Design: Invoking the Employee Self Service Declarative Agent from Copilot Cowork through a Plugin

## 1. Document Status

- **Status:** Proposed
- **Audience:** Copilot Cowork, Employee Self Service (ESS) Declarative Agent, Work IQ, and platform engineering teams
- **Primary scenario:** Copilot Cowork invokes the ESS Declarative Agent as part of a larger Cowork task
- **Recommended integration:** Cowork plugin with a remote MCP connector that calls the ESS Declarative Agent through Work IQ A2A

## 2. Executive Summary

Copilot Cowork needs a way to delegate specialized HR/IT/benefits/policy work to the existing Microsoft 365 ESS Declarative Agent and consume the result as part of a broader Cowork task.

The proposed design exposes the ESS Declarative Agent as a tool through a Cowork plugin, consisting of:

- A **skill** that teaches Cowork when and how to use the capability.
- A **connector** backed by a remote Model Context Protocol (MCP) server.
- An **MCP tool implementation** that invokes the ESS agent using the Work IQ SDK over A2A.

Architecture:

```
User → Cowork → Cowork Plugin → MCP Connector → Remote MCP Gateway → Work IQ / A2A → ESS Declarative Agent → Cowork
```

- The **plugin** is the packaging and distribution boundary. It lives in this repo (worktree `users/rarame/Coworkplugin`).
- The **remote MCP server (gateway)** is the executable integration boundary. It is a separate, independently deployed service — not part of this repo.
- The **ESS Declarative Agent** remains independently deployed (in ESSVivaCopilot) and continues to own its specialized instructions, knowledge, and actions.

Confirmed during design review: MCP is the only connector mechanism available to a custom Cowork plugin today (`agentConnectors[].toolSource.remoteMcpServer`). A skill alone cannot execute a call — it is prompt guidance only. There is no non-MCP path for a custom plugin to invoke an external agent, so the MCP gateway is required, not optional.

## 3. Problem Statement

Cowork needs to delegate specialized tasks, such as HR, IT, benefits, or policy questions, to the existing ESS Declarative Agent and consume its response while continuing the larger Cowork workflow.

Desired logical flow:

```
User request → Cowork plans task → Cowork identifies ESS subtask → Cowork invokes ESS Agent
  → ESS Agent performs specialized analysis → Result returns to Cowork → Cowork continues overall task
```

Conceptually, the desired capability resembles `invokeAgent(agent_id, request)`. Rather than coupling Cowork directly to a particular agent implementation, this design introduces a plugin and MCP boundary.

## 4. Goals

- Allow Cowork to invoke the ESS Agent during a Cowork task.
- Package the capability as a reusable Cowork plugin.
- Use MCP as the executable capability boundary.
- Invoke the ESS Agent using Work IQ and A2A.
- Preserve the ESS Agent as the owner of HR/IT/benefits-analysis behavior.
- Avoid duplicating ESS Agent instructions inside Cowork.
- Return predictable results to Cowork.
- Support delegated identity.
- Enforce authorization and tenant boundaries.
- Provide telemetry and auditability.
- Minimize context passed between agents.
- Be extensible to additional Declarative Agents later.

## 5. Non-Goals

- Modify the Cowork runtime.
- Reimplement the ESS Agent inside Cowork.
- Reimplement the ESS Agent inside the MCP server.
- Execute arbitrary code from a Cowork skill.
- Allow Cowork to invoke arbitrary agent IDs.
- Replace Declarative Agent-to-Declarative Agent orchestration.
- Pass the entire Cowork conversation to the ESS Agent.
- Allow the MCP service to bypass user permissions.

## 6. Key Architectural Distinctions

### 6.1 Agent availability vs. agent invocation

A Declarative Agent being available to a user does not necessarily imply that another agent can invoke it programmatically. This design focuses specifically on Cowork → Declarative Agent programmatic invocation.

### 6.2 Plugin vs. Connector

The plugin is the Cowork-facing package: instructions and tool declarations that expose the ESS Agent to Cowork. The connector provides the actual executable capability, communicating with a remote MCP server.

### 6.3 Skill vs. Executable Tool

The skill should teach Cowork:

- when to use the ESS Agent;
- what information it requires;
- what context should/shouldn't be passed;
- how responses should be interpreted;
- when user confirmation is required.

The skill should **not** contain the Work IQ invocation implementation — executable behavior belongs in the MCP tool.

### 6.4 Cowork-to-DA vs. DA-to-DA

Declarative Agent connected-agent scenarios (Parent DA → Worker DA) are a separate orchestration pattern from this design's Cowork → Plugin → MCP → Work IQ/A2A → Declarative Agent flow.

## 7. Proposed Architecture

```
+----------------------------+
| User                       |
+-------------+--------------+
              |
              v
+----------------------------+
| Copilot Cowork             |
| - Understand request       |
| - Plan overall task        |
| - Select ESS Agent tool    |
| - Consume returned result  |
+-------------+--------------+
              |
              v
+----------------------------+
| ESS Cowork Plugin          |
| Skill                      |
| - Invocation guidance      |
| - Context requirements     |
| - Response handling        |
| Connector                  |
| - Remote MCP endpoint      |
+-------------+--------------+
              |
              v
+----------------------------+
| ESS MCP Gateway            |
| Tool: ask_employee_        |
|       self_service         |
| - Validate input           |
| - Authenticate caller      |
| - Apply authorization      |
| - Apply policy             |
| - Call Work IQ SDK         |
| - Normalize response       |
| - Emit telemetry           |
+-------------+--------------+
              |
              v
+----------------------------+
| Work IQ SDK / A2A          |
| - Resolve agent            |
| - Establish A2A client     |
| - Send request             |
| - Receive response         |
+-------------+--------------+
              |
              v
+----------------------------+
| ESS Declarative Agent      |
| - Specialized prompt       |
| - Knowledge                |
| - Actions/tools            |
| - HR/IT/benefits analysis  |
+----------------------------+
```

## 8. End-to-End Flow

1. **User request** — e.g., "Help me understand my benefits options and prepare a comparison."
2. **Cowork planning** — decomposes the task, identifies the ESS-specialist portion.
3. **Tool selection** — using the plugin skill, Cowork determines the ESS Agent should handle the specialist portion.
4. **Context preparation** — Cowork builds a minimized request: exact question, relevant context, relevant policy/category scope, expected response style.
5. **MCP invocation** — Cowork invokes `ask_employee_self_service` through the plugin's MCP connector.
6. **Gateway validation** — validates input, authenticates caller, verifies tenant configuration, authorizes, applies data-handling policy, constructs the ESS Agent request.
7. **Work IQ invocation** — the gateway uses Work IQ to establish access to the configured ESS Declarative Agent.
8. **A2A request** — delivered to the ESS Agent through A2A.
9. **ESS Agent execution** — performs the specialist work using its instructions, knowledge, tools, and actions.
10. **Response normalization** — the gateway normalizes the result into the plugin contract.
11. **Cowork continuation** — Cowork incorporates the specialist result and continues the larger task.

## 9. Plugin Design

```
ess-cowork-plugin/
|-- manifest.json
|-- skills/
|   `-- employee-self-service/
|       `-- SKILL.md
`-- connector/
    `-- remote-mcp-configuration.json
```

The exact manifest format follows the Cowork plugin schema (M365 Unified App Manifest, `agentSkills[]` + `agentConnectors[]`).

## 10. Employee Self Service Skill

The skill controls orchestration behavior rather than implementing Work IQ directly.

Responsibilities — instruct Cowork to:

- use the ESS Agent for appropriate HR/IT/benefits/policy scenarios;
- formulate a specific question;
- collect the minimum necessary context;
- provide category/policy scope when known;
- avoid sending irrelevant conversation context;
- preserve citations returned by the ESS Agent;
- preserve qualifications and uncertainty;
- distinguish specialist analysis from Cowork synthesis;
- request confirmation before consequential actions (e.g., submitting a request, changing an HR record).

Example skill guidance:

```markdown
# Employee Self Service

Use the Employee Self Service Agent when the current task requires specialized:

- HR policy or benefits analysis;
- IT support or access requests;
- payroll or time-off questions;
- workplace policy interpretation.

Before invoking the ESS Agent:

1. Identify the specific question.
2. Gather only information relevant to the question.
3. Include category or policy scope when known.
4. Do not send unrelated conversation history.

After receiving the response:

1. Preserve important qualifications.
2. Preserve source references and citations.
3. Clearly distinguish specialist analysis from Cowork synthesis.
4. Use the response as an input to the broader task.
5. Require confirmation before consequential actions.
```

## 11. MCP Tool Design

The initial version uses a narrow tool, `ask_employee_self_service`, rather than a generic `invoke_agent(agent_id)`. This is an important security and governance boundary: Cowork should not be able to dynamically select arbitrary Declarative Agents through this connector.

## 12. MCP Tool Contract (Input)

```json
{
  "name": "ask_employee_self_service",
  "description": "Send a scoped HR, IT, benefits, or workplace-policy question to the Employee Self Service Declarative Agent.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "question": {
        "type": "string",
        "description": "The specific HR, IT, benefits, or policy question."
      },
      "context": {
        "type": "string",
        "description": "Only the context required to answer the question."
      },
      "category": {
        "type": "string",
        "description": "Optional category or policy scope (e.g., HR, IT, benefits)."
      },
      "response_format": {
        "type": "string",
        "enum": ["summary", "structured_analysis"],
        "default": "structured_analysis"
      }
    },
    "required": ["question"]
  }
}
```

## 13. Response Contract

```json
{
  "status": "success",
  "answer": "...",
  "summary": "...",
  "considerations": ["..."],
  "recommended_next_steps": ["..."],
  "citations": [{ "title": "...", "url": "..." }],
  "agent": { "name": "EmployeeSelfService", "request_id": "..." },
  "warnings": ["Specialist review may be required."]
}
```

The gateway must not fabricate structure the ESS Agent did not actually return. Unsupported fields should be omitted or returned empty.

## 14. Work IQ / A2A Integration

The MCP gateway isolates Work IQ integration behind a small adapter (conceptual sketch):

```python
from workiq_sdk import AuthProvider, WorkIQClientImpl


class DelegatedAuthProvider(AuthProvider):
    def __init__(self, token_provider):
        self._token_provider = token_provider

    async def get_access_token(self, force_refresh=False):
        return await self._token_provider.get_token(force_refresh=force_refresh)


class EssAgentClient:
    def __init__(self, agent_id, auth_provider):
        self._agent_id = agent_id
        self._auth_provider = auth_provider
        self._client = None

    async def initialize(self):
        self._client = await WorkIQClientImpl.for_agent_id(
            self._agent_id, self._auth_provider
        )

    async def ask(self, question, context=None):
        if self._client is None:
            await self.initialize()

        prompt = question
        if context:
            prompt = f"Question:\n{question}\n\nRelevant context:\n{context}"

        result = await self._client.ask(prompt)
        return result.response
```

The actual Work IQ SDK interfaces must be validated against the version available in the target environment before implementation.

## 15. MCP Implementation (Conceptual)

```python
ESS_AGENT_ID = "configured-server-side-agent-id"


async def ask_employee_self_service(
    question, context=None, category=None, response_format="structured_analysis"
):
    validate_question(question)
    validate_context_size(context)

    request = build_scoped_request(
        question=question,
        context=context,
        category=category,
        response_format=response_format,
    )

    client = await get_ess_client_for_current_user()
    answer = await client.ask(request)

    return {
        "status": "success",
        "answer": answer,
        "agent": {"name": "EmployeeSelfService"},
    }
```

## 16. Fixed Agent Routing

The ESS Agent ID is configured server-side in the gateway. Cowork never supplies `agent_id` as an MCP parameter:

```
Cowork → ask_employee_self_service → server configuration → ESS Agent ID
```

This prevents the MCP server from becoming an unrestricted proxy capable of invoking arbitrary agents.

## 17. Authentication

Preferred identity model: when the ESS Agent accesses Microsoft 365 information on behalf of the user, delegated user identity is maintained throughout the flow:

```
Cowork user → Plugin authentication → MCP gateway → Delegated/OBO identity → Work IQ → ESS Agent
```

**Resolved during implementation:** this is a single Entra app registration, not two. On-Behalf-Of requires the inbound assertion token's audience to match the app performing the OBO exchange, so the app Cowork requests a token for (via its `OAuthPluginVault` connector) and the app the gateway uses to run the OBO exchange to Work IQ must be the same registration — it exposes an `access_as_user` scope (what Cowork authenticates against) and holds the admin-consented `WorkIQAgent.Ask` delegated permission (what the OBO exchange trades that token for). Splitting these into two registrations, as an earlier draft of this design assumed, breaks silently: Cowork surfaces it only as a generic tool-call "server error," not an auth-specific one. See `sources/dev/tools/EssMcpGateway/DEPLOYMENT.md` (ESSVivaCopilot repo) for the concrete, deployed configuration.

## 18. Authorization

The MCP gateway must verify:

- the user is authenticated;
- the user may invoke the ESS Agent;
- the current tenant is enabled;
- the ESS Agent is approved for the tenant;
- requested operations fall within the connector's scope;
- downstream access remains constrained by user permissions.

The gateway must not expand the user's Microsoft 365 permissions.

## 19. Token Handling

- Never log bearer tokens.
- Use approved secret management.
- Validate token issuer, audience, tenant, application identity.
- Cache tokens only within their valid lifetime.
- Use least-privilege scopes.

Agent ID, tenant configuration, client IDs, scopes, endpoints, and policy configuration remain server-side.

## 20. Context Handling

Cowork may have substantially more context than the ESS Agent needs. Apply context minimization.

**Pass:** the exact specialist question, relevant document excerpts, relevant facts, category/policy scope, response-format requirements.

**Do not automatically pass:** the full Cowork conversation, unrelated files/emails/Teams messages, internal planning information, secrets, credentials, access tokens.

## 21. Large Document Handling

Prefer document references, relevant extracted sections, or bounded context over passing an entire large document through a single A2A message. The gateway enforces maximum request sizes and returns an actionable error for oversized requests rather than silently truncating.

## 22. Reliability — Error Categories

| Category | Example | Behavior |
| --- | --- | --- |
| Validation | Missing question | Non-retryable |
| Oversized input | Context exceeds limit | Non-retryable |
| Authentication | Expired token | Refresh once if supported |
| Authorization | User cannot access agent | Non-retryable |
| Agent discovery | Agent cannot be resolved | Retry only if transient |
| Throttling | Rate limit | Bounded retry |
| Network failure | Temporary service failure | Bounded retry |
| Timeout | Agent execution too long | Return timeout |
| Agent error | ESS Agent execution failure | Structured error |
| Policy block | Request violates policy | Non-retryable |

## 23. Retry Policy

Retry only transient network errors, service-unavailable responses, and supported throttling responses, using exponential backoff with jitter, a bounded retry count, and an overall request deadline. Do not retry invalid input, non-refreshable auth failures, authorization failures, policy blocks, or potentially consequential operations with unknown execution state.

## 24. Timeouts

Define separate timeouts for MCP processing, authentication, Work IQ initialization, agent discovery, A2A execution, and total connector operation. Returned errors include a correlation ID.

## 25. Security

- **Least privilege** — only request permissions required for the ESS Agent.
- **Fixed agent mapping** — do not accept arbitrary agent IDs.
- **Tenant isolation** — separate configuration, identity, caches, telemetry, requests.
- **Input validation** — validate all model-provided input.
- **Prompt injection protection** — treat retrieved document content as untrusted; it must not replace system-level policy, change authentication, select another agent, reveal credentials, or redirect the gateway to arbitrary endpoints.
- **Explicit approval** — require confirmation before sending messages, publishing content, accepting agreements, modifying systems of record, or other consequential actions.

## 26. Observability

Emit structured telemetry for: MCP tool, target agent, tenant, correlation ID, request ID, total latency, Work IQ initialization latency, A2A execution latency, success/failure, error category, retries, throttling, response size, policy decisions, consumption information.

Do not log prompts, document bodies, agent responses, or bearer tokens by default. Content logging requires an explicitly approved diagnostic mode with redaction and retention controls.

## 27. Deployment Architecture

Four independently managed pieces:

1. **ESS Declarative Agent** — specialist instructions, knowledge, actions, HR/IT/benefits analysis. Lives in ESSVivaCopilot, unchanged.
2. **ESS MCP Gateway** — exposes `ask_employee_self_service`; authentication, authorization, policy, Work IQ integration, A2A execution, response normalization, telemetry. New, separate service — not in this repo.
3. **Cowork Plugin** — plugin registration, ESS skill, remote MCP connector. Built in this repo/worktree.
4. **Configuration** — ESS agent ID, tenant settings, application configuration, Work IQ scopes, feature flags, policy configuration.

## 28. Environment Separation

Maintain separate Development, Test, and Production environments, each with its own plugin → gateway → ESS Agent chain. Development environments should not invoke production agents unless explicitly permitted.

## 29. Rollout Plan

1. **Work IQ Technical Spike** — validate SDK init, agent lookup, A2A invocation, delegated auth, response format, citation behavior, latency, failure handling.
2. **MCP Prototype** — implement `ask_employee_self_service` with fixed agent ID, validation, auth, authz, Work IQ integration, structured errors, basic telemetry.
3. **Cowork Plugin** — package skill, MCP connector, plugin manifest; validate discovery, tool selection, invocation, response consumption.
4. **Security Review** — token delegation, least privilege, tenant isolation, input validation, context minimization, prompt-injection handling, telemetry, data retention.
5. **Limited Pilot** — restricted group; measure invocation success, latency, agent-selection accuracy, false invocation rate, user correction rate, failure categories.
6. **Production Hardening** — dashboards, alerts, SLOs, capacity controls, throttling, runbooks, rollback procedures.

## 30. Testing Strategy

- **Unit** — request validation, context construction, response parsing, error classification, retry classification, redaction, configuration handling.
- **Integration** — Work IQ auth, agent resolution, A2A invocation, expired tokens, authorization failures, throttling, timeouts, citations, malformed responses.
- **End-to-End** — Cowork discovers the ESS Agent; selects it for relevant requests and avoids it for unrelated ones; correct/unrelated context inclusion/exclusion; successful execution; results return through MCP; Cowork continues the task; consequential actions require confirmation.
- **Adversarial** — prompt injection in documents, attempts to modify the agent ID, cross-tenant requests, credential exposure attempts, excessive context, malformed A2A responses, excessive invocation attempts, instruction injection through ESS Agent output.

## 31. Alternatives Considered

1. **Python directly inside the Cowork skill** — Reject. The skill should describe orchestration behavior, not serve as the Work IQ runtime.
2. **Native Cowork agent invocation** (`invokeAgent(agentId)`) — Not currently available; this design preserves a future migration path if/when such a native contract exists.
3. **Reimplement the ESS Agent in MCP** — Reject. Creates duplication between agent instructions, MCP implementation, and knowledge configuration that would drift over time.
4. **Convert the ESS Agent entirely into a Cowork skill** — Not appropriate; the ESS Agent has substantial independently managed knowledge, actions, instructions, and governance configuration.
5. **Parent Declarative Agent (DA-to-DA)** — Addresses Agent-to-Agent orchestration inside the Declarative Agent ecosystem, but Cowork would still need a supported way to invoke the parent agent programmatically.

## 32. Risks and Mitigations

| Risk | Mitigation |
| --- | --- |
| Work IQ API changes | Isolate SDK usage behind adapter |
| Cowork over-invokes the ESS Agent | Narrow tool description and skill guidance |
| Excessive context transfer | Context minimization and size limits |
| Cross-tenant misuse | Tenant-scoped configuration |
| Identity delegation failure | Validate authentication before plugin rollout |
| Agent response inconsistency | Conservative response normalization |
| Long execution times | Timeouts and latency budgets |
| Prompt injection | Treat retrieved content as untrusted |
| Output interpreted as authoritative advice | Preserve qualifications and require appropriate human review |
| Unexpected consumption | Rate limits, telemetry, quotas, policy |
| Arbitrary agent invocation | Fixed server-side agent ID |

## 33. Success Metrics

- **Reliability** — invocation success rate, timeout rate, Work IQ error rate, authentication failure rate.
- **Performance** — P50/P95/P99 latency.
- **Orchestration** — tool-selection precision, unnecessary invocation rate, missed invocation rate.
- **Quality** — user correction rate, citation preservation, specialist-review escalation rate.
- **Cost** — average consumption per invocation, average consumption per completed Cowork task, retries per successful request.
