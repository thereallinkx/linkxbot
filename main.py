import asyncio
import os
import re
import time
import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
REGISTRY_CHANNEL_ID = 1579904543905284196
SERVER_REGISTRY_THREAD_ID = 1580290887727063192
MODULE_REGISTRY_THREAD_ID = 1580291892174655599

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESERVED_FILES = {"main", "requirements"}
TOKEN = os.getenv("DISCORD_TOKEN")

# X Management Theme Palette
XM_PRIMARY = discord.Color.from_rgb(200, 25, 35)     # Formal Crimson
XM_SUCCESS = discord.Color.from_rgb(34, 139, 87)     # Formal Emerald
XM_WARNING = discord.Color.from_rgb(218, 165, 32)    # Formal Gold
XM_ERROR = discord.Color.from_rgb(136, 18, 24)       # Deep Crimson

USER_INSTALLS = app_commands.AppInstallationType(guild=True, user=True)
ALL_CONTEXTS = app_commands.AppCommandContext(
    guild=True,
    dm_channel=True,
    private_channel=True,
)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.bans = True
intents.invites = True
intents.voice_states = True
intents.guilds = True
intents.guild_scheduled_events = True
intents.emojis_and_stickers = True
intents.webhooks = True
intents.integrations = True

# Short-lived TTL cache for server authorization reads (seconds)
_SERVER_AUTH_CACHE_TTL = 15.0
_SERVER_AUTH_CACHE: dict[str, tuple[float, list[int]]] = {}


def _invalidate_server_cache() -> None:
    _SERVER_AUTH_CACHE.clear()


def _get_interaction_user_id(interaction: discord.Interaction) -> int | None:
    if interaction.user is not None:
        return interaction.user.id
    if interaction.data and "user" in interaction.data:
        raw_uid = interaction.data["user"].get("id")
        if raw_uid is not None:
            return int(raw_uid)
    return None


def _apply_default_contexts(command: app_commands.Command | app_commands.Group) -> None:
    """Ensure every slash command supports guild and user-install contexts."""
    command.allowed_installs = USER_INSTALLS
    command.allowed_contexts = ALL_CONTEXTS
    if isinstance(command, app_commands.Group):
        for child in command.commands:
            _apply_default_contexts(child)


def _is_owner_id(user_id: int | None) -> bool:
    return user_id == OWNER_ID


async def _owner_only_predicate(ctx: commands.Context) -> bool:
    return _is_owner_id(ctx.author.id if ctx.author else None)


def _is_moderation_app_command(cmd: app_commands.Command | app_commands.ContextMenu | None) -> bool:
    if cmd is None:
        return False
    if cmd.name == "modhelp":
        return True
    binding = getattr(cmd, "binding", None)
    if binding is not None and type(binding).__name__ == "Moderation":
        return True
    module_name = getattr(cmd, "module", None) or ""
    return module_name.split(".")[0] == "moderation"


def _is_moderation_prefix_context(ctx: commands.Context) -> bool:
    if ctx.cog is not None and type(ctx.cog).__name__ == "Moderation":
        return True
    if ctx.command is not None:
        cmd_module = (ctx.command.module or "").split(".")[0]
        if cmd_module == "moderation":
            return True
    invoked = (ctx.invoked_with or "").lower()
    return invoked in {"modhelp", "mhelp", "modguide"}


def _is_logs_app_command(cmd: app_commands.Command | app_commands.ContextMenu | None) -> bool:
    if cmd is None:
        return False
    if cmd.name == "log":
        return True
    binding = getattr(cmd, "binding", None)
    if binding is not None and type(binding).__name__ == "Logs":
        return True
    module_name = getattr(cmd, "module", None) or ""
    return module_name.split(".")[0] == "logs"


def _is_logs_prefix_context(ctx: commands.Context) -> bool:
    if ctx.cog is not None and type(ctx.cog).__name__ == "Logs":
        return True
    if ctx.command is not None:
        cmd_module = (ctx.command.module or "").split(".")[0]
        if cmd_module == "logs":
            return True
    invoked = (ctx.invoked_with or "").lower()
    return invoked == "log"


def make_embed(
    title: str,
    description: str,
    color: discord.Color = XM_PRIMARY,
    fields: list[tuple[str, str, bool]] | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name, value=value, inline=inline)
    embed.set_footer(text="X Management • Administrative Control System")
    return embed


# ---------------------------------------------------------------------------
# Shared Thread Resolver (Supports ForumChannel, TextChannel, Active & Archived)
# ---------------------------------------------------------------------------

async def _resolve_thread(target_bot: commands.Bot, thread_id: int) -> discord.Thread | discord.abc.Messageable:
    """Resolve a specific Discord thread inside REGISTRY_CHANNEL_ID, unarchiving if needed."""
    thread = target_bot.get_channel(thread_id)
    if thread is None:
        try:
            thread = await target_bot.fetch_channel(thread_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            thread = None

    if thread is None:
        parent = target_bot.get_channel(REGISTRY_CHANNEL_ID)
        if parent is None:
            try:
                parent = await target_bot.fetch_channel(REGISTRY_CHANNEL_ID)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                parent = None

        if isinstance(parent, discord.ForumChannel):
            for active in parent.threads:
                if active.id == thread_id:
                    thread = active
                    break
            if thread is None:
                try:
                    archived_res = await parent.archived_threads(limit=50)
                    for ch in getattr(archived_res, "threads", archived_res):
                        if ch.id == thread_id:
                            thread = ch
                            break
                except Exception:
                    pass
        elif isinstance(parent, discord.TextChannel):
            for active in parent.threads:
                if active.id == thread_id:
                    thread = active
                    break
            if thread is None:
                try:
                    async for archived in parent.archived_threads(limit=50):
                        if archived.id == thread_id:
                            thread = archived
                            break
                except Exception:
                    pass

    if thread is None:
        raise RuntimeError(
            f"Unable to locate Thread `{thread_id}` inside Channel `{REGISTRY_CHANNEL_ID}`."
        )

    if isinstance(thread, discord.Thread) and thread.archived:
        try:
            await thread.edit(archived=False)
        except Exception as e:
            print(f"[THREAD UNARCHIVE WARNING] Could not unarchive thread {thread_id}: {e}")

    return thread


# ---------------------------------------------------------------------------
# Thread-Based Server Authorization Storage (Thread 1580290887727063192)
# ---------------------------------------------------------------------------

def _parse_server_ids_from_text(content: str) -> list[int]:
    """Extract unique 17-20 digit Discord snowflake IDs while preserving order."""
    seen: set[int] = set()
    ordered: list[int] = []
    for match in re.findall(r"\b\d{17,20}\b", content or ""):
        sid = int(match)
        if sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


def _format_server_registry_payload(server_ids: list[int]) -> str:
    header = "**X MANAGEMENT — AUTHORIZED SERVER REGISTRY**\n"
    if not server_ids:
        return f"{header}```\nNo servers currently authorized.\n```"
    lines = "\n".join(str(sid) for sid in server_ids)
    return f"{header}```\n{lines}\n```"


async def fetch_approved_servers(
    target_bot: commands.Bot,
    *,
    force_refresh: bool = False,
) -> tuple[list[int], discord.Message | None]:
    """Read approved server IDs from the server registry thread with short-lived caching."""
    now = time.monotonic()
    cached = _SERVER_AUTH_CACHE.get("approved_servers")
    if not force_refresh and cached is not None and (now - cached[0]) < _SERVER_AUTH_CACHE_TTL:
        return list(cached[1]), None

    thread = await _resolve_thread(target_bot, SERVER_REGISTRY_THREAD_ID)
    bot_id = target_bot.user.id if target_bot.user else None

    registry_msg: discord.Message | None = None
    async for msg in thread.history(limit=50, oldest_first=False):
        if bot_id and msg.author.id == bot_id and "AUTHORIZED SERVER REGISTRY" in (msg.content or ""):
            registry_msg = msg
            break

    if registry_msg is not None:
        ids = _parse_server_ids_from_text(registry_msg.content)
        _SERVER_AUTH_CACHE["approved_servers"] = (now, list(ids))
        return ids, registry_msg

    collected: list[int] = []
    seen: set[int] = set()
    async for msg in thread.history(limit=100, oldest_first=True):
        for sid in _parse_server_ids_from_text(msg.content or ""):
            if sid not in seen:
                seen.add(sid)
                collected.append(sid)

    _SERVER_AUTH_CACHE["approved_servers"] = (now, list(collected))
    return collected, None


async def is_server_approved(target_bot: commands.Bot, guild_id: int) -> bool:
    try:
        approved_ids, _ = await fetch_approved_servers(target_bot)
        return guild_id in approved_ids
    except Exception as e:
        print(f"[SERVER REGISTRY ERROR] Failed to verify guild {guild_id}: {e}")
        return False


async def add_approved_server(target_bot: commands.Bot, server_id: int) -> tuple[bool, list[int]]:
    thread = await _resolve_thread(target_bot, SERVER_REGISTRY_THREAD_ID)
    approved_ids, registry_msg = await fetch_approved_servers(target_bot, force_refresh=True)

    if server_id in approved_ids:
        return False, approved_ids

    approved_ids.append(server_id)
    payload = _format_server_registry_payload(approved_ids)

    if registry_msg is not None:
        await registry_msg.edit(content=payload)
    else:
        await thread.send(payload)

    _invalidate_server_cache()
    _SERVER_AUTH_CACHE["approved_servers"] = (time.monotonic(), list(approved_ids))
    return True, approved_ids


async def remove_approved_server(target_bot: commands.Bot, server_id: int) -> tuple[bool, list[int]]:
    thread = await _resolve_thread(target_bot, SERVER_REGISTRY_THREAD_ID)
    approved_ids, registry_msg = await fetch_approved_servers(target_bot, force_refresh=True)

    if server_id not in approved_ids:
        return False, approved_ids

    approved_ids = [sid for sid in approved_ids if sid != server_id]
    payload = _format_server_registry_payload(approved_ids)

    if registry_msg is not None:
        await registry_msg.edit(content=payload)
    else:
        await thread.send(payload)

    _invalidate_server_cache()
    _SERVER_AUTH_CACHE["approved_servers"] = (time.monotonic(), list(approved_ids))
    return True, approved_ids


# ---------------------------------------------------------------------------
# Stateless Thread-Based Module State Registry (Thread 1580291892174655599)
# ---------------------------------------------------------------------------

VALID_MODULE_STATES = {"enabled", "disabled", "locked", "unlocked"}


def _normalize_module_key(raw_name: str) -> str:
    return raw_name.strip().lower().removesuffix(".py").replace(" ", "_")


def _format_module_display_name(mod_name: str) -> str:
    return mod_name.replace("_", " ").title()


def _parse_module_states_from_text(content: str) -> dict[str, str]:
    """
    Parse lines formatted like:
      Moderation - Enabled
      DM - Locked
    Returns {module_filename_stem: normalized_state}.
    """
    states: dict[str, str] = {}
    for line in (content or "").splitlines():
        cleaned = line.strip().strip("`")
        if "-" not in cleaned:
            continue
        left, right = cleaned.rsplit("-", 1)
        mod_key = _normalize_module_key(left)
        state_val = right.strip().lower()
        if mod_key and state_val in VALID_MODULE_STATES:
            states[mod_key] = "enabled" if state_val == "unlocked" else state_val
    return states


def _format_module_registry_payload(states: dict[str, str]) -> str:
    header = "**X MANAGEMENT — MODULE STATE REGISTRY**\n"
    if not states:
        return f"{header}```\nNo modules registered.\n```"
    lines = []
    for mod_key in sorted(states.keys()):
        display_name = _format_module_display_name(mod_key)
        state_label = states[mod_key].capitalize()
        lines.append(f"{display_name} - {state_label}")
    joined = "\n".join(lines)
    return f"{header}```\n{joined}\n```"


async def fetch_module_states(target_bot: commands.Bot) -> tuple[dict[str, str], discord.Message | None]:
    """Read the live module state dictionary directly from MODULE_REGISTRY_THREAD_ID."""
    thread = await _resolve_thread(target_bot, MODULE_REGISTRY_THREAD_ID)
    bot_id = target_bot.user.id if target_bot.user else None

    registry_msg: discord.Message | None = None
    async for msg in thread.history(limit=50, oldest_first=False):
        if bot_id and msg.author.id == bot_id and "MODULE STATE REGISTRY" in (msg.content or ""):
            registry_msg = msg
            break

    if registry_msg is not None:
        return _parse_module_states_from_text(registry_msg.content), registry_msg

    merged: dict[str, str] = {}
    async for msg in thread.history(limit=100, oldest_first=True):
        merged.update(_parse_module_states_from_text(msg.content or ""))
    return merged, None


async def save_module_states(
    target_bot: commands.Bot,
    states: dict[str, str],
    registry_msg: discord.Message | None = None,
) -> None:
    """Persist the updated module states directly into MODULE_REGISTRY_THREAD_ID."""
    thread = await _resolve_thread(target_bot, MODULE_REGISTRY_THREAD_ID)
    if registry_msg is None:
        _, registry_msg = await fetch_module_states(target_bot)

    payload = _format_module_registry_payload(states)
    if registry_msg is not None:
        await registry_msg.edit(content=payload)
    else:
        await thread.send(payload)


async def set_module_state_in_registry(target_bot: commands.Bot, mod_name: str, new_state: str) -> dict[str, str]:
    """Set a single module's state ('enabled', 'disabled', 'locked') in the thread registry."""
    normalized_state = "enabled" if new_state == "unlocked" else new_state.lower()
    states, registry_msg = await fetch_module_states(target_bot)
    states[mod_name] = normalized_state
    await save_module_states(target_bot, states, registry_msg)
    return states


async def get_live_module_status(target_bot: commands.Bot, mod_name: str, cached_states: dict[str, str] | None = None) -> str:
    """
    Determine a module's authoritative status directly from the thread registry
    and loaded extension state.
    """
    if cached_states is None:
        try:
            cached_states, _ = await fetch_module_states(target_bot)
        except Exception as e:
            print(f"[MODULE REGISTRY ERROR] Failed reading states: {e}")
            cached_states = {}

    recorded = cached_states.get(mod_name)
    if recorded == "disabled" or mod_name not in target_bot.extensions:
        return "disabled"
    if recorded == "locked":
        return "locked"
    return "enabled"


async def is_module_locked(target_bot: commands.Bot, mod_name: str) -> bool:
    """Read the thread registry live to verify whether a module is currently locked."""
    try:
        states, _ = await fetch_module_states(target_bot)
        return states.get(mod_name) == "locked"
    except Exception as e:
        print(f"[MODULE REGISTRY ERROR] Lock check failed for {mod_name}: {e}")
        return False


# ---------------------------------------------------------------------------
# Bot Core
# ---------------------------------------------------------------------------

class ModularBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.current_presence: discord.Status = discord.Status.online
        self.current_activity: discord.BaseActivity | None = None
        self.tree.interaction_check = self._global_interaction_check

    async def setup_hook(self):
        await sync_and_load_modules(self, sync=False)
        self._configure_all_app_commands()
        await self.tree.sync()

    def _configure_all_app_commands(self) -> None:
        for cmd in self.tree.get_commands():
            _apply_default_contexts(cmd)

    def _get_cog_module_name(self, cog: commands.Cog | None) -> str | None:
        if cog is None:
            return None
        root_name = cog.__module__.split(".")[0]
        return root_name if root_name in list_available_modules() else None

    def _get_command_module_name(self, cmd: app_commands.Command | app_commands.ContextMenu | None) -> str | None:
        if cmd is None:
            return None
        binding = getattr(cmd, "binding", None)
        if binding is not None and isinstance(binding, commands.Cog):
            return self._get_cog_module_name(binding)
        module_name = getattr(cmd, "module", None) or ""
        root_name = module_name.split(".")[0]
        return root_name if root_name in list_available_modules() else None

    async def _global_interaction_check(self, interaction: discord.Interaction) -> bool:
        user_id = _get_interaction_user_id(interaction)
        is_owner = _is_owner_id(user_id)

        # Owner bypasses all server and module restrictions
        if is_owner:
            return True

        # Enforce server authorization for guild interactions
        if interaction.guild_id is not None:
            approved = await is_server_approved(self, interaction.guild_id)
            if not approved:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=make_embed(
                            "Unauthorized Server",
                            "This server is not currently under **X Management**.",
                            XM_ERROR,
                        ),
                        ephemeral=True,
                    )
                return False

        # Enforce module locks directly from the thread registry
        mod_name = self._get_command_module_name(interaction.command)
        if mod_name and await is_module_locked(self, mod_name):
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    embed=make_embed(
                        "Module Locked",
                        f"The **`{_format_module_display_name(mod_name)}`** module is currently locked by **X Management**.",
                        XM_WARNING,
                    ),
                    ephemeral=True,
                )
            return False

        # Delegate moderation and log commands to their own cog permission checks
        if _is_moderation_app_command(interaction.command) or _is_logs_app_command(interaction.command):
            return True

        if not interaction.response.is_done():
            await interaction.response.send_message(
                embed=make_embed(
                    "Access Restricted",
                    "**X Management** restricts this command to authorized personnel.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
        return False


bot = ModularBot()


@bot.check
async def global_prefix_check(ctx: commands.Context) -> bool:
    if await _owner_only_predicate(ctx):
        return True

    # Enforce server authorization for prefix commands in guilds
    if ctx.guild is not None:
        approved = await is_server_approved(bot, ctx.guild.id)
        if not approved:
            await ctx.send(
                embed=make_embed(
                    "Unauthorized Server",
                    "This server is not currently under **X Management**.",
                    XM_ERROR,
                )
            )
            return False

    # Enforce module locks directly from the thread registry
    mod_name = bot._get_cog_module_name(ctx.cog)
    if mod_name and await is_module_locked(bot, mod_name):
        await ctx.send(
            embed=make_embed(
                "Module Locked",
                f"The **`{_format_module_display_name(mod_name)}`** module is currently locked by **X Management**.",
                XM_WARNING,
            )
        )
        return False

    # Delegate moderation and log commands to their own cog permission checks
    if _is_moderation_prefix_context(ctx) or _is_logs_prefix_context(ctx):
        return True

    return False


# ---------------------------------------------------------------------------
# Module Management Helpers
# ---------------------------------------------------------------------------

def list_available_modules() -> list[str]:
    return sorted(
        filename[:-3]
        for filename in os.listdir(BASE_DIR)
        if (
            filename.endswith(".py")
            and not filename.startswith("_")
            and os.path.isfile(os.path.join(BASE_DIR, filename))
            and filename[:-3] not in RESERVED_FILES
        )
    )


async def sync_and_load_modules(target_bot: ModularBot, sync: bool = False) -> None:
    """
    Sync root directory modules with MODULE_REGISTRY_THREAD_ID:
    - Any new module is automatically loaded and recorded as 'Enabled'.
    - Existing modules honor their 'Enabled', 'Locked', or 'Disabled' state from the thread.
    """
    available = list_available_modules()
    try:
        states, registry_msg = await fetch_module_states(target_bot)
    except Exception as e:
        print(f"[X MANAGEMENT | REGISTRY WARNING] Could not read module thread on startup: {e}")
        states, registry_msg = {}, None

    registry_changed = False

    for stale_key in list(states.keys()):
        if stale_key not in available:
            del states[stale_key]
            registry_changed = True

    for mod_name in available:
        if mod_name not in states:
            states[mod_name] = "enabled"
            registry_changed = True

        desired_state = states[mod_name]
        if desired_state == "disabled":
            if mod_name in target_bot.extensions:
                await target_bot.unload_extension(mod_name)
            print(f"[X MANAGEMENT | SKIPPED (DISABLED)] {mod_name}")
        else:
            if mod_name not in target_bot.extensions:
                try:
                    await target_bot.load_extension(mod_name)
                    print(f"[X MANAGEMENT | LOADED ({desired_state.upper()})] {mod_name}")
                except Exception as e:
                    print(f"[X MANAGEMENT | ERROR loading {mod_name}] {e}")

    if registry_changed or registry_msg is None:
        try:
            await save_module_states(target_bot, states, registry_msg)
        except Exception as e:
            print(f"[X MANAGEMENT | REGISTRY WARNING] Could not write module thread on startup: {e}")

    target_bot._configure_all_app_commands()
    if sync:
        await target_bot.tree.sync()


def get_module_commands(mod_name: str) -> list[str]:
    found: list[str] = []
    for cog in bot.cogs.values():
        if bot._get_cog_module_name(cog) == mod_name:
            for cmd in cog.get_commands():
                found.append(f"!{cmd.qualified_name}")
            for app_cmd in cog.get_app_commands():
                found.append(f"/{app_cmd.qualified_name}")
    return found


def status_badge(status: str) -> str:
    return {
        "enabled": "`ENABLED`",
        "locked": "`LOCKED`",
        "disabled": "`DISABLED`",
    }.get(status, f"`{status.upper()}`")


def status_indicator(status: str) -> str:
    return {"enabled": "●", "locked": "■", "disabled": "○"}.get(status, "•")


async def build_modules_embed() -> discord.Embed:
    available = list_available_modules()
    try:
        states, registry_msg = await fetch_module_states(bot)
    except Exception:
        states, registry_msg = {}, None

    updated = False
    for mod_name in available:
        if mod_name not in states:
            states[mod_name] = "enabled" if mod_name in bot.extensions else "disabled"
            updated = True
    if updated:
        try:
            await save_module_states(bot, states, registry_msg)
        except Exception as e:
            print(f"[X MANAGEMENT | REGISTRY WARNING] Failed syncing new modules: {e}")

    resolved_statuses = {
        m: await get_live_module_status(bot, m, cached_states=states) for m in available
    }

    enabled_count = list(resolved_statuses.values()).count("enabled")
    locked_count = list(resolved_statuses.values()).count("locked")
    disabled_count = list(resolved_statuses.values()).count("disabled")

    embed = discord.Embed(
        title="X Management • Module Control Panel",
        color=XM_PRIMARY,
        timestamp=discord.utils.utcnow(),
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if not available:
        embed.description = "*No extension modules were detected in the root directory.*"
        embed.set_footer(text="X Management • Administrative Control System")
        return embed

    embed.description = (
        f"**System Summary:** `{len(available)}` Total  •  "
        f"`{enabled_count}` Enabled  •  "
        f"`{locked_count}` Locked  •  "
        f"`{disabled_count}` Disabled\n"
        f"**State Registry:** <#{MODULE_REGISTRY_THREAD_ID}>"
    )

    for mod_name in available:
        status = resolved_statuses[mod_name]
        cmds = get_module_commands(mod_name)
        cmd_text = " ".join(f"`{c}`" for c in cmds) if cmds else "*No registered commands*"

        embed.add_field(
            name=f"{status_indicator(status)} {_format_module_display_name(mod_name)} (`{mod_name}.py`)",
            value=f"**State:** {status_badge(status)}\n**Commands:** {cmd_text}",
            inline=False,
        )

    embed.set_footer(
        text="X Management • Select a module below or run !mod <name> <enable|disable|lock|unlock|reload>"
    )
    return embed


async def execute_module_action(mod_name: str, mode: str, state: bool) -> tuple[bool, str]:
    """Shared handler for both prefix commands and interactive UI controls."""
    is_loaded = mod_name in bot.extensions
    display_name = _format_module_display_name(mod_name)

    if mode == "reload":
        try:
            if is_loaded:
                await bot.reload_extension(mod_name)
            else:
                await bot.load_extension(mod_name)
            states, registry_msg = await fetch_module_states(bot)
            if states.get(mod_name) not in {"enabled", "locked"}:
                states[mod_name] = "enabled"
                await save_module_states(bot, states, registry_msg)
            bot._configure_all_app_commands()
            await bot.tree.sync()
            return True, f"Module **`{display_name}`** (`{mod_name}.py`) has been reloaded and application commands synchronized."
        except Exception as e:
            return False, f"Failed to reload **`{display_name}`**:\n```py\n{e}\n```"

    if mode == "enable":
        if state:
            if is_loaded:
                await set_module_state_in_registry(bot, mod_name, "enabled")
                return False, f"Module **`{display_name}`** is already enabled."
            try:
                await bot.load_extension(mod_name)
                await set_module_state_in_registry(bot, mod_name, "enabled")
                bot._configure_all_app_commands()
                await bot.tree.sync()
                return True, f"Module **`{display_name}`** is now **Enabled** and logged in <#{MODULE_REGISTRY_THREAD_ID}>."
            except Exception as e:
                return False, f"Failed to enable **`{display_name}`**:\n```py\n{e}\n```"
        else:
            if not is_loaded:
                await set_module_state_in_registry(bot, mod_name, "disabled")
                return False, f"Module **`{display_name}`** is already disabled."
            try:
                await bot.unload_extension(mod_name)
                await set_module_state_in_registry(bot, mod_name, "disabled")
                await bot.tree.sync()
                return True, f"Module **`{display_name}`** is now **Disabled** and logged in <#{MODULE_REGISTRY_THREAD_ID}>."
            except Exception as e:
                return False, f"Failed to disable **`{display_name}`**:\n```py\n{e}\n```"

    if mode == "lock":
        if state:
            if await is_module_locked(bot, mod_name):
                return False, f"Module **`{display_name}`** is already locked to `{OWNER_ID}`."
            if not is_loaded:
                await bot.load_extension(mod_name)
                bot._configure_all_app_commands()
                await bot.tree.sync()
            await set_module_state_in_registry(bot, mod_name, "locked")
            return True, f"Module **`{display_name}`** is now **Locked** exclusively to `{OWNER_ID}` in <#{MODULE_REGISTRY_THREAD_ID}>."
        else:
            if not await is_module_locked(bot, mod_name):
                return False, f"Module **`{display_name}`** is already unlocked."
            new_state = "enabled" if is_loaded else "disabled"
            await set_module_state_in_registry(bot, mod_name, new_state)
            return True, f"Module **`{display_name}`** has been **Unlocked** (`{new_state.capitalize()}`) in <#{MODULE_REGISTRY_THREAD_ID}>."

    return False, "Unrecognized module operation."


# ---------------------------------------------------------------------------
# Interactive Module Control UI
# ---------------------------------------------------------------------------

class ModuleSelect(discord.ui.Select):
    def __init__(self, states: dict[str, str], selected: str | None = None):
        modules = list_available_modules()
        options = []
        for mod in modules[:25]:
            if states.get(mod) == "disabled" or mod not in bot.extensions:
                status = "disabled"
            elif states.get(mod) == "locked":
                status = "locked"
            else:
                status = "enabled"

            options.append(
                discord.SelectOption(
                    label=f"{status_indicator(status)} {_format_module_display_name(mod)}",
                    value=mod,
                    description=f"{_format_module_display_name(mod)} - {status.capitalize()}",
                    default=(mod == selected),
                )
            )
        super().__init__(
            placeholder="Select a module to manage...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if not _is_owner_id(_get_interaction_user_id(interaction)):
            await interaction.response.send_message(
                embed=make_embed(
                    "Access Denied",
                    "**X Management** restricts administrative controls to the system owner.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return
        view: ModuleControlView = self.view  # type: ignore
        view.selected_module = self.values[0]
        await view.refresh_components()
        embed = await build_modules_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class ModuleControlView(discord.ui.View):
    def __init__(self, selected_module: str | None = None):
        super().__init__(timeout=180)
        self.selected_module = selected_module

    @classmethod
    async def create(cls, selected_module: str | None = None) -> "ModuleControlView":
        view = cls(selected_module=selected_module)
        await view.refresh_components()
        return view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not _is_owner_id(_get_interaction_user_id(interaction)):
            await interaction.response.send_message(
                embed=make_embed(
                    "Access Denied",
                    "**X Management** restricts administrative controls to the system owner.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return False
        return True

    async def refresh_components(self):
        self.clear_items()
        available = list_available_modules()
        if not available:
            return

        if self.selected_module not in available:
            self.selected_module = available[0]

        try:
            states, _ = await fetch_module_states(bot)
        except Exception:
            states = {}

        self.add_item(ModuleSelect(states=states, selected=self.selected_module))

        status = await get_live_module_status(bot, self.selected_module, cached_states=states)
        is_loaded = status != "disabled"
        is_locked = status == "locked"

        toggle_btn = discord.ui.Button(
            label="Disable Module" if is_loaded else "Enable Module",
            style=discord.ButtonStyle.danger if is_loaded else discord.ButtonStyle.success,
            row=1,
        )
        toggle_btn.callback = self._on_toggle
        self.add_item(toggle_btn)

        lock_btn = discord.ui.Button(
            label="Unlock Module" if is_locked else "Lock Module",
            style=discord.ButtonStyle.secondary,
            disabled=not is_loaded,
            row=1,
        )
        lock_btn.callback = self._on_lock
        self.add_item(lock_btn)

        reload_btn = discord.ui.Button(
            label="Reload Module",
            style=discord.ButtonStyle.primary,
            row=1,
        )
        reload_btn.callback = self._on_reload
        self.add_item(reload_btn)

    async def _run_ui_action(self, interaction: discord.Interaction, mode: str, state: bool):
        if not self.selected_module:
            return
        await interaction.response.defer()
        ok, msg = await execute_module_action(self.selected_module, mode, state)
        await self.refresh_components()
        embed = await build_modules_embed()
        await interaction.edit_original_response(embed=embed, view=self)
        await interaction.followup.send(
            embed=make_embed(
                "Module Updated" if ok else "Operation Failed",
                msg,
                XM_SUCCESS if ok else XM_ERROR,
            ),
            ephemeral=True,
        )

    async def _on_toggle(self, interaction: discord.Interaction):
        if not self.selected_module:
            return
        status = await get_live_module_status(bot, self.selected_module)
        await self._run_ui_action(interaction, "enable", status == "disabled")

    async def _on_lock(self, interaction: discord.Interaction):
        if not self.selected_module:
            return
        is_locked = await is_module_locked(bot, self.selected_module)
        await self._run_ui_action(interaction, "lock", not is_locked)

    async def _on_reload(self, interaction: discord.Interaction):
        await self._run_ui_action(interaction, "reload", True)


def parse_action(action: str) -> tuple[str, bool] | None:
    val = action.strip().lower()
    if val in {"true", "enable", "enabled", "on"}:
        return ("enable", True)
    if val in {"false", "disable", "disabled", "off"}:
        return ("enable", False)
    if val == "lock":
        return ("lock", True)
    if val == "unlock":
        return ("lock", False)
    if val in {"reload", "refresh", "r"}:
        return ("reload", True)
    return None


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@bot.event
async def on_ready():
    print(f"[X MANAGEMENT | READY] Online as {bot.user} (ID: {bot.user.id})")


@bot.event
async def on_guild_join(guild: discord.Guild):
    approved = await is_server_approved(bot, guild.id)
    if not approved and guild.id != bot.user.id:
        print(f"[X MANAGEMENT | UNAPPROVED GUILD] Joined {guild.name} ({guild.id}) — not in approved server registry.")


# ---------------------------------------------------------------------------
# Server Authorization Commands (! and / variants)
# ---------------------------------------------------------------------------

def _validate_server_id(raw_id: str) -> int | None:
    cleaned = raw_id.strip()
    if cleaned.isdigit() and 17 <= len(cleaned) <= 20:
        return int(cleaned)
    return None


async def _handle_approve_server(raw_server_id: str) -> discord.Embed:
    server_id = _validate_server_id(raw_server_id)
    if server_id is None:
        return make_embed(
            "Invalid Server ID",
            "Please provide a valid 17–20 digit Discord Server ID.\n**Usage:** `!approveserver <server_id>` or `/approveserver`",
            XM_WARNING,
        )

    try:
        added, all_ids = await add_approved_server(bot, server_id)
    except Exception as e:
        return make_embed(
            "Registry Error",
            f"Unable to update the authorization registry thread:\n```py\n{e}\n```",
            XM_ERROR,
        )

    guild_obj = bot.get_guild(server_id)
    guild_label = f"{guild_obj.name} (`{server_id}`)" if guild_obj else f"`{server_id}`"

    if not added:
        return make_embed(
            "Already Authorized",
            f"Server {guild_label} is already registered under **X Management**.",
            XM_WARNING,
            fields=[("Total Authorized Servers", f"`{len(all_ids)}`", True)],
        )

    return make_embed(
        "Server Approved",
        f"Server {guild_label} has been added to the **X Management** registry.",
        XM_SUCCESS,
        fields=[
            ("Registry Location", f"<#{SERVER_REGISTRY_THREAD_ID}>", True),
            ("Total Authorized Servers", f"`{len(all_ids)}`", True),
        ],
    )


async def _handle_deny_server(raw_server_id: str) -> discord.Embed:
    server_id = _validate_server_id(raw_server_id)
    if server_id is None:
        return make_embed(
            "Invalid Server ID",
            "Please provide a valid 17–20 digit Discord Server ID.\n**Usage:** `!denyserver <server_id>` or `/denyserver`",
            XM_WARNING,
        )

    try:
        removed, all_ids = await remove_approved_server(bot, server_id)
    except Exception as e:
        return make_embed(
            "Registry Error",
            f"Unable to update the authorization registry thread:\n```py\n{e}\n```",
            XM_ERROR,
        )

    guild_obj = bot.get_guild(server_id)
    guild_label = f"{guild_obj.name} (`{server_id}`)" if guild_obj else f"`{server_id}`"

    if not removed:
        return make_embed(
            "Server Not Found",
            f"Server {guild_label} is not currently listed in the **X Management** registry.",
            XM_WARNING,
            fields=[("Total Authorized Servers", f"`{len(all_ids)}`", True)],
        )

    return make_embed(
        "Server Authorization Revoked",
        f"Server {guild_label} has been removed from the **X Management** registry and can no longer execute commands.",
        XM_ERROR,
        fields=[
            ("Registry Location", f"<#{SERVER_REGISTRY_THREAD_ID}>", True),
            ("Total Authorized Servers", f"`{len(all_ids)}`", True),
        ],
    )


async def _handle_list_servers() -> discord.Embed:
    try:
        approved_ids, _ = await fetch_approved_servers(bot, force_refresh=True)
    except Exception as e:
        return make_embed(
            "Registry Error",
            f"Unable to read the authorization registry thread:\n```py\n{e}\n```",
            XM_ERROR,
        )

    if not approved_ids:
        desc = "*No servers are currently authorized.*"
    else:
        lines = []
        for sid in approved_ids:
            g = bot.get_guild(sid)
            lines.append(f"• **{g.name}** (`{sid}`)" if g else f"• `{sid}`")
        desc = "\n".join(lines)

    return make_embed(
        "X Management • Authorized Servers",
        desc,
        XM_PRIMARY,
        fields=[
            ("Registry Thread", f"<#{SERVER_REGISTRY_THREAD_ID}>", True),
            ("Total Count", f"`{len(approved_ids)}`", True),
        ],
    )


@bot.command(name="approveserver")
@commands.check(_owner_only_predicate)
async def approve_server_prefix(ctx: commands.Context, serverid: str | None = None):
    """Authorize a server ID in the X Management registry thread (owner only)."""
    if not serverid:
        await ctx.send(
            embed=make_embed(
                "Missing Parameter",
                "Specify the Server ID to authorize.\n**Usage:** `!approveserver <server_id>`",
                XM_WARNING,
            )
        )
        return
    embed = await _handle_approve_server(serverid)
    await ctx.send(embed=embed)


@bot.tree.command(name="approveserver", description="Authorize a server ID under X Management (Owner Only).")
@app_commands.describe(serverid="The Discord Server ID to authorize")
async def approve_server_slash(interaction: discord.Interaction, serverid: str):
    if not _is_owner_id(_get_interaction_user_id(interaction)):
        await interaction.response.send_message(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            ),
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    embed = await _handle_approve_server(serverid)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.command(name="denyserver")
@commands.check(_owner_only_predicate)
async def deny_server_prefix(ctx: commands.Context, serverid: str | None = None):
    """Revoke a server ID from the X Management registry thread (owner only)."""
    if not serverid:
        await ctx.send(
            embed=make_embed(
                "Missing Parameter",
                "Specify the Server ID to revoke.\n**Usage:** `!denyserver <server_id>`",
                XM_WARNING,
            )
        )
        return
    embed = await _handle_deny_server(serverid)
    await ctx.send(embed=embed)


@bot.tree.command(name="denyserver", description="Revoke a server ID from X Management (Owner Only).")
@app_commands.describe(serverid="The Discord Server ID to revoke")
async def deny_server_slash(interaction: discord.Interaction, serverid: str):
    if not _is_owner_id(_get_interaction_user_id(interaction)):
        await interaction.response.send_message(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            ),
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    embed = await _handle_deny_server(serverid)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.command(name="approvedservers")
@commands.check(_owner_only_predicate)
async def approved_servers_prefix(ctx: commands.Context):
    """List authorized server IDs from the registry thread (owner only)."""
    embed = await _handle_list_servers()
    await ctx.send(embed=embed)


@bot.tree.command(name="approvedservers", description="List authorized servers under X Management (Owner Only).")
async def approved_servers_slash(interaction: discord.Interaction):
    if not _is_owner_id(_get_interaction_user_id(interaction)):
        await interaction.response.send_message(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            ),
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    embed = await _handle_list_servers()
    await interaction.followup.send(embed=embed, ephemeral=True)


@approve_server_prefix.error
@deny_server_prefix.error
@approved_servers_prefix.error
async def server_auth_prefix_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            )
        )
        return
    raise error


# ---------------------------------------------------------------------------
# System Administration Commands (!status, !mod)
# ---------------------------------------------------------------------------

@bot.command(name="status")
@commands.check(_owner_only_predicate)
async def status_command(
    ctx: commands.Context, mode: str | None = None, *, text: str | None = None
):
    """Configure X Management presence state or activity text (owner only)."""
    presence_map = {
        "online": (discord.Status.online, "Online"),
        "idle": (discord.Status.idle, "Idle"),
        "dnd": (discord.Status.dnd, "Do Not Disturb"),
        "invisible": (discord.Status.invisible, "Invisible"),
        "offline": (discord.Status.invisible, "Invisible"),
    }

    activity_map = {
        "playing": (discord.ActivityType.playing, "Playing"),
        "play": (discord.ActivityType.playing, "Playing"),
        "watching": (discord.ActivityType.watching, "Watching"),
        "watch": (discord.ActivityType.watching, "Watching"),
        "listening": (discord.ActivityType.listening, "Listening to"),
        "listen": (discord.ActivityType.listening, "Listening to"),
        "competing": (discord.ActivityType.competing, "Competing in"),
        "compete": (discord.ActivityType.competing, "Competing in"),
    }

    if mode is None:
        current_act = (
            f"`{bot.current_activity.name}`"
            if bot.current_activity and getattr(bot.current_activity, "name", None)
            else "*None*"
        )
        embed = make_embed(
            "X Management • Presence Configuration",
            "Manage the active presence status and custom activity displayed by the system.",
            XM_PRIMARY,
            fields=[
                ("Presence State", f"`{bot.current_presence.name.upper()}`", True),
                ("Active Status", current_act, True),
                (
                    "Command Reference",
                    (
                        "• `!status <online|idle|dnd|invisible>`\n"
                        "• `!status playing <text>`\n"
                        "• `!status watching <text>`\n"
                        "• `!status listening <text>`\n"
                        "• `!status competing <text>`\n"
                        "• `!status streaming <url> <title>`\n"
                        "• `!status clear`"
                    ),
                    False,
                ),
            ],
        )
        await ctx.send(embed=embed)
        return

    key = mode.strip().lower()

    if key in {"clear", "reset", "none"}:
        bot.current_activity = None
        await bot.change_presence(status=bot.current_presence, activity=None)
        await ctx.send(
            embed=make_embed(
                "Activity Cleared",
                "Custom activity status has been removed.",
                XM_SUCCESS,
            )
        )
        return

    if key in presence_map:
        new_status, label = presence_map[key]
        bot.current_presence = new_status
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_embed(
                "Presence Updated",
                f"System presence has been set to **{label}**.",
                XM_SUCCESS,
            )
        )
        return

    if key in {"streaming", "stream"}:
        if not text:
            await ctx.send(
                embed=make_embed(
                    "Invalid Syntax",
                    "**Usage:** `!status streaming <twitch_or_youtube_url> <title>`",
                    XM_WARNING,
                )
            )
            return
        parts = text.split(" ", 1)
        if len(parts) < 2 or not parts[0].startswith(
            (
                "https://twitch.tv/",
                "https://www.twitch.tv/",
                "https://youtube.com/",
                "https://www.youtube.com/",
            )
        ):
            await ctx.send(
                embed=make_embed(
                    "Invalid Stream URL",
                    "Provide a valid Twitch or YouTube URL followed by the stream title.",
                    XM_WARNING,
                )
            )
            return
        stream_url, stream_name = parts[0], parts[1]
        bot.current_activity = discord.Streaming(name=stream_name, url=stream_url)
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_embed(
                "Activity Updated",
                f"**Streaming:** `{stream_name}`",
                XM_SUCCESS,
            )
        )
        return

    if key in activity_map:
        if not text:
            await ctx.send(
                embed=make_embed(
                    "Missing Status Text",
                    f"Provide text following `{key}`.\n**Example:** `!status {key} X Management Systems`",
                    XM_WARNING,
                )
            )
            return
        act_type, label = activity_map[key]
        bot.current_activity = discord.Activity(type=act_type, name=text)
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_embed(
                "Activity Updated",
                f"**{label}** `{text}`",
                XM_SUCCESS,
            )
        )
        return

    full_text = f"{mode} {text}".strip() if text else mode.strip()
    bot.current_activity = discord.Activity(type=discord.ActivityType.playing, name=full_text)
    await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
    await ctx.send(
        embed=make_embed(
            "Activity Updated",
            f"**Playing** `{full_text}`",
            XM_SUCCESS,
        )
    )


@status_command.error
async def status_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            )
        )
        return
    raise error


@bot.command(name="mod")
@commands.check(_owner_only_predicate)
async def mod_command(
    ctx: commands.Context, name: str | None = None, action: str | None = None
):
    """Inspect, enable/disable, lock/unlock, or reload extension modules (owner only)."""
    if name is None and action is None:
        available = list_available_modules()
        embed = await build_modules_embed()
        view = await ModuleControlView.create() if available else None
        await ctx.send(embed=embed, view=view)
        return

    if name is None or action is None:
        await ctx.send(
            embed=make_embed(
                "Invalid Syntax",
                "Run `!mod` to open the interactive control panel, or specify:\n`!mod <module_name> <enable|disable|lock|unlock|reload>`",
                XM_WARNING,
            )
        )
        return

    mod_name = _normalize_module_key(name)
    available = list_available_modules()

    if mod_name in RESERVED_FILES or mod_name not in available:
        avail_list = ", ".join(f"`{m}`" for m in available) or "*None*"
        await ctx.send(
            embed=make_embed(
                "Module Not Found",
                f"Module **`{mod_name}`** does not exist in the root directory.\n**Available Modules:** {avail_list}",
                XM_ERROR,
            )
        )
        return

    parsed = parse_action(action)
    if parsed is None:
        await ctx.send(
            embed=make_embed(
                "Invalid Action",
                f"`{action}` is not a recognized module operation.\n**Supported Actions:** `enable`, `disable`, `lock`, `unlock`, `reload`",
                XM_WARNING,
            )
        )
        return

    mode, state = parsed
    ok, message = await execute_module_action(mod_name, mode, state)
    await ctx.send(
        embed=make_embed(
            "X Management • Module Updated" if ok else "X Management • Operation Notice",
            message,
            XM_SUCCESS if ok else XM_WARNING,
        )
    )


@mod_command.error
async def mod_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send(
            embed=make_embed(
                "Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                XM_ERROR,
            )
        )
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send(
            embed=make_embed(
                "Invalid Syntax",
                "**Usage:** `!mod` or `!mod <module_name> <enable|disable|lock|unlock|reload>`",
                XM_WARNING,
            )
        )
    else:
        raise error


async def main():
    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
