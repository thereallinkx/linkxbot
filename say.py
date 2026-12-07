import discord
from discord import app_commands
from discord.ext import commands


class Say(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="say")
    async def say_prefix(self, ctx: commands.Context, *, message: str):
        await ctx.send(message)

    @say_prefix.error
    async def say_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("Usage: `!say <message>`")
        else:
            raise error

    @app_commands.command(name="say", description="Make the bot say a message")
    @app_commands.describe(message="Message for the bot to send")
    async def say_slash(self, interaction: discord.Interaction, message: str):
        # In DMs or user-installed contexts where the bot isn't in the channel,
        # sending directly to interaction.channel posts a normal message instead of
        # an interaction-only response.
        if interaction.channel is not None:
            try:
                await interaction.response.defer(ephemeral=True)
                await interaction.channel.send(message)
                await interaction.followup.send("Sent.", ephemeral=True)
                return
            except (discord.Forbidden, discord.HTTPException):
                pass

        await interaction.response.send_message(message)


async def setup(bot: commands.Bot):
    await bot.add_cog(Say(bot))
