import discord
from discord import app_commands
from discord.ext import commands


class DM(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _resolve_user(self, target: str) -> discord.User | None:
        cleaned = target.strip().removeprefix("<@").removeprefix("!").removesuffix(">")
        if not cleaned.isdigit():
            return None
        try:
            return await self.bot.fetch_user(int(cleaned))
        except discord.NotFound:
            return None

    async def _send_dm(self, user: discord.User, message: str) -> tuple[bool, str]:
        if user.bot:
            return False, "You cannot DM a bot account."
        try:
            await user.send(message)
            return True, f"Sent DM to **{user}** (`{user.id}`)."
        except discord.Forbidden:
            return False, f"Couldn't DM **{user}** (`{user.id}`) — their DMs may be closed or they blocked the bot."
        except discord.HTTPException as e:
            return False, f"Failed to send DM: `{e}`"

    @commands.command(name="dm")
    async def dm_prefix(self, ctx: commands.Context, target: str, *, message: str):
        """Send a DM to a user by ping or ID: !dm <@user|ID> <message>"""
        user = await self._resolve_user(target)
        if user is None:
            await ctx.send("Invalid user ping or ID. Usage: `!dm <@user|ID> <message>`")
            return

        _, status = await self._send_dm(user, message)
        await ctx.send(status)

    @dm_prefix.error
    async def dm_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("Usage: `!dm <@user|ID> <message>`")
        else:
            raise error

    @app_commands.command(name="dm", description="Send a direct message to a user")
    @app_commands.describe(user="User to message", message="Message content to send")
    async def dm_slash(self, interaction: discord.Interaction, user: discord.User, message: str):
        _, status = await self._send_dm(user, message)
        await interaction.response.send_message(status, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(DM(bot))
