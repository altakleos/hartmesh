"""Small, run-local descriptions of admitted capabilities; never authority.

No provider construction, filesystem discovery or client context decoding belongs
here. The worker owns environment admission; every actual operation rechecks it.
"""

from dataclasses import dataclass
from typing import Literal

ASSIGNMENT_QUESTION_RULE = (
    "- This run works on an assignment, and no person is waiting in this conversation. "
    "When you need information or a decision from a person, call `report_work` with the action `request_input` before you stop: "
    "that puts your question in front of the synth's owner. "
    "Never end your turn with a question in prose, and a `BLOCKED` result is complete only after that report."
)


def assignment_question_rule() -> str:
    from deerflow.agent_instances import timed_tasks

    return ASSIGNMENT_QUESTION_RULE.replace("the synth's owner", "whoever gave the assignment") if timed_tasks.SYNTH_TASKS_READY else ASSIGNMENT_QUESTION_RULE


@dataclass(frozen=True)
class RuntimeScope:
    mode: Literal["conversation", "instance", "unavailable"]
    tools: frozenset[str]
    memory: Literal["ordinary", "instance", "disabled"]
    agent_role: Literal["an AI", "a synth"] = "an AI"
    earlier_files: tuple[tuple[str, str], ...] = ()
    folders: tuple[tuple[str, str], ...] = ()

    def working_directory(self, *, delegated=False, ordinary_extras="", libraries="") -> str:
        lines = ['<working_directory existed="true">']
        if self.mode == "unavailable":
            return "<working_directory>Instance storage is not qualified for this assembly. No requester filesystem fallback is available.</working_directory>"
        if self.mode == "instance":
            folders = dict(self.folders)
            folder = folders.get("workspace_path", "/mnt/spaces/home")
            library = folders.get("library_path", "/mnt/spaces/home/library")
            assignment = folders.get("uploads_path") == folder
            place = "this assignment's folder" if assignment else "this conversation's folder"
            inputs = "Its files are your inputs" if assignment else "Inputs the people here attached are in `uploads/`"
            lines += [
                f"- Your working directory is {place}, `{folder}`; files here persist. {inputs}, deliverables go in `outputs/`, and relative paths work.",
                f"- The library, `{library}`, holds what everyone you are shared with may open. Put a file there only with `save_to_library`; never write into it otherwise.",
                f"- Work only in `{folder}` and the library; the other folders under `/mnt/spaces/home` belong to other conversations and assignments. You can show a person only a file of your working directory or of the library.",
                "- Compatibility names: in commands and file paths, `/mnt/user-data/workspace` becomes your working directory and `/mnt/user-data/uploads` and `/mnt/user-data/outputs` its inputs and deliverables. "
                "Inside a file they are not translated: in a script, use real or relative paths.",
                "- Shared: `/mnt/user-data/shared`, files anyone at the company published for everyone, read-only. You cannot put anything here; a person uses Share with everyone in the app.",
                "- Only your own files and Shared are mounted. The requester's My Files and Project directories are not inherited. A referenced external file is not automatically an input here.",
                "- Your files are ordinary mutable data, separate from adopted instructions and recalled memory. Clearing memory does not delete files.",
                "- If a write fails because there is no space left, say that your files are full: your owner can delete files on your Files tab, "
                "and anyone else can delete files of a conversation they are in, or a conversation only they are in, or ask your owner to remove files from the library.",
            ]
            if self.earlier_files:
                places = " and ".join(f"`/mnt/user-data/{name}/` at `/mnt/spaces/home/{path}/`" for name, path in self.earlier_files)
                lines.append(
                    f"- This conversation began before your files were moved. What its earlier messages name under these folders lies elsewhere now: {places}. "
                    "To show a person one of those files, copy it into this conversation's folder first."
                )
            if "report_work" in self.tools and not delegated:
                lines.append(assignment_question_rule())
        else:
            lines += [
                "- Files are conversation-scoped; this does not promise deletion at run completion or automatic reuse in another conversation.",
                "- Treat `/mnt/user-data/workspace` as your default current working directory for coding and file-editing tasks.",
                "- Input files: `/mnt/user-data/uploads`; output files: `/mnt/user-data/outputs`.",
            ]
            if "list_uploaded_files" in self.tools:
                lines.append("- Current uploads appear in `<current_uploads>`. Use `list_uploaded_files` for historical uploads; converted Markdown may accompany office documents.")
            if ordinary_extras:
                lines.append(ordinary_extras)
        file_tools = sorted(self.tools & {"ls", "glob", "grep", "read_file", "write_file", "str_replace"})
        if file_tools:
            lines.append("- Available file tools: " + ", ".join(f"`{name}`" for name in file_tools) + ". Use only these admitted actions.")
        if "bash" in self.tools:
            prefix = "" if self.mode == "instance" else "../"
            lines.append(
                f"- When writing scripts or commands that create/read files from the workspace, use `hello.txt`, `{prefix}uploads/data.csv`, and `{prefix}outputs/result.md`. These paths are relative to the default working directory."
            )
            if libraries:
                lines.append(libraries)
        elif "write_file" in self.tools:
            lines.append("- No `bash` tool is bound: work out results directly and write them with `write_file` instead of saving helper scripts")
        if delegated:
            if self.mode == "instance":
                lines.append("- This delegated task inherits the parent's mounted files and filesystem authority. A narrower tool list does not narrow that native filesystem scope.")
            lines.append("- Report useful file paths to the parent; a delegated task cannot present files itself.")
        elif "present_files" in self.tools or "bash" in self.tools:
            output_path = "`outputs/` in your working directory" if self.mode == "instance" else "`/mnt/user-data/outputs`"
            lines.append(f"- Final deliverables belong in {output_path}. Skill drafts remain ordinary artifacts until explicitly installed through authorized skill management.")
            if "bash" in self.tools:
                lines.append("- When a `bash` command writes a deliverable, name it under `present` in that same call for output validation and reference registration.")
            if "present_files" in self.tools:
                lines.append("- Use `present_files` to register an existing output reference. Registration alone does not verify existence or file contents.")
            lines.append('- "Presented to the user" means output references were registered. Do not register them again. Validation reports observed metadata, not immutable bytes or a completed human retrieval. ')
            lines.append(
                "- Current READ and explicit download EXPORT permissions on your files still apply; retrieval may fail or be denied."
                if self.mode == "instance"
                else "- Human retrieval still requires current conversation access and may fail or be denied."
            )
        lines.append(f"- Recalled memory scope: {self.memory}. Memory does not replace exact saved documents.")
        lines.append("</working_directory>")
        return "\n".join(lines)


def build_runtime_scope(*, execution=None, tools=(), memory_enabled=False) -> RuntimeScope:
    """Project only the exact host binding and its prepared environment."""
    from deerflow.agent_instances.runtime import InstanceSandboxProvider, current_environment

    names = frozenset(tool.name for tool in tools if isinstance(getattr(tool, "name", None), str))
    if execution is None:
        return RuntimeScope("conversation", names, "ordinary" if memory_enabled else "disabled")
    role = "a synth" if getattr(execution, "instance", None) is not None else "an AI"
    environment = current_environment()
    qualified = environment is not None and environment.execution is execution and isinstance(environment.provider, InstanceSandboxProvider) and environment.provider.execution is execution
    if not qualified:
        return RuntimeScope("unavailable", frozenset(), "disabled", role)
    return RuntimeScope("instance", names, "instance" if memory_enabled else "disabled", role, tuple(sorted(environment.earlier_files.items())), tuple(sorted(execution.thread_paths.items())))
