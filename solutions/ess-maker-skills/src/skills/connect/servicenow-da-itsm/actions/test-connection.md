# Record current Test pane evidence

Ask the maker to run one privacy-safe ITSM request in the Copilot Studio Test
pane, for example **Show my open IT tickets**. The prompt must not contain a person's name,
email, employee ID, case number, case title, or other personal data.

Before opening Test, save the current authored draft. The Test evidence binds
the server-saved draft semantic identity and selected ServiceNow connection;
unsaved editor-buffer changes are not covered.

[Open Employee Self-Service (IT) in Copilot Studio]({COPILOT_STUDIO_AGENT_URL})

Use `links.copilotStudioAgent.url` from the provider inspection result.

Open the `Test` pane from this exact agent landing; do not invent a
tab-specific URL.

The maker decides whether the ServiceNow functionality worked correctly.
The maker's answer to the result question decides pass, fail, or untested.
Do not infer the outcome from a sample, an empty result, or a conversational
reply; record only what the maker chose.

Render the target link, saved-draft instruction, and privacy boundary above in the ordinary current-task reply after its controller-built lead-in, which is shown verbatim and already carries the ready message, the example request, and the finish-without-testing option. Do not restate or reword it, and do not add a "Required prompt" line. Then use this compact
result question:

<!-- visible-handoff-question:v1 -->
```json
[
  {
    "topic": "Test result",
    "header": "Did the request return the results you expected?",
    "question": "No need to share ticket contents.",
    "options": [
      { "label": "Yes" },
      { "label": "No" }
    ],
    "allowFreeformInput": false
  }
]
```

Record only an allowlisted prompt category and the maker's outcome.
Never store response text, case/ticket data, URLs, identifiers, or free-form
details:

```text
python scripts/connect_servicenow_da.py --provider servicenow-da-itsm --agent-slug {SELECTED_AGENT_SLUG} record-test --prompt-category list-my-open-it-tickets --result <pass-fail-untested-empty-or-unclear>
```

- **Yes:** record `--result pass`.
- **No:** when a Test pane screenshot or text the maker already shared shows what went wrong, skip the typed card and record `--result fail` directly with a generic failure category and note (see **Error, no answer, or a wrong answer** below). Otherwise do not record anything yet; ask what happened with one typed input
  card (`allowFreeformInput: true`, no options) whose title is the question
  sentence: "What did the request return?" Build it as the canonical
  question `{"topic": "Test result details", "header": "What did the request
  return?", "question": "What did the request return?", "options": [],
  "allowFreeformInput": true, "card": true}`, pass it through `adapt-question`, and call `ask_user` with the
  returned `askUserArguments` verbatim. Ask this card at most once per failure. Explain in the preceding chat message
  that the maker can also say they want to finish without testing. Then map
  the maker's typed reply:
  - **Empty result:** run the same command with `--result empty`. Nothing is recorded and the test stays open; show the `message` field of the command output verbatim as an ordinary reply. Never record pass or fail for an empty result. The maker's next answer can still be pass, fail, or untested, so ask the result question again and return `ACTION_RESULT = "waiting"`.
  - **Empty HR service areas (HR agent only):** when the maker says the HR service-area list is empty, run `empty-service-areas-handoff` and send its `chatMessage` verbatim; it records nothing, does not claim any role was checked, and the empty list alone is not proof of the cause. End the turn and follow `afterReply`.
  - **Test or Prod destination replies:** for a Test or Prod agent, a "later" reply, a result from another realm, an offer to reuse the Dev connection, a Dev run that was never tested, an empty result that matches what the maker expected, a reply that gives no result, or a Test-pane error saying no ServiceNow user matches the sign-in claim value, run `realm-reply-notice --realm {test|prod} --situation {pause|wrong-realm|dev-connection|dev-untested|empty-matches|no-result|identity-mismatch}` and send its `chatMessage` verbatim with nothing before or after it. It records nothing, so write no statement about what was or was not recorded. End the turn and follow `afterReply`.
  - **Follow-up diagnosis after a recorded failure:** run `test-failure-handoff` only when a failure has already been recorded (the first No answer is never routed here; it follows the No branch above) and the maker then returns asking what to check or with an administrator's reply, including when another ESS agent or Knowledge still works. Send its `chatMessage` verbatim, then ask its `pendingCard` (a free-text input card whose title is the question, or a Yes/No card when it asks whether the administrators confirmed a mapping review); it picks the first-agent, second-agent, existing-identity, or payroll wording itself, names another agent only when it is connected, records nothing, and never assumes a shared identity failure. Pass `--reported-claim` and `--reported-user-field` only when the supplied evidence actually names them. Follow `afterReply` after the card answer.
  - **Maker shares a Test pane screenshot or text (at any point in this step):** read it yourself, because the script cannot read images, and do not run `test-failure-handoff`. Say in one sentence what you saw, in generic words with no data from it (for example, "The agent replied that it couldn't complete the request."), then ask the Yes/No result question once. The maker stays the authority: **Yes** records `--result pass`; **No** records the failure below directly, without the typed card, because the screenshot or text already shows what went wrong. Never copy response text, names, case/ticket data, URLs, or identifiers from the screenshot into the command, the state, or the reply.
  - **Error, no answer, or a wrong answer:** record `--result fail`. Add `--failure-category` only when what the maker shared clearly shows one of `authentication`, `permission`, `connector`, `no-answer` (the agent returned nothing), `wrong-content` (the agent answered, but not with what was expected), or `unexpected` (an error that fits none of these); otherwise leave it out. Add `--failure-note "<short generic summary>"` (at most 140 characters, no emails, URLs, identifiers, case/ticket numbers, or quoted text; the command rejects those). Show the `message` field of the command output verbatim as an ordinary reply: it says what was recorded and gives one next step, or, when the failure is recorded again, stops repeating the test and lists what to send to the support contact. Do not show the checklist again, do not ask the maker to run the same test again yourself, and never say the integration works. Only when the maker also reports the actual saved metadata URL and it contains `/v2.0`, run `metadata-url-handoff --metadata-url "<reported URL>"` and send its `chatMessage` verbatim; never infer that diagnosis from a generic failure.
  - **Finish without testing:** record `--result untested`, then show the `message` field of the command output verbatim as an ordinary reply. Do not claim the integration is connected or working, do not run final validation, and do not show the final success message. The test stays open, so the next Connect run resumes at the Test-pane request. The Test step is only reached after the earlier setup steps are complete, so no setup blocker is outstanding at this point.
- If the maker replies in chat with only "Done" or an unclear answer instead of using the question, run the same command with `--result unclear`, show the `message` field verbatim as an ordinary reply (it is the clarifying question; in the existing sign-in setup mode it ends with the secrets caveat), and do not record evidence.
- While the question is unanswered, the test is not performed or the maker is
  not ready, return `ACTION_RESULT = "waiting"` and do not record evidence.

Do not infer success from topic, credential, binding, or historical publish
health. A current passing result completes the ServiceNow Connect lifecycle;
publishing is a separate user action outside Connect.
Return `ACTION_RESULT = "recorded"` after current evidence is recorded. If the
question tool is unavailable or the maker has not responded, return
`ACTION_RESULT = "waiting"`. Ask the typed "What did the request return?" card
at most once per failure. Do not ask a second failure-classification
question.
