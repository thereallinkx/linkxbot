import asyncio
import os
import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESERVED_FILES = {"main", "requirements"}
TOKEN = os.getenv("DISCORD_TOKEN")

# Juniper Theme Colors
JUNIPER_RED = discord.Color.from_rgb(224, 36, 36)
WARN_AMBER = discord.Color.from_rgb(241, 196, 15)
ERROR_DARK = discord.Color.from_rgb(153, 27, 27)

USER_INSTALLS = app_commands.AppInstallationType(guild=True, user=True)
ALL_CONTEXTS = app_commands.AppCommandContext(
    guild=True,
    dm_channel=True,
    private_channel=True,
)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


def _get_interaction_user_id(interaction: discord.Interaction) -> int | None:
    if interaction.user is not None:
        return interaction.user.id
    if interaction.data and "user" in interaction.data:
        return interaction.data["user"].get("id")
    return None


def _apply_default_contexts(command: app_commands.Command | app_commands.Group) -> None:
    """Force every slash command from any module to support user-install and DMs."""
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


class ModularBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.locked_modules: set[str] = set()
        self.current_presence: discord.Status = discord.Status.online
        self.current_activity: discord.BaseActivity | None = None
        self.tree.interaction_check = self._global_interaction_check

    async def setup_hook(self):
        await load_all_modules(self, sync=False)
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

    async def _global_interaction_check(self, interaction: discord.Interaction) -> bool:
        user_id = _get_interaction_user_id(interaction)
        if _is_owner_id(user_id):
            return True

        # Delegate moderation commands and /modhelp to the Moderation cog's UID staff check
        if _is_moderation_app_command(interaction.command):
            return True

        if not interaction.response.is_done():
            await interaction.response.send_message(
                "[x] Juniper is restricted to its owner.",
                ephemeral=True,
            )
        return False


bot = ModularBot()


@bot.check
async def global_owner_prefix_check(ctx: commands.Context) -> bool:
    if await _owner_only_predicate(ctx):
        return True
    # Delegate moderation commands and !modhelp to the Moderation cog's UID staff check
    if _is_moderation_prefix_context(ctx):
        return True
    return False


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


async def load_all_modules(target_bot: ModularBot, sync: bool = False) -> None:
    for mod_name in list_available_modules():
        if mod_name not in target_bot.extensions:
            try:
                await target_bot.load_extension(mod_name)
                print(f"[LOADED] {mod_name}")
            except Exception as e:
                print(f"[ERROR loading {mod_name}] {e}")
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


def get_module_status(mod_name: str) -> str:
    if mod_name not in bot.extensions:
        return "disabled"
    if mod_name in bot.locked_modules:
        return "locked"
    return "enabled"


def status_badge(status: str) -> str:
    return {
        "enabled": "[+] `Enabled`",
        "locked": "[#] `Locked`",
        "disabled": "[-] `Disabled`",
    }.get(status, f"[?] `{status}`")


def status_marker(status: str) -> str:
    return {"enabled": "[+]", "locked": "[#]", "disabled": "[-]"}.get(status, "[?]")


def make_feedback_embed(
    title: str, description: str, color: discord.Color = JUNIPER_RED
) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(text="Juniper Control System")
    return embed


def build_modules_embed() -> discord.Embed:
    available = list_available_modules()
    statuses = [get_module_status(m) for m in available]

    enabled_count = statuses.count("enabled")
    locked_count = statuses.count("locked")
    disabled_count = statuses.count("disabled")

    embed = discord.Embed(
        title="[JUNIPER] Module Control Panel",
        color=JUNIPER_RED,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if not available:
        embed.description = "*No modules found in the root directory.*"
        embed.set_footer(text="Drop a .py cog file into the root folder to get started.")
        return embed

    embed.description = (
        f"**Overview:** `{len(available)}` total | "
        f"[+] `{enabled_count}` active | "
        f"[#] `{locked_count}` locked | "
        f"[-] `{disabled_count}` off\n"
        "----------------------------------------"
    )

    for mod_name in available:
        status = get_module_status(mod_name)
        cmds = get_module_commands(mod_name)
        cmd_text = " ".join(f"`{c}`" for c in cmds) if cmds else "*No commands registered*"

        embed.add_field(
            name=f"{status_marker(status)} {mod_name.replace('_', ' ').title()} (`{mod_name}.py`)",
            value=f"**Status:** {status_badge(status)}\n**Commands:** {cmd_text}",
            inline=False,
        )

    embed.set_footer(
        text="Tip: Use the menu below or !mod <name> <enable|disable|lock|unlock|reload>"
    )
    return embed


async def execute_module_action(mod_name: str, mode: str, state: bool) -> tuple[bool, str]:
    """Shared handler for both prefix commands and interactive UI buttons."""
    is_loaded = mod_name in bot.extensions

    if mode == "reload":
        try:
            if is_loaded:
                await bot.reload_extension(mod_name)
            else:
                await bot.load_extension(mod_name)
            bot._configure_all_app_commands()
            await bot.tree.sync()
            return True, f"[~] Module **`{mod_name}`** has been **reloaded** and `/` commands synced."
        except Exception as e:
            return False, f"Failed to reload **`{mod_name}`**:\n```py\n{e}\n```"

    if mode == "enable":
        if state:
            if is_loaded:
                return False, f"Module **`{mod_name}`** is already **enabled**."
            try:
                await bot.load_extension(mod_name)
                bot._configure_all_app_commands()
                await bot.tree.sync()
                return True, f"[+] Module **`{mod_name}`** is now **enabled** (`/` commands synced)."
            except Exception as e:
                return False, f"Failed to enable **`{mod_name}`**:\n```py\n{e}\n```"
        else:
            if not is_loaded:
                return False, f"Module **`{mod_name}`** is already **disabled**."
            try:
                await bot.unload_extension(mod_name)
                bot.locked_modules.discard(mod_name)
                await bot.tree.sync()
                return True, f"[-] Module **`{mod_name}`** is now **disabled** (`/` commands synced)."
            except Exception as e:
                return False, f"Failed to disable **`{mod_name}`**:\n```py\n{e}\n```"

    if mode == "lock":
        if state:
            if mod_name in bot.locked_modules:
                return False, f"Module **`{mod_name}`** is already **locked** to `{OWNER_ID}`."
            bot.locked_modules.add(mod_name)
            return True, f"[#] Module **`{mod_name}`** is now **locked** to `{OWNER_ID}`."
        else:
            if mod_name not in bot.locked_modules:
                return False, f"Module **`{mod_name}`** is already **unlocked**."
            bot.locked_modules.discard(mod_name)
            return True, f"[+] Module **`{mod_name}`** is now **unlocked**."

    return False, "Unknown action."


class ModuleSelect(discord.ui.Select):
    def __init__(self, selected: str | None = None):
        modules = list_available_modules()
        options = []
        for mod in modules[:25]:
            status = get_module_status(mod)
            options.append(
                discord.SelectOption(
                    label=f"{status_marker(status)} {mod}",
                    value=mod,
                    description=f"Status: {status.capitalize()}",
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
                "[x] Juniper is restricted to its owner.", ephemeral=True
            )
            return
        view: ModuleControlView = self.view  # type: ignore
        view.selected_module = self.values[0]
        view.refresh_components()
        await interaction.response.edit_message(embed=build_modules_embed(), view=view)


class ModuleControlView(discord.ui.View):
    def __init__(self, selected_module: str | None = None):
        super().__init__(timeout=180)
        self.selected_module = selected_module
        self.refresh_components()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not _is_owner_id(_get_interaction_user_id(interaction)):
            await interaction.response.send_message(
                "[x] Juniper is restricted to its owner.", ephemeral=True
            )
            return False
        return True

    def refresh_components(self):
        self.clear_items()
        available = list_available_modules()
        if not available:
            return

        if self.selected_module not in available:
            self.selected_module = available[0]

        self.add_item(ModuleSelect(selected=self.selected_module))

        status = get_module_status(self.selected_module)
        is_loaded = status != "disabled"
        is_locked = status == "locked"

        toggle_btn = discord.ui.Button(
            label="[-] Disable" if is_loaded else "[+] Enable",
            style=discord.ButtonStyle.danger if is_loaded else discord.ButtonStyle.success,
            row=1,
        )
        toggle_btn.callback = self._on_toggle
        self.add_item(toggle_btn)

        lock_btn = discord.ui.Button(
            label="[+] Unlock" if is_locked else "[#] Lock",
            style=discord.ButtonStyle.secondary,
            disabled=not is_loaded,
            row=1,
        )
        lock_btn.callback = self._on_lock
        self.add_item(lock_btn)

        reload_btn = discord.ui.Button(
            label="[~] Reload",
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
        self.refresh_components()
        await interaction.edit_original_response(embed=build_modules_embed(), view=self)
        await interaction.followup.send(
            embed=make_feedback_embed(
                "[+] Module Updated" if ok else "[!] Action Failed",
                msg,
                JUNIPER_RED if ok else ERROR_DARK,
            ),
            ephemeral=True,
        )

    async def _on_toggle(self, interaction: discord.Interaction):
        is_loaded = get_module_status(self.selected_module) != "disabled"
        await self._run_ui_action(interaction, "enable", not is_loaded)

    async def _on_lock(self, interaction: discord.Interaction):
        is_locked = get_module_status(self.selected_module) == "locked"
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


@bot.event
async def on_ready():
    print(f"[READY] Juniper is online as {bot.user} (ID: {bot.user.id})")


@bot.command(name="status")
@commands.check(_owner_only_predicate)
async def status_command(
    ctx: commands.Context, mode: str | None = None, *, text: str | None = None
):
    """Customize Juniper's presence state or activity text (owner only)."""
    presence_map = {
        "online": (discord.Status.online, "[+] Online"),
        "idle": (discord.Status.idle, "[~] Idle"),
        "dnd": (discord.Status.dnd, "[#] Do Not Disturb"),
        "invisible": (discord.Status.invisible, "[-] Invisible"),
        "offline": (discord.Status.invisible, "[-] Invisible"),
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
        embed = make_feedback_embed(
            "[JUNIPER] Status Configuration",
            (
                f"**Current Presence:** `{bot.current_presence.name}`\n"
                f"**Current Activity:** {current_act}\n\n"
                "**Usage Examples:**\n"
                "- `!status playing with modules`\n"
                "- `!status watching over the server`\n"
                "- `!status listening to commands`\n"
                "- `!status competing in a tournament`\n"
                "- `!status streaming <twitch_url> <text>`\n"
                "- `!status <online|idle|dnd|invisible>`\n"
                "- `!status clear`"
            ),
            JUNIPER_RED,
        )
        await ctx.send(embed=embed)
        return

    key = mode.strip().lower()

    if key in {"clear", "reset", "none"}:
        bot.current_activity = None
        await bot.change_presence(status=bot.current_presence, activity=None)
        await ctx.send(
            embed=make_feedback_embed(
                "[~] Status Cleared",
                "Activity status has been cleared.",
                JUNIPER_RED,
            )
        )
        return

    if key in presence_map:
        new_status, label = presence_map[key]
        bot.current_presence = new_status
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_feedback_embed(
                "[+] Presence Updated",
                f"Juniper's presence is now set to **{label}**.",
                JUNIPER_RED,
            )
        )
        return

    if key in {"streaming", "stream"}:
        if not text:
            await ctx.send(
                embed=make_feedback_embed(
                    "[!] Invalid Syntax",
                    "Usage: `!status streaming <twitch_url> <title>`\nExample: `!status streaming https://twitch.tv/discord Live Coding`",
                    WARN_AMBER,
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
                embed=make_feedback_embed(
                    "[!] Invalid Stream URL",
                    "Streaming status requires a valid Twitch or YouTube URL followed by the stream title.\nExample: `!status streaming https://twitch.tv/discord Juniper Live`",
                    WARN_AMBER,
                )
            )
            return
        stream_url, stream_name = parts[0], parts[1]
        bot.current_activity = discord.Streaming(name=stream_name, url=stream_url)
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_feedback_embed(
                "[+] Status Updated",
                f"**Streaming:** `{stream_name}`",
                JUNIPER_RED,
            )
        )
        return

    if key in activity_map:
        if not text:
            await ctx.send(
                embed=make_feedback_embed(
                    "[!] Missing Status Text",
                    f"Provide text after `{key}`.\nExample: `!status {key} Juniper v2`",
                    WARN_AMBER,
                )
            )
            return
        act_type, label = activity_map[key]
        bot.current_activity = discord.Activity(type=act_type, name=text)
        await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
        await ctx.send(
            embed=make_feedback_embed(
                "[+] Status Updated",
                f"**{label}** `{text}`",
                JUNIPER_RED,
            )
        )
        return

    # Fallback: treat the entire input as a "Playing <text>" status
    full_text = f"{mode} {text}".strip() if text else mode.strip()
    bot.current_activity = discord.Activity(type=discord.ActivityType.playing, name=full_text)
    await bot.change_presence(status=bot.current_presence, activity=bot.current_activity)
    await ctx.send(
        embed=make_feedback_embed(
            "[+] Status Updated",
            f"**Playing** `{full_text}`",
            JUNIPER_RED,
        )
    )


@status_command.error
async def status_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send(
            embed=make_feedback_embed(
                "[x] Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                ERROR_DARK,
            )
        )
        return
    raise error


@bot.command(name="mod")
@commands.check(_owner_only_predicate)
async def mod_command(
    ctx: commands.Context, name: str | None = None, action: str | None = None
):
    """View modules embed, enable/disable, lock/unlock, or reload a module (owner only)."""
    if name is None and action is None:
        available = list_available_modules()
        view = ModuleControlView() if available else None
        await ctx.send(embed=build_modules_embed(), view=view)
        return

    if name is None or action is None:
        await ctx.send(
            embed=make_feedback_embed(
                "[!] Invalid Syntax",
                "Use `!mod` to open the control panel, or:\n`!mod <name> <enable|disable|lock|unlock|reload>`",
                WARN_AMBER,
            )
        )
        return

    mod_name = name.lower().removesuffix(".py")
    available = list_available_modules()

    if mod_name in RESERVED_FILES or mod_name not in available:
        avail_list = ", ".join(f"`{m}`" for m in available) or "*None*"
        await ctx.send(
            embed=make_feedback_embed(
                "[x] Module Not Found",
                f"Could not find **`{mod_name}`** in the root directory.\n**Available:** {avail_list}",
                ERROR_DARK,
            )
        )
        return

    parsed = parse_action(action)
    if parsed is None:
        await ctx.send(
            embed=make_feedback_embed(
                "[!] Invalid Action",
                f"`{action}` is not a valid action.\n**Valid actions:** `enable` (`true`), `disable` (`false`), `lock`, `unlock`, `reload`",
                WARN_AMBER,
            )
        )
        return

    mode, state = parsed
    ok, message = await execute_module_action(mod_name, mode, state)
    await ctx.send(
        embed=make_feedback_embed(
            "[+] Juniper - Module Updated" if ok else "[!] Juniper - Notice",
            message,
            JUNIPER_RED if ok else WARN_AMBER,
        )
    )


@mod_command.error
async def mod_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send(
            embed=make_feedback_embed(
                "[x] Access Denied",
                f"This command is restricted to `{OWNER_ID}`.",
                ERROR_DARK,
            )
        )
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send(
            embed=make_feedback_embed(
                "[!] Invalid Syntax",
                "Usage: `!mod` or `!mod <name> <true|false|lock|unlock|reload>`",
                WARN_AMBER,
            )
        )
    else:
        raise error


async def main():
    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
