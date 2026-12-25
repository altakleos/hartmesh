export interface Model {
  id: string;
  name: string;
  model: string;
  display_name: string;
  description?: string | null;
  supports_thinking?: boolean;
  supports_reasoning_effort?: boolean;
  /** The row that answers this reader when they pick none. Absent: unknown. */
  default?: boolean;
  /** False while the row cannot answer. Absent: it can. */
  answering?: boolean;
  /** The heading people find it under. Absent: none. */
  good_for?: "most_work" | "harder_work";
}

export interface TokenUsageSettings {
  enabled: boolean;
}

export interface ModelsResponse {
  models: Model[];
  token_usage: TokenUsageSettings;
}
