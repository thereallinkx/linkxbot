import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
TARGET_CHANNEL_ID = 1579727375866794035


class Simulate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.watched_channel_id: int | None = None

    async def _resolve_text_channel(self, channel_id: int) -> discord.TextChannel | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _toggle_simulation(self, channel_id: int | None = None) -> str:
        if self.watched_channel_id is not None:
            stopped_id = self.watched_channel_id
            self.watched_channel_id = None
            return f"Stopped simulating channel `{stopped_id}`."

        if channel_id is None:
            return "Provide a channel ID to start: `!simulate <channelid>`"

        source = await self._resolve_text_channel(channel_id)
        if source is None:
            return f"Could not find or access text channel `{channel_id}`."

        target = await self._resolve_text_channel(TARGET_CHANNEL_ID)
        if target is None:
            return f"Could not find or access output channel `{TARGET_CHANNEL_ID}`."

        self.watched_channel_id = source.id
        return (
            f"Started simulating **#{source.name}** (`{source.id}`) into <#{TARGET_CHANNEL_ID}>. "
            f"Run the command again to stop."
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if self.watched_channel_id is None:
            return

        # 1. Relay messages from the watched source channel into TARGET_CHANNEL_ID
        if message.channel.id == self.watched_channel_id:
            target = await self._resolve_text_channel(TARGET_CHANNEL_ID)
            if target is None:
                return

            if message.author.id == OWNER_ID:
                # Your own message: forward without your name or channel tag
                relay_text = message.content or ""
            else:
                content = message.content or "*[attachment/embed]*"
                speaker = message.author.display_name
                channel_name = getattr(message.channel, "name", str(message.channel.id))
                relay_text = f"{speaker} said {content} in {channel_name}"

            if message.attachments:
                urls = "\n".join(att.url for att in message.attachments)
                relay_text = f"{relay_text}\n{urls}".strip()

            if not relay_text:
                return

            if len(relay_text) > 2000:
                relay_text = relay_text[:1997] + "..."

            await target.send(relay_text)
            return

        # 2. In TARGET_CHANNEL_ID, whatever you type, the bot repeats in that channel
        if message.channel.id == TARGET_CHANNEL_ID and message.author.id == OWNER_ID:
            if message.content.startswith("!"):
                return

            out_text = message.content
            if message.attachments:
                urls = "\n".join(att.url for att in message.attachments)
                out_text = f"{out_text}\n{urls}".strip()

            if not out_text:
                return

            if len(out_text) > 2000:
                out_text = out_text[:1997] + "..."

            await message.channel.send(out_text)

    @commands.command(name="simulate")
    async def simulate_prefix(self, ctx: commands.Context, channel_id: int | None = None):
        """Start or stop live channel simulation: !simulate <channelid>"""
        reply = await self._toggle_simulation(channel_id)
        await ctx.send(reply)

    @simulate_prefix.error
    async def simulate_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.BadArgument):
            await ctx.send("Invalid channel ID. Usage: `!simulate <channelid>`")
        elif isinstance(error, commands.CheckFailure):
            return
        else:
            raise error

    @app_commands.command(name="simulate", description="Start or stop simulating a channel into the relay channel")
    @app_commands.describe(channel_id="Source channel ID to simulate (omit to stop if active)")
    async def simulate_slash(self, interaction: discord.Interaction, channel_id: str | None = None):
        parsed_id: int | None = None
        if channel_id is not None:
            cleaned = channel_id.strip()
            if not cleaned.isdigit():
                await interaction.response.send_message("Channel ID must be numeric.", ephemeral=True)
                return
            parsed_id = int(cleaned)

        reply = await self._toggle_simulation(parsed_id)
        await interaction.response.send_message(reply, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Simulate(bot))
