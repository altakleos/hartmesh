// What only a synth's conversation shows. `synth-parts.ts` loads this module;
// a static import of it, or of a part below, puts them all on New chat.
export { AgentAvailabilityNotice } from "@/components/workspace/instances/agent-header";
export { ConnectionDisclosure } from "@/components/workspace/instances/instance-connections";
export { JobCard } from "@/components/workspace/instances/job-card";

export { AgentWelcome, PrefilledMessageNotice } from "./agent-welcome";
export { ConversationAttachmentChips } from "./conversation-attachment-chips";
export { ConversationFileDropHint } from "./conversation-file-drop-hint";
export { ConversationPeople } from "./conversation-people";
export { ConversationPrivacy } from "./conversation-privacy";
export { InstanceRunNotice } from "./instance-run-notice";
export { PausedSynthNotice } from "./paused-synth-notice";
