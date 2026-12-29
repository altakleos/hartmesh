export interface MemoryFact {
  id: string;
  content: string;
  category: string;
  confidence: number;
  createdAt: string;
  source: string;
}

export interface MemoryFactInput {
  content: string;
  category: string;
  confidence: number;
}

export interface MemoryFactPatchInput {
  content?: string;
  category?: string;
  confidence?: number;
}

export interface UserMemory {
  version: string;
  lastUpdated: string;
  user: {
    workContext: {
      summary: string;
      updatedAt: string;
    };
    personalContext: {
      summary: string;
      updatedAt: string;
    };
    topOfMind: {
      summary: string;
      updatedAt: string;
    };
  };
  history: {
    recentMonths: {
      summary: string;
      updatedAt: string;
    };
    earlierContext: {
      summary: string;
      updatedAt: string;
    };
    longTermBackground: {
      summary: string;
      updatedAt: string;
    };
  };
  facts: MemoryFact[];
}

/** Where an item came from; a person's own memory only. */
export interface MemoryOrigin {
  kind: "person" | "reply" | "hand" | "import" | "unknown";
  at: string;
  by?: { id: string; name: string };
  thread?: string;
  message?: string;
}

/** An old text: what the item said before `until`. */
export interface MemoryEarlier {
  content: string;
  until: string;
}

/** One item as a page of a memory lists it. Fields it does not have are left out. */
export interface MemoryItem {
  /** Unique within one memory only: see `itemKey`. */
  id: string;
  /** Null: the main chat's memory, and always a synth's. */
  agent_name: string | null;
  content: string;
  category?: string;
  confidence?: number;
  createdAt?: string;
  source?: string;
  origin?: MemoryOrigin;
  earlier?: MemoryEarlier[];
}

export interface MemoryFullState {
  agent_name: string | null;
  only_by_hand: boolean;
}

export interface MemoryList {
  items: MemoryItem[];
  /** How many match the search, over all pages. */
  found: number;
  /** All items, whatever is searched for. */
  total: number;
  limit: number | null;
  full: MemoryFullState[];
  next: string | null;
  /** A person's first page only, where summaries are kept. */
  summary?: string[];
}

export interface MemoryItemAnswer {
  /** Null after a removal. After a change its id can be another one. */
  item: MemoryItem | null;
  total: number;
  revision: number;
}

export interface MemoryListQuery {
  search?: string;
  before?: string;
  limit?: number;
}
