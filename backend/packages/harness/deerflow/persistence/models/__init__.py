"""ORM model registration entry point.

Importing this module ensures all ORM models are registered with
``Base.metadata`` so Alembic autogenerate detects every table.

The actual ORM classes have moved to entity-specific subpackages:
- ``deerflow.persistence.thread_meta``
- ``deerflow.persistence.run``
- ``deerflow.persistence.feedback``
- ``deerflow.persistence.user``

``RunEventRow`` remains in ``deerflow.persistence.models.run_event`` because
its storage implementation lives in ``deerflow.runtime.events.store.db`` and
there is no matching entity directory.
"""

from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import (
    AgentConversationParticipantRow,
    AgentConversationRow,
    AgentDefinitionRevisionRow,
    AgentInstanceGrantRow,
    AgentInstanceJobRow,
    AgentInstanceRow,
    AgentLifecycleRow,
    AgentMemoryMarkRow,
    AgentMemoryRow,
    SynthLibraryEntryRow,
)
from deerflow.persistence.agent_instances.proposals import AgentProposalRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.agents.model import AgentRow
from deerflow.persistence.channel_app_tokens.model import ChannelAppTokenRow
from deerflow.persistence.channel_connections.model import (
    ChannelConnectionRow,
    ChannelConversationRow,
    ChannelCredentialRow,
    ChannelOAuthStateRow,
)
from deerflow.persistence.channel_leases.model import ChannelLeaseRow
from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow
from deerflow.persistence.channel_thread_bindings.model import ChannelThreadBindingRow
from deerflow.persistence.company_models import CompanyModelCheck, CompanyModelEvent, CompanyModelKey
from deerflow.persistence.conversation_pages import Place, Walk
from deerflow.persistence.extension_leases.model import ExtensionExecutionLeaseRow
from deerflow.persistence.feedback.model import FeedbackRow
from deerflow.persistence.first_page.model import FirstPageRow
from deerflow.persistence.login_throttle.model import LoginThrottleRow
from deerflow.persistence.managed_subagents.model import ManagedSubagentRow
from deerflow.persistence.mcp_oauth_tokens.model import McpOAuthTokenRow
from deerflow.persistence.mcp_tasks.model import McpTaskRow
from deerflow.persistence.memory_clearings import InstanceMemoryNameLeftRow, MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, PersonMemoryMarkRow
from deerflow.persistence.model_choices import ModelChoiceEvent, ModelDefaultChoice, ModelRowSwitch
from deerflow.persistence.model_key_states import ModelKeyNote, ModelKeyState, ModelKeyStateEvent
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.notification_deliveries.model import NotificationDeliveryRow
from deerflow.persistence.personal_access_tokens.model import PersonalAccessTokenRow
from deerflow.persistence.projects.model import ProjectDocumentRow, ProjectRow
from deerflow.persistence.provider_keys.model import ProviderKeyEventRow, ProviderKeyRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_events.model import ScheduledTaskEventRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow, SynthConnectionGrantRow
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.shared_publications.model import SharedPublicationRow
from deerflow.persistence.skill_mutations.model import SkillAssetRow, SkillOperationRow, SkillOwnerRow, SkillProposalRow
from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceBackupRow, SpaceMountRow, StorageHostReplacementRow
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.team_questions import TeamQuestionClaimRow, TeamQuestionPeriodRow, TeamQuestionRow
from deerflow.persistence.team_responses import TeamResponseClaimRow, TeamResponseRow, TeamTaskRow, TeamWorkPermissionRow
from deerflow.persistence.teams import TeamPolicyRow, TeamRow, TeamStayRow
from deerflow.persistence.telegram_bots import (
    TelegramAccountRow,
    TelegramActRow,
    TelegramAssistantAddRow,
    TelegramBotIntentRow,
    TelegramBotLinkEventRow,
    TelegramBotLinkRow,
    TelegramCallbackRow,
    TelegramDeploymentRow,
    TelegramInboundMarkRow,
    TelegramInstancePolicyRow,
    TelegramOutboxRow,
    TelegramPendingFileRow,
    TelegramPersonSettingsRow,
    TelegramWorkCursorRow,
    TelegramWorkTopicRow,
)
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_model_choices import ThreadModelChoiceRow
from deerflow.persistence.thread_reads.model import ThreadReadMarkerRow, ThreadReadVersionRow
from deerflow.persistence.thread_shares.model import ShareArtifactRow, ThreadShareRow
from deerflow.persistence.tool_approvals.model import ToolApprovalRow
from deerflow.persistence.user.access import AccountActRow, AccountReturnedWorkRow, AccountWorkRow, DisabledIdentityRow, HeldConnectionGrantRow, IdentityHoldRow, InstallationFactRow, RoleLimitRow
from deerflow.persistence.user.administrator_source import AdministratorSourceRow
from deerflow.persistence.user.im_notifications import ImNotificationPreferenceRow
from deerflow.persistence.user.model import UserPreferenceRow, UserRow
from deerflow.persistence.user.password_link import PasswordLinkRow
from deerflow.persistence.webhook_delivery.model import WebhookDeliveryRow

__all__ = [
    "InstanceMemoryNameLeftRow",
    "MemoryClearingPendingRow",
    "MemoryClearingRow",
    "MemoryItemRow",
    "PersonMemoryMarkRow",
    "ServiceQuestionRow",
    "ShareArtifactRow",
    "ThreadShareRow",
    "ToolApprovalRow",
    "HumanInputEventRow",
    "HumanInputReadRow",
    "HumanInputRequestRow",
    "HumanInputResponseRow",
    "AgentWorkRow",
    "AgentWorkAttemptRow",
    "AgentWorkEventRow",
    "AgentConversationRow",
    "AgentDefinitionRevisionRow",
    "AgentInstanceGrantRow",
    "AgentInstanceRow",
    "AgentLifecycleRow",
    "AgentProposalRow",
    "AgentInstanceJobRow",
    "AgentMemoryMarkRow",
    "AgentMemoryRow",
    "AgentConversationParticipantRow",
    "SynthLibraryEntryRow",
    "ExtensionExecutionLeaseRow",
    "AgentRow",
    "ChannelAppTokenRow",
    "ChannelConnectionRow",
    "ChannelConversationRow",
    "ChannelCredentialRow",
    "ChannelLeaseRow",
    "ChannelOAuthStateRow",
    "TelegramBotLinkRow",
    "TelegramBotLinkEventRow",
    "TelegramAccountRow",
    "TelegramPersonSettingsRow",
    "TelegramBotIntentRow",
    "TelegramInstancePolicyRow",
    "TelegramAssistantAddRow",
    "TelegramWorkTopicRow",
    "TelegramCallbackRow",
    "TelegramActRow",
    "TelegramWorkCursorRow",
    "TelegramOutboxRow",
    "TelegramInboundMarkRow",
    "TelegramPendingFileRow",
    "TelegramDeploymentRow",
    "ChannelRuntimeConfigRow",
    "ChannelSwitchRow",
    "ChannelThreadBindingRow",
    "FeedbackRow",
    "LoginThrottleRow",
    "McpOAuthTokenRow",
    "McpTaskRow",
    "ManagedSubagentRow",
    "ModelChoiceEvent",
    "ModelDefaultChoice",
    "ModelKeyNote",
    "ModelKeyState",
    "ModelKeyStateEvent",
    "ModelRowSwitch",
    "NotificationDeliveryRow",
    "PersonalAccessTokenRow",
    "ProjectDocumentRow",
    "ProjectRow",
    "ProviderKeyEventRow",
    "CompanyModelCheck",
    "CompanyModelEvent",
    "CompanyModelKey",
    "ProviderKeyRow",
    "RunEventRow",
    "RunEventThreadSeqRow",
    "RunChangeClockRow",
    "RunRow",
    "SkillAssetRow",
    "SkillOperationRow",
    "SkillOwnerRow",
    "SkillProposalRow",
    "ScheduledTaskActRow",
    "ScheduledTaskDetailsRow",
    "ScheduledTaskEventRow",
    "ScheduledTaskPieceRow",
    "ScheduledTaskRow",
    "ScheduledTaskRunRow",
    "ConnectionClientRow",
    "ConnectionServiceRow",
    "ProviderAppRow",
    "ServiceConnectionRow",
    "ServiceSignInRow",
    "SynthConnectionGrantRow",
    "SharedPublicationRow",
    "StorageFeatureLinkRow",
    "SpaceRow",
    "SpaceGrantRow",
    "SpaceEventRow",
    "SpaceBackingRow",
    "SpaceFileOperationRow",
    "SpaceAttachmentRow",
    "SpaceMountRow",
    "SpaceBackupRow",
    "StorageHostReplacementRow",
    "SubagentBatchRow",
    "SubagentBatchItemRow",
    "ThreadMetaRow",
    "ThreadModelChoiceRow",
    "ThreadReadMarkerRow",
    "ThreadReadVersionRow",
    "UserPreferenceRow",
    "FirstPageRow",
    "AccountActRow",
    "AccountReturnedWorkRow",
    "AccountWorkRow",
    "AdministratorSourceRow",
    "DisabledIdentityRow",
    "HeldConnectionGrantRow",
    "IdentityHoldRow",
    "InstallationFactRow",
    "PasswordLinkRow",
    "RoleLimitRow",
    "ImNotificationPreferenceRow",
    "Place",
    "Walk",
    "TeamPolicyRow",
    "TeamQuestionClaimRow",
    "TeamQuestionPeriodRow",
    "TeamQuestionRow",
    "TeamResponseClaimRow",
    "TeamResponseRow",
    "TeamTaskRow",
    "TeamWorkPermissionRow",
    "TeamRow",
    "TeamStayRow",
    "UserRow",
    "WebhookDeliveryRow",
]
