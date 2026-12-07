import os
import discord
from discord.ext import commands

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.command()
async def hi(ctx):
    await ctx.send("hi")

bot.run(os.environ["DISCORD_TOKEN"])
