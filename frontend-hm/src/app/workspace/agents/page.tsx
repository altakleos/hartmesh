import { AgentGallery } from "@/components/workspace/agents/agent-gallery";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";

export default function AgentsPage() {
  return (
    <WorkspaceContainer>
      <WorkspaceHeader />
      <WorkspaceBody>
        <AgentGallery />
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}
