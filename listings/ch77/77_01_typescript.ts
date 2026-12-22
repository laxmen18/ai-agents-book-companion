type RunStatus =
  | "queued" | "running" | "needs_input"          // in progress
  | "succeeded" | "partial" | "failed" | "cancelled"; // terminal

interface Run {
  id: string;                      // "run_01J9Z3..."
  status: RunStatus;
  created_at: string;
  updated_at: string;
  agent: string;                   // "support-agent"
  release: string;                 // the manifest it runs on (section 76.3)
  input: Record<string, unknown>;
  progress?: { done: number; total: number | null; label: string };
  needs?: InputRequest;            // set when status is needs_input
  result?: RunResult;              // set when terminal, possibly partial
  error?: Problem;                 // set when failed or partial (section 77.8)
  usage: { cost_usd: number; tokens: number; steps: number };
  effects: Effect[];               // what the run did to the world (section 77.8)
  links: { self: string; events: string; cancel?: string; input?: string };
}
