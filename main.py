import os
import asyncio
import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESERVED_FILES = {"main", "requirements"}
TOKEN = os.getenv("DISCORD_TOKEN")  # or put your token string here directly

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


class ModularBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await load_all_modules(self, sync=False)
        await self.tree.sync()


bot = ModularBot()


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


async def load_all_modules(target_bot: commands.Bot, sync: bool = False) -> None:
    for mod_name in list_available_modules():
        if mod_name not in target_bot.extensions:
            try:
                await target_bot.load_extension(mod_name)
                print(f"[LOADED] {mod_name}")
            except Exception as e:
                print(f"[ERROR loading {mod_name}] {e}")
    if sync:
        await target_bot.tree.sync()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")


@bot.command(name="mod")
@is_owner()
async def toggle_module(ctx: commands.Context, name: str, enabled: bool):
    """Enable or disable a module: !mod <name> <true|false>"""
    mod_name = name.lower().removesuffix(".py")
    available = list_available_modules()

    if mod_name in RESERVED_FILES or mod_name not in available:
        await ctx.send(f"Module `{mod_name}` not found in root directory.")
        return

    is_loaded = mod_name in bot.extensions

    if enabled:
        if is_loaded:
            await ctx.send(f"Module `{mod_name}` is already **enabled**.")
            return
        try:
            await bot.load_extension(mod_name)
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
            await bot.tree.sync()
            await ctx.send(f"Module `{mod_name}` is now **disabled** (synced `/` commands).")
        except Exception as e:
            await ctx.send(f"Failed to disable `{mod_name}`: `{e}`")


@bot.command(name="mods")
@is_owner()
async def list_modules(ctx: commands.Context):
    """Show all detected root modules and whether they are active."""
    available = list_available_modules()
    if not available:
        await ctx.send("No modules found.")
        return

    lines = []
    for mod_name in available:
        status = "ON" if mod_name in bot.extensions else "OFF"
        lines.append(f"`{mod_name}` — **{status}**")
    await ctx.send("\n".join(lines))


@toggle_module.error
@list_modules.error
async def mod_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send("Usage: `!mod <name> <true|false>`")
    else:
        raise error


async def main():
    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
