---
name: employee-self-service
description: |
  Delegates HR, IT, benefits, and workplace-policy questions to the Employee
  Self Service Declarative Agent (Core) through a remote MCP connector.
  Use when the user asks to "check my benefits", "look up an HR policy",
  "help with an IT request", "what's the policy on...", "submit a time-off
  question", or any task with a specialist HR/IT/benefits sub-question.
license: MIT
metadata:
  author: Employee Self Service
  version: "1.0"
---

# Employee Self Service

Use the Employee Self Service Agent when the current task requires specialized:

- HR policy or benefits analysis
- IT support or access requests
- payroll or time-off questions
- workplace policy interpretation

This skill only describes *when* and *how* to invoke the agent. The actual
call is made through the `ask_employee_self_service` tool exposed by this
plugin's MCP connector — do not attempt to answer these questions yourself
from general knowledge.

## Before invoking the tool

1. Identify the specific question. Rephrase vague user requests into one
   precise HR/IT/benefits/policy question.
2. Gather only the information relevant to that question (e.g. a specific
   policy name, an account or request type, a relevant date range).
3. Provide `category` (HR, IT, or benefits) when it's known.
4. Do not send the full Cowork conversation, unrelated files, unrelated
   emails or Teams messages, or any secrets/credentials as `context`.

## Calling the tool

Call `ask_employee_self_service` with:

- `question` — the specific question (required)
- `context` — only the minimum necessary supporting detail
- `category` — `HR`, `IT`, or `benefits` when known
- `response_format` — `structured_analysis` by default; use `summary` only
  when the user explicitly wants a short answer

## After receiving the response

1. Preserve important qualifications and uncertainty the agent returned —
   do not state its findings more confidently than it did.
2. Preserve citations and source references verbatim.
3. Clearly distinguish the Employee Self Service Agent's specialist answer
   from your own synthesis when presenting the combined result.
4. Use the response as an input to the broader task, not as the final
   answer on its own, unless the user's request was only this question.
5. Require explicit user confirmation before taking any consequential
   action the response suggests (e.g. submitting a request, changing a
   record, sending a message) — this skill and tool only retrieve
   information, they do not perform actions.

## What not to do

- Do not fabricate an HR/IT/benefits answer yourself when this tool is
  available — delegate it.
- Do not pass the entire conversation history as `context`.
- Do not ask about agents, topics, or IDs other than Employee Self Service
  through this tool.
