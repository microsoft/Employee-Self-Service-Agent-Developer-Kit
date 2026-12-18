export type Screen =
  | "loading" | "refreshing" | "available" | "conflicts-found" | "empty"
  | "review" | "editor" | "merge" | "confirm" | "applying" | "result" | "pending" | "error";

export type Resolution = "KeepMaker" | "TakeTemplate" | "UseCustom";

export enum ComponentType {
  Topic = "topic",
  AgentInstructions = "instructions",
  AgentCapabilities = "agentCapabilities",
  ConnectionReference = "connectionReference",
  EnvironmentVariableValue = "environmentVariable",
}

export function isSupportedComponentType(value: unknown): value is ComponentType {
  return Object.values(ComponentType).some(kind => kind === value);
}

export interface Item {
  selectionId: string;
  parentSelectionId?: string; // A review part of another conflict, such as the agent's capabilities.
  displayName?: string;
  schemaName?: string;
  kind?: string; // Keep unknown wire kinds visible without granting custom editing.
  componentKind?: string;
  category?: string;
  conflictType?: string;
  actionType?: string;
  message?: string;
  makerContent?: unknown;
  templateContent?: unknown;
  comparable?: boolean;
  mergeable?: boolean;
  reasonMessage?: string | null;
  maker?: string | null;
  template?: string | null;
  language?: string | null;
  templateDeleted?: boolean;
}

export interface Upgrade {
  updateAvailable: boolean;
  conflicts: Item[];
  cleanItems?: Item[];
  actionRequired?: Item[];
  currentVersion?: string;
  targetVersion?: string;
  currentRevision?: string;
  targetRevision?: string;
  packageId?: string;
}

export interface ReviewView {
  sessionId: string;
  documents: Item[];
  upgrade: Upgrade;
  target?: { agentDisplayName?: string; agentSchemaName?: string };
  message?: string;
  suggestionsAvailable?: boolean;
}

/** A GitHub Copilot draft for the open merge editor. Never saved or applied by itself. */
export interface Suggestion {
  id: number;
  selectionId: string;
  text: string;
  rationale: string;
  unresolved: string[];
  account: string | null;
  filled?: number;
  ignored?: number;
}

export interface Review {
  reviewId?: string | null;
  expiresInSeconds?: number;
  applyAvailable?: boolean;
  summary?: Partial<Upgrade>;
}

export interface UpgradeError {
  code: string;
  message?: string;
  httpStatus?: number;
  retryable?: boolean;
  info?: boolean;
  details?: {
    attempt?: Attempt;
    files?: string[];
    fileCount?: number;
    requestId?: string;
    correlationId?: string;
    outcome?: { requestId?: string; correlationId?: string };
  };
}

export interface Attempt {
  targetVersion?: string;
  startedAt?: number;
}

export interface ItemCheck extends Item {
  resolution?: string;
  check?: string;
}

export interface UpgradeResult {
  status?: string;
  message?: string;
  detail?: string;
  readbackError?: { message?: string };
  targetRevision?: string;
  actionRequired?: Item[];
  nextSteps?: string[];
  itemChecks?: ItemCheck[];
  itemChecksNote?: string;
}

export interface ReviewState {
  screen: Screen;
  view: ReviewView | null;
  entries: Item[];
  decisions: Map<string, Resolution>;
  pendingChoices: Map<string, Resolution>;
  mergedContents: Map<string, { text: string; content: unknown }>;
  checkingMerge: boolean;
  mergeDraft: string | null;
  mergeError: string | null;
  suggestion: Suggestion | null;
  suggesting: boolean;
  suggestionError: UpgradeError | null;
  index: number;
  group: string | null;
  fromSummary: boolean;
  collapsed: boolean;
  review: Review | null;
  expiresAt: number;
  reviewExpired: boolean;
  reviewError: UpgradeError | null;
  result: UpgradeResult | null;
  attempt: Attempt | null;
  error: UpgradeError | null;
  errorContext: string | null;
  actionError: UpgradeError | null;
  dismissChecked: boolean;
  loadHint: boolean;
  refreshingStale: boolean;
  busy: boolean;
}
