import asyncio
import os
import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESERVED_FILES = {"main", "requirements"}
TOKEN = os.getenv("DISCORD_TOKEN")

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


class ModularBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)
        self.locked_modules: set[str] = set()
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

        # User-installed variant is strictly restricted to OWNER_ID
        if interaction.is_user_integration() and user_id != OWNER_ID:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Only the bot owner can use user-installed commands.",
                    ephemeral=True,
                )
            return False

        # Module lock check (applies to guild-installed / locked modules)
        if interaction.command is not None:
            cog = getattr(interaction.command, "binding", None)
            mod_name = self._get_cog_module_name(cog)
            if mod_name and mod_name in self.locked_modules and user_id != OWNER_ID:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        f"Module `{mod_name}` is currently locked to the bot owner.",
                        ephemeral=True,
                    )
                return False

        return True


bot = ModularBot()


@bot.check
async def global_prefix_lock_check(ctx: commands.Context) -> bool:
    if ctx.command is None:
        return True
    mod_name = bot._get_cog_module_name(ctx.cog)
    if mod_name and mod_name in bot.locked_modules:
        return ctx.author.id == OWNER_ID
    return True


def is_owner():
    async def predicate(ctx: commands.Context) -> bool:
        return ctx.author.id == OWNER_ID
    return commands.check(predicate)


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


def build_modules_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Modules Overview",
        color=discord.Color.blurple(),
    )
    available = list_available_modules()

    if not available:
        embed.description = "No modules found in root directory."
        return embed

    for mod_name in available:
        status = get_module_status(mod_name)
        cmds = get_module_commands(mod_name)
        cmd_text = ", ".join(f"`{c}`" for c in cmds) if cmds else "*No commands registered*"
        embed.add_field(
            name=f"{mod_name} — `{status}`",
            value=f"Commands: {cmd_text}",
            inline=False,
        )

    return embed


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
    return None


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")


@bot.command(name="mod")
@is_owner()
async def mod_command(ctx: commands.Context, name: str | None = None, action: str | None = None):
    """View modules embed, enable/disable, or lock/unlock a module."""
    if name is None and action is None:
        await ctx.send(embed=build_modules_embed())
        return

    if name is None or action is None:
        await ctx.send("Usage: `!mod` or `!mod <name> <true|false|lock|unlock>`")
        return

    mod_name = name.lower().removesuffix(".py")
    available = list_available_modules()

    if mod_name in RESERVED_FILES or mod_name not in available:
        await ctx.send(f"Module `{mod_name}` not found in root directory.")
        return

    parsed = parse_action(action)
    if parsed is None:
        await ctx.send("Invalid action. Use `true`, `false`, `lock`, or `unlock`.")
        return

    mode, state = parsed
    is_loaded = mod_name in bot.extensions

    if mode == "enable":
        if state:
            if is_loaded:
                await ctx.send(f"Module `{mod_name}` is already **enabled**.")
                return
            try:
                await bot.load_extension(mod_name)
                bot._configure_all_app_commands()
                await bot.tree.sync()
                await ctx.send(f"Module `{mod_name}` is now **enabled** (synced `/` commands).")
            except Exception as e:
                await ctx.send(f"Failed to enable `{mod_name}`: `{e}`")
        else:
            if not is_loaded:
                await ctx.send(f"Module `{mod_name}` is already **disabled**.")
                return
            try:
                await bot.unload_extension(mod_name)
                bot.locked_modules.discard(mod_name)
                await bot.tree.sync()
                await ctx.send(f"Module `{mod_name}` is now **disabled** (synced `/` commands).")
            except Exception as e:
                await ctx.send(f"Failed to disable `{mod_name}`: `{e}`")

    elif mode == "lock":
        if state:
            if mod_name in bot.locked_modules:
                await ctx.send(f"Module `{mod_name}` is already **locked** to `{OWNER_ID}`.")
                return
            bot.locked_modules.add(mod_name)
            await ctx.send(f"Module `{mod_name}` is now **locked** to `{OWNER_ID}`.")
        else:
            if mod_name not in bot.locked_modules:
                await ctx.send(f"Module `{mod_name}` is already **unlocked**.")
                return
            bot.locked_modules.discard(mod_name)
            await ctx.send(f"Module `{mod_name}` is now **unlocked**.")


@mod_command.error
async def mod_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send("Usage: `!mod` or `!mod <name> <true|false|lock|unlock>`")
    else:
        raise error


async def main():
    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
