"""What the workspace shows before anyone has asked for anything.

The deployment owns the product name, the About content, the starters Home
offers, and whether administrators are shown the technical screens; nobody else
is. `profile` hides those screens and changes no route. The
endpoints behind them allow exactly what they allowed before: `authorization`
has no permission covering these APIs, so it is not the lever that closes them.
What limits a person there is their `system_role`, which the API already checks.

Without a public product payload, every field is read through ``get_config``
on each request, so an edit to
``config.yaml`` reaches the next page load without a Gateway restart. Chat-app
channels are the exception: they take the product name when they start. A configured public product payload
fixes product identity for the Gateway process; its replacement requires restart.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from deerflow.config.work_policy import WorkPolicy

#: How many starters Home will offer. Past this a grid stops being a choice.
MAX_STARTERS = 6
MAX_ROLES = 8
MAX_ABOUT_MARKDOWN_CHARS = 16_384

#: The product a deployment that names none is.
DEFAULT_PRODUCT_NAME = "HartMesh"

#: A heading on the sign-in page and a browser tab's title, not a sentence.
MAX_PRODUCT_NAME_CHARS = 40

MAX_STARTER_TITLE_CHARS = 60
MAX_STARTER_PROMPT_CHARS = 2000

#: Characters that would make a tile read as something other than what it does.
#: Written as escapes because every one of them is invisible in a source file:
#: the bidi embeddings, overrides and isolates reorder the glyphs around them,
#: and the zero-width marks hide inside a word. Control characters go with them.
_REORDERING_CHARS = frozenset(
    "\u202a\u202b\u202c\u202d\u202e"  # LRE, RLE, PDF, LRO, RLO
    "\u2066\u2067\u2068\u2069"  # LRI, RLI, FSI, PDI
    "\u200b\u200e\u200f\ufeff"  # ZWSP, LRM, RLM, ZWNBSP
)


def first_control_or_reordering_character(value: str, *, allow_newlines: bool) -> str | None:
    """The first character that would make text read as something other than what it is, or None."""
    for char in value:
        if char == "\n" and allow_newlines:
            continue
        if ord(char) < 32 or ord(char) == 127 or char in _REORDERING_CHARS:
            return char
    return None


class StarterConfig(BaseModel):
    """One thing Home offers to someone who has not typed anything yet."""

    # Strip before the length constraint, so a `prompt: >-` block scalar's
    # trailing newline does not spend one of the 2000 characters. Frozen
    # because `DEFAULT_STARTERS` is shared by every `UiConfig` that takes it.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    id: str = Field(
        ...,
        pattern=r"^[a-z][a-z0-9-]*$",
        max_length=64,
        description="Stable identifier for this starter; it is the grid's key.",
    )
    title: str = Field(..., max_length=MAX_STARTER_TITLE_CHARS, description="The words on the tile.")
    prompt: str = Field(
        ...,
        max_length=MAX_STARTER_PROMPT_CHARS,
        description="What the message box is filled with when the tile is chosen. Nothing is sent; the person adds their files and words first.",
    )

    @field_validator("title", "prompt")
    @classmethod
    def _must_say_something(cls, value: str, info: ValidationInfo) -> str:
        if not value:
            raise ValueError("must not be blank")
        # A tile whose glyphs run in a different order than its prompt reads as
        # one action and performs another. A prompt may hold newlines; a title,
        # which is one line on a button, may not.
        char = first_control_or_reordering_character(value, allow_newlines=info.field_name == "prompt")
        if char is not None:
            raise ValueError(f"must not contain the control or reordering character {char!r}")
        return value


#: What `profile: business` opens on before an operator writes their own.
#: Deliberately generic: these name what the workspace can do, not who is
#: using it. A `developer` deployment resolves to no grid at all.
DEFAULT_STARTERS = (
    StarterConfig(
        id="summarize-document",
        title="Summarize a document",
        prompt="Read the document I am about to attach and summarize it: what it says, what it asks of me, and anything I should check.",
    ),
    StarterConfig(
        id="ask-a-spreadsheet",
        title="Ask about a spreadsheet",
        prompt="Look at the spreadsheet I am about to attach and answer questions about it. Start by telling me what is in it.",
    ),
)


RoleSkills = Annotated[list[str], Field(max_length=16)]


class RoleConfig(BaseModel):
    """A deployment-owned brief copied when an agent is created."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    id: str = Field(pattern=r"^[a-z0-9-]+$", min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=200)
    soul: str = Field(min_length=1, max_length=16000)
    skills: RoleSkills = Field(default_factory=list)
    work_policy: WorkPolicy | None = None

    @field_validator("name", "description", "soul")
    @classmethod
    def _plain_text(cls, value: str, info: ValidationInfo) -> str:
        if first_control_or_reordering_character(value, allow_newlines=info.field_name == "soul") is not None:
            raise ValueError("must not contain control or reordering characters")
        if any(0x80 <= ord(char) <= 0x9F for char in value):
            raise ValueError("must not contain control characters")
        if info.field_name != "soul" and any(char in value for char in "\u2028\u2029"):
            raise ValueError("must be a single line")
        return value


class UiConfig(BaseModel):
    """Deployment-owned presentation settings for the workspace."""

    model_config = ConfigDict(extra="forbid")

    product_name: str = Field(
        default=DEFAULT_PRODUCT_NAME,
        max_length=MAX_PRODUCT_NAME_CHARS,
        description=("What the product is called wherever a person sees it: the sign-in page, the browser tab, the workspace when no company name is set, the assistant's own name, and chat-app replies. One line."),
    )
    about_markdown: str | None = Field(
        default=None,
        strict=True,
        max_length=MAX_ABOUT_MARKDOWN_CHARS,
        description="Literal Markdown that replaces the About panel. Omit or use null for the built-in panel. An empty string provides an empty panel.",
    )
    profile: Literal["business", "developer"] = Field(
        default="developer",
        description=(
            "'developer' shows administrators the technical screens (token counts, Subagents, Spaces), which is what a deployment that says nothing gets. "
            "'business' shows them to nobody. "
            "Presentation only: it hides screens and changes no route; `system_role` is what limits a person."
        ),
    )
    starters: list[StarterConfig] | None = Field(
        default=None,
        max_length=MAX_STARTERS,
        description="What Home offers before anyone types. Unset takes the profile's default; an empty list shows no grid.",
    )
    roles: list[RoleConfig] | None = Field(default=None, max_length=MAX_ROLES)

    @property
    def technical_screens(self) -> bool:
        """Whether administrators are shown the technical screens."""
        return self.profile == "developer"

    @model_validator(mode="after")
    def _resolve_roles(self) -> "UiConfig":
        if self.roles is None:
            self.roles = []
        if len({role.id for role in self.roles}) != len(self.roles):
            raise ValueError("every role needs its own id")
        return self

    @field_validator("product_name", mode="before")
    @classmethod
    def _product_name_is_one_line_of_words(cls, value: Any) -> Any:
        # Before the length check, so the surrounding spaces of a quoted YAML
        # value do not count against it.
        if not isinstance(value, str):
            return value
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        char = first_control_or_reordering_character(value, allow_newlines=False)
        if char is not None:
            raise ValueError(f"must not contain the control or reordering character {char!r}")
        return value

    @model_validator(mode="after")
    def _resolve_starters(self) -> "UiConfig":
        # Unset is not empty: a `developer` deployment that said nothing keeps
        # exactly the Home it had, and `business` gets a grid without being
        # asked twice.
        if self.starters is None:
            self.starters = list(DEFAULT_STARTERS) if self.profile == "business" else []
        seen = {starter.id for starter in self.starters}
        if len(seen) != len(self.starters):
            raise ValueError("every starter needs its own id")
        return self


def product_name(app_config: Any) -> str:
    """The product's name as ``app_config`` configures it.

    Takes the config rather than loading it, so every caller names the config
    it already acts on and a request never reads two versions of the name. A
    config without a ``ui`` section (``None``, or a partial one built for an
    embedded client) is a deployment that named nothing.
    """
    # AppConfig admission validates the payload and ownership before runtime.
    # Agent prompts and channel handlers only need the cached name, not tenant
    # filesystem checks or a copy of the complete image-bearing API response.
    from deerflow.config.identity_pack import selected
    from deerflow.config.product_identity import mounted_identity

    record, fallback = selected(app_config)
    if record.name:
        return record.name
    identity = fallback if record.present else mounted_identity()
    if identity is not None:
        return identity["name"]
    ui = getattr(app_config, "ui", None)
    return ui.product_name if isinstance(ui, UiConfig) else DEFAULT_PRODUCT_NAME
