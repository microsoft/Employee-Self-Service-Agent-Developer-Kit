import { z } from 'zod';
import { cardAttachmentsSchema } from './adaptive-cards';

export const agentSchema = z.object({
  agentId: z.string().min(1).max(4096),
  name: z.string().max(512),
  provider: z.string().max(512)
});
export type Agent = z.infer<typeof agentSchema>;
export function displayAgentName(agent: Agent): string {
  return agent.name.trim() || agent.agentId;
}

export const failureCodeSchema = z.enum([
  'invalid_request', 'unsupported_activity', 'forbidden', 'session_expired',
  'not_found', 'busy', 'duplicate_activity', 'chat_replaced', 'new_chat_required',
  'limit_reached', 'auth_required', 'access_denied',
  'auth_failed', 'auth_exchange_failed', 'auth_identity_failed', 'auth_cancelled', 'auth_expired', 'auth_port_busy',
  'conversation_unavailable', 'conversation_endpoint_unavailable', 'conversation_creation_failed', 'conversation_mismatch', 'rate_limited',
  'capability_missing', 'workiq_error', 'workiq_unavailable', 'timeout',
  'malformed_response', 'network_error', 'agent_not_allowed', 'auth_configuration',
  'auth_scope_missing'
]);
export type FailureCode = z.infer<typeof failureCodeSchema>;

export const workiqOperationSchema = z.enum([
  'agent_discovery', 'conversation_creation', 'chat_stream'
]);
export type WorkiqOperation = z.infer<typeof workiqOperationSchema>;
export const serviceErrorCodeSchema = z.string().max(64).regex(/^(?:[A-Za-z][A-Za-z_]*|AADSTS\d{4,10})$/);
export const serviceRequestIdSchema = z.string().regex(/^(?:[a-f\d]{32}|[a-f\d]{8}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{12})$/i);
export const responseFieldSchema = z.enum([
  'id', 'agentId', 'name', 'provider', 'messages', '@odata.type', 'text', 'attributions',
  'providerDisplayName', 'seeMoreWebUrl', 'references', 'targetLink', 'isCitedInResponse',
  'adaptiveCards', 'type', 'version', 'fallbackText', 'results', 'sourceAdaptiveCard', 'content', 'contentType', '*'
]);
export const responseValidationSchema = z.object({
  stage: z.enum([
    'response_headers', 'json_body', 'agent_catalog', 'conversation_creation',
    'stream_framing', 'stream_event', 'stream_json', 'snapshot', 'completion'
  ]),
  reason: z.enum([
    'missing_body', 'unexpected_content_type', 'invalid_utf8', 'invalid_json', 'read_failed',
    'size_limit', 'incomplete_frame', 'unsupported_event', 'invalid_terminal_event',
    'schema_mismatch', 'duplicate_ids', 'identity_mismatch', 'empty_answer'
  ]),
  eventType: z.enum(['message', 'done', 'error', 'other']).optional(),
  issues: z.array(z.object({
    path: z.array(responseFieldSchema).max(8),
    code: z.enum([
      'invalid_type', 'too_big', 'too_small', 'invalid_format', 'not_multiple_of',
      'unrecognized_keys', 'invalid_union', 'invalid_key', 'invalid_element', 'invalid_value', 'custom'
    ])
  })).max(4).optional()
});
export type ResponseValidation = z.infer<typeof responseValidationSchema>;
export const workiqDiagnosticSchema = z.object({
  operation: workiqOperationSchema,
  httpStatus: z.number().int().min(200).max(599),
  streamEvent: z.literal('error').optional(),
  occurredAt: z.string().datetime(),
  clientRequestId: z.string().uuid(),
  requestId: serviceRequestIdSchema.optional(),
  workiqRequestId: serviceRequestIdSchema.optional(),
  correlationId: serviceRequestIdSchema.optional(),
  resultCategory: serviceErrorCodeSchema.optional(),
  downstreamHttpStatus: z.number().int().min(400).max(599).optional(),
  serviceCodes: z.array(serviceErrorCodeSchema).max(4),
  bodyStatus: z.enum(['read', 'empty', 'not_json', 'too_large', 'invalid_json', 'read_failed', 'timed_out', 'not_captured']),
  mediaType: z.enum(['json', 'event_stream', 'other', 'missing']).optional(),
  validation: responseValidationSchema.optional()
});
export type WorkiqDiagnostic = z.infer<typeof workiqDiagnosticSchema>;

export const failureSchema = z.object({
  code: failureCodeSchema,
  message: z.string().min(1).max(2000),
  needsNewChat: z.boolean(),
  diagnostic: workiqDiagnosticSchema.optional()
});
export type Failure = z.infer<typeof failureSchema>;
export const errorResponseSchema = z.object({ error: failureSchema });

export const connectionSchema = z.object({
  phase: z.enum([
    'idle', 'connecting', 'ready', 'auth_required',
    'access_denied', 'capability_missing', 'error'
  ]),
  message: z.string()
});
export type ConnectionState = z.infer<typeof connectionSchema>;
export const authStatusSchema = z.object({
  phase: z.enum(['signed_out', 'pending', 'signed_in', 'error']),
  authorizationUrl: z.string().url().refine(value => new URL(value).origin === 'https://login.microsoftonline.com').optional(),
  expiresAt: z.string().datetime().optional(),
  error: failureSchema.optional()
});
export type AuthStatus = z.infer<typeof authStatusSchema>;
export const connectedSchema = z.object({
  connection: connectionSchema,
  agents: z.array(agentSchema)
});

export const sessionSchema = z.object({
  clientToken: z.string().min(32),
  userId: z.string().uuid()
});
export type BrowserSession = z.infer<typeof sessionSchema>;

export const newChatSchema = z.strictObject({
  agentId: z.string().min(1).max(4096),
  generation: z.number().int().positive().max(Number.MAX_SAFE_INTEGER)
});
export const conversationSchema = z.object({
  id: z.string().uuid(),
  agent: agentSchema,
  userId: z.string().uuid()
});
export type Conversation = z.infer<typeof conversationSchema>;

export const outgoingMessageSchema = z.strictObject({
  type: z.literal('message'),
  text: z.string().trim().min(1).max(16_000),
  channelData: z.strictObject({
    clientActivityID: z.string().min(1).max(256)
  }),
  attachments: z.array(z.never()).max(0).optional()
});
export type OutgoingMessage = z.infer<typeof outgoingMessageSchema>;
export const activityRequestSchema = z.strictObject({
  activity: outgoingMessageSchema,
  timeZone: z.string().max(128).refine(value => {
    try {
      new Intl.DateTimeFormat('en', { timeZone: value });
      return true;
    } catch {
      return false;
    }
  }, 'Expected an IANA time zone').optional()
});
export type ActivityRequest = z.infer<typeof activityRequestSchema>;

export const messageSchema = z.object({
  type: z.literal('message'),
  id: z.string().min(1),
  timestamp: z.string().datetime(),
  channelId: z.literal('webchat'),
  conversation: z.object({ id: z.string().uuid() }),
  from: z.object({
    id: z.string().min(1),
    name: z.string(),
    role: z.enum(['user', 'bot'])
  }),
  text: z.string().max(2_000_000),
  textFormat: z.enum(['plain', 'markdown']),
  attachments: cardAttachmentsSchema.optional(),
  channelData: z.object({
    clientActivityID: z.string().optional(),
    nativeConversationId: z.string().min(1).max(4096).optional()
  }).optional(),
  replyToId: z.string().optional()
}).refine(message => Boolean(message.text.trim()) || Boolean(message.attachments?.length), 'A message needs text or a card')
  .refine(message => message.from.role === 'bot' || !message.attachments?.length, 'Only replies can contain cards');
export type MessageActivity = z.infer<typeof messageSchema>;

export const turnEventSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('accepted'), activity: messageSchema }),
  z.object({ kind: z.literal('progress'), activity: messageSchema.refine(
    message => !message.attachments?.length, 'Cards are only emitted on completion'
  ) }),
  z.object({ kind: z.literal('reply'), activity: messageSchema }),
  z.object({ kind: z.literal('error'), error: failureSchema })
]);
export type TurnEvent = z.infer<typeof turnEventSchema>;
