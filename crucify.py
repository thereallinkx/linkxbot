from datetime import timedelta
import discord
from discord import app_commands
from discord.ext import commands


class Crucify(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _build_speech(self, target: discord.Member) -> str:
        return (
            "He proceeded to articulate a DECLARATION of such astonishingly poor quality that it transcended "
            "ordinary mediocrity and entered a realm of legendary embarrassment, wherein its logical structure "
            "collapsed, its phrasing sagged under its own weight, and its intent became hopelessly muddled. "
            "The utterance echoed awkwardly through the social space, provoking stunned pauses before detonating "
            "into collective disbelief. Even those individuals bound to him by loyalty, shared history, and mutual "
            "self-interest could not maintain composure. His own associates, typically obligated to defend him, "
            "instead responded with sarcasm, ridicule, and derision, transforming his moment of expression into a "
            f"communal spectacle of mockery. So {target.display_name} has been crucified for this."
        )

    async def _execute_crucify(
        self,
        guild: discord.Guild | None,
        member: discord.Member,
        reason: str,
    ) -> tuple[bool, str]:
        if guild is None:
            return False, "Server only."
        if member.id == self.bot.user.id:
            return False, "Not crucifying myself."
        if member.id == guild.owner_id:
            return False, "Can't timeout the server owner."
        if guild.me is None or not guild.me.guild_permissions.moderate_members:
            return False, "Missing Moderate Members permission."
        if member.top_role >= guild.me.top_role:
            return False, "Their role is too high for me to timeout."

        try:
            await member.timeout(timedelta(minutes=5), reason=f"Crucified: {reason}")
        except discord.Forbidden:
            return False, "Missing permissions to timeout that member."
        except discord.HTTPException as e:
            return False, f"Timeout failed: `{e}`"

        return True, self._build_speech(member)

    @commands.command(name="crucify")
    @commands.guild_only()
    async def crucify_prefix(
        self,
        ctx: commands.Context,
        member: discord.Member,
        *,
        reason: str = "no reason given",
    ):
        _, output = await self._execute_crucify(ctx.guild, member, reason)
        await ctx.send(output)

    @crucify_prefix.error
    async def crucify_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("Usage: `!crucify <@user> [reason]`")
        elif isinstance(error, commands.MemberNotFound):
            await ctx.send("Member not found.")
        elif isinstance(error, commands.NoPrivateMessage):
            await ctx.send("Server only.")
        else:
            raise error

    @app_commands.command(name="crucify", description="Timeout a member for 5 minutes")
    @app_commands.describe(member="Member to crucify", reason="Audit log reason")
    async def crucify_slash(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "no reason given",
    ):
        _, output = await self._execute_crucify(interaction.guild, member, reason)
        await interaction.response.send_message(output)


async def setup(bot: commands.Bot):
    await bot.add_cog(Crucify(bot))
