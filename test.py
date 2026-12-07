import discord
from discord import app_commands
from discord.ext import commands


class Test(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="test")
    async def test_prefix(self, ctx: commands.Context):
        await ctx.send("test")

    @app_commands.command(name="test", description="Replies with test")
    async def test_slash(self, interaction: discord.Interaction):
        await interaction.response.send_message("test")


async def setup(bot: commands.Bot):
    await bot.add_cog(Test(bot))
