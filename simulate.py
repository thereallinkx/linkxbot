import discord
from discord import app_commands
from discord.ext import commands

OWNER_ID = 1192929013669298319
SIMULATION_CHANNEL_ID = 1579727375866794035


class Simulate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.forward_channel_id: int | None = None

    async def _resolve_text_channel(self, channel_id: int) -> discord.TextChannel | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _toggle_simulation(self, target_channel_id: int | None = None) -> str:
        if self.forward_channel_id is not None:
            stopped_id = self.forward_channel_id
            self.forward_channel_id = None
            return f"Stopped simulation linked to `{stopped_id}`."

        if target_channel_id is None:
            return "Provide a target channel ID to start: `!simulate <channelid>`"

        sim_channel = await self._resolve_text_channel(SIMULATION_CHANNEL_ID)
        if sim_channel is None:
            return f"Could not access simulation channel `{SIMULATION_CHANNEL_ID}`."

        dest_channel = await self._resolve_text_channel(target_channel_id)
        if dest_channel is None:
            return f"Could not access channel `{target_channel_id}`."

        self.forward_channel_id = dest_channel.id
        return (
            f"Simulation active between <#{SIMULATION_CHANNEL_ID}> and **#{dest_channel.name}** (`{dest_channel.id}`). "
            f"Run the command again to stop."
        )

    def _build_embed(
        self,
        description: str,
        *,
        title: str | None = None,
        color: discord.Color = discord.Color.dark_theme(),
        footer: str | None = None,
        image_url: str | None = None,
    ) -> discord.Embed:
        embed = discord.Embed(
            title=title,
            description=description[:4096],
            color=color,
        )
        if footer:
            embed.set_footer(text=footer[:2048])
        if image_url:
            embed.set_image(url=image_url)
        return embed

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if self.forward_channel_id is None:
            return

        # 1. Messages in SIMULATION_CHANNEL_ID -> forwarded TO self.forward_channel_id
        if message.channel.id == SIMULATION_CHANNEL_ID:
            if message.content.startswith("!"):
                return

            dest = await self._resolve_text_channel(self.forward_channel_id)
            if dest is None:
                return

            raw_content = message.content.strip()
            attachment_urls = [att.url for att in message.attachments]
            first_image = (
                message.attachments[0].url
                if message.attachments and message.attachments[0].content_type and message.attachments[0].content_type.startswith("image/")
                else None
            )

            if message.author.id == OWNER_ID:
                # Your message: no name/author header
                body = raw_content or ""
                if attachment_urls:
                    extra = "\n".join(attachment_urls)
                    body = f"{body}\n{extra}".strip()
                if not body:
                    return
                embed = self._build_embed(
                    body,
                    color=discord.Color.red(),
                    image_url=first_image,
                )
            else:
                content = raw_content or "*[attachment/embed]*"
                speaker = message.author.display_name
                ch_name = getattr(message.channel, "name", str(message.channel.id))
                body = f"{speaker} said **{content}** in `#{ch_name}`"
                if attachment_urls:
                    body += "\n" + "\n".join(attachment_urls)
                embed = self._build_embed(
                    body,
                    color=discord.Color.blurple(),
                    footer=f"From #{ch_name}",
                    image_url=first_image,
                )

            await dest.send(embed=embed)
            return

        # 2. Messages in self.forward_channel_id -> received/relayed BACK into SIMULATION_CHANNEL_ID
        if message.channel.id == self.forward_channel_id:
            sim = await self._resolve_text_channel(SIMULATION_CHANNEL_ID)
            if sim is None:
                return

            content = message.content.strip() or "*[attachment/embed]*"
            speaker = message.author.display_name
            ch_name = getattr(message.channel, "name", str(message.channel.id))
            body = f"**{speaker}** in `#{ch_name}`:\n{content}"

            attachment_urls = [att.url for att in message.attachments]
            if attachment_urls:
                body += "\n" + "\n".join(attachment_urls)

            first_image = (
                message.attachments[0].url
                if message.attachments and message.attachments[0].content_type and message.attachments[0].content_type.startswith("image/")
                else None
            )

            embed = self._build_embed(
                body,
                color=discord.Color.dark_grey(),
                footer=f"Incoming from #{ch_name}",
                image_url=first_image,
            )
            await sim.send(embed=embed)

    @commands.command(name="simulate")
    async def simulate_prefix(self, ctx: commands.Context, channel_id: int | None = None):
        """Start or stop simulation with target channel ID: !simulate <channelid>"""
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

    @app_commands.command(name="simulate", description="Start or stop simulating with a target channel ID")
    @app_commands.describe(channel_id="Target channel ID to forward to and receive from (omit to stop)")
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
